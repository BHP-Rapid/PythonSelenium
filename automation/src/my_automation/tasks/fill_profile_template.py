"""Fill profile forms using label and underline bounds detected from the PDF template."""
from io import BytesIO
import logging
from pathlib import Path
import json
from xml.sax.saxutils import escape

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, ContentStream, NameObject
from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph

from my_automation.logger import setup_logging
from my_automation.utils.pdf_annotation_utils import align_marker_annotations

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = PROJECT_ROOT / "config" / "profile_pdf_config.json"
LOGGER = logging.getLogger(__name__)


class _ConsoleWarningFilter(logging.Filter):
    def filter(self, record):
        return record.levelno < logging.WARNING


def load_config():
    with CONFIG_PATH.open(encoding="utf-8-sig") as source:
        return json.load(source)


def get_value(record, path):
    for key in path:
        record = record[key]
    return record


def detect_template(page, reader, config):
    """Extract text bounding boxes and horizontal input lines from a template page."""
    settings = config["detection"]
    labels = {}

    def collect_text(text, cm, tm, font, font_size):
        label = text.strip()
        if not label:
            return
        font_name = str(
            font.get("/BaseFont", f"/{settings['default_font_name']}")
        ).lstrip("/")
        left, baseline = float(tm[4]), float(tm[5])
        width = stringWidth(label, font_name, font_size)
        labels.setdefault(label, []).append({
            "left": left,
            "right": left + width,
            "baseline": baseline,
            "bottom": baseline - font_size * settings["bbox_bottom_factor"],
            "top": baseline + font_size * settings["bbox_top_factor"],
        })

    page.extract_text(visitor_text=collect_text)
    # Text added in PDF viewers is often stored as an annotation, not page text.
    # Identify markers by their contents and rectangle; their font color may vary.
    marker_names = {
        box["marker"]
        for page_config in config["pages"]
        for box in page_config.get("boxes", [])
        if "marker" in box
    }
    align_marker_annotations(page, marker_names)
    annotations = page.get("/Annots")
    if annotations:
        for annotation_ref in annotations.get_object():
            annotation = annotation_ref.get_object()
            marker = str(annotation.get("/Contents", "")).strip()
            if not marker.startswith("#") or "/Rect" not in annotation:
                continue
            left, bottom, right, top = map(float, annotation["/Rect"])
            labels.setdefault(marker, []).append({
                "left": left,
                "right": right,
                "bottom": bottom,
                "top": top,
                "baseline": bottom,
            })
    lines = []
    current = None
    for operands, operator in ContentStream(page.get_contents(), reader).operations:
        if operator == b"m":
            current = (float(operands[0]), float(operands[1]))
        elif operator == b"l" and current:
            end = (float(operands[0]), float(operands[1]))
            if (
                abs(current[1] - end[1]) < settings["horizontal_line_y_tolerance"]
                and end[0] > current[0]
            ):
                lines.append({"left": current[0], "right": end[0], "y": current[1]})
            current = end
    return labels, lines


def draw_bounding_boxes(page_canvas, labels, settings):
    """Draw label bounds in red and value marker bounds in blue."""
    page_canvas.saveState()
    page_canvas.setLineWidth(settings["preview_line_width"])
    for name, occurrences in labels.items():
        color = (
            settings["marker_preview_color"]
            if name.startswith("#")
            else settings["preview_color"]
        )
        page_canvas.setStrokeColor(HexColor(color))
        for bounds in occurrences:
            page_canvas.rect(
                bounds["left"],
                bounds["bottom"],
                bounds["right"] - bounds["left"],
                bounds["top"] - bounds["bottom"],
                stroke=1,
                fill=0,
            )
    page_canvas.restoreState()


def save_bounding_box_previews(template_path, pages_config, output_dir, config):
    """Save each template page with detected text bounds outlined in red."""
    output_dir.mkdir(parents=True, exist_ok=True)
    for page_index, _ in enumerate(pages_config):
        reader = PdfReader(str(template_path))
        page = reader.pages[page_index]
        labels, _ = detect_template(page, reader, config)
        page_size = (float(page.mediabox.width), float(page.mediabox.height))
        overlay_buffer = BytesIO()
        page_canvas = canvas.Canvas(overlay_buffer, pagesize=page_size)
        draw_bounding_boxes(page_canvas, labels, config["bounding_boxes"])
        page_canvas.save()
        overlay_buffer.seek(0)
        writer = PdfWriter()
        writer.add_page(page)
        writer.pages[0].merge_page(PdfReader(overlay_buffer).pages[0])
        output_path = output_dir / f"template_page_{page_index + 1}_boxes.pdf"
        with output_path.open("wb") as destination:
            writer.write(destination)
        LOGGER.info("Saved bounding box preview to %s", output_path)


def export_bounding_boxes(template_path, pages_config, config):
    """Export detected template label bounds and names as JSON."""
    boxes = []
    export_settings = config["bounding_boxes"]
    output_path = PROJECT_ROOT / export_settings["export_json"]
    for page_index, _ in enumerate(pages_config):
        reader = PdfReader(str(template_path))
        page = reader.pages[page_index]
        labels, _ = detect_template(page, reader, config)
        for name, occurrences in labels.items():
            for occurrence, bounds in enumerate(occurrences):
                boxes.append({
                    "name": name,
                    "page": page_index + 1,
                    "occurrence": occurrence,
                    "left": bounds["left"],
                    "bottom": bounds["bottom"],
                    "right": bounds["right"],
                    "top": bounds["top"],
                    "width": bounds["right"] - bounds["left"],
                    "height": bounds["top"] - bounds["bottom"],
                })

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps({
            "template": str(template_path.relative_to(PROJECT_ROOT)),
            "coordinate_system": export_settings["coordinate_system"],
            "boxes": boxes,
        }, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    LOGGER.info("Exported %d template bounding boxes to %s", len(boxes), output_path)


def find_label(labels, text, occurrence=0):
    matches = labels.get(text, [])
    if len(matches) <= occurrence:
        raise ValueError(f"Template label not found: {text}")
    return matches[occurrence]


def find_input_line(label_box, lines, config):
    settings = config["detection"]
    candidates = [
        line for line in lines
        if line["left"] >= label_box["right"] - settings["underline_left_tolerance"]
        and abs(line["y"] - label_box["baseline"])
        <= settings["underline_baseline_tolerance"]
    ]
    if not candidates:
        raise ValueError("No underline found to the right of a template label")
    return min(candidates, key=lambda line: abs(line["y"] - label_box["baseline"]))


def draw_labeled_value(page_canvas, labels, lines, field, profile, config):
    label_box = find_label(labels, field["label"], field.get("occurrence", 0))
    line = find_input_line(label_box, lines, config)
    text = config["text"]
    value = get_value(profile, field["path"])
    page_canvas.setFont(text["font_name"], text["font_size"])
    page_canvas.setFillColor(HexColor(text["color"]))
    page_canvas.drawString(
        line["left"],
        label_box["baseline"],
        str(value or config["missing_value"]),
    )


def find_box_start(label_box, lines, config):
    settings = config["detection"]
    candidates = [
        line for line in lines
        if line["left"] <= label_box["left"] + settings["box_left_tolerance"]
        and line["right"] > label_box["left"] + settings["box_minimum_width"]
        and 0 < label_box["baseline"] - line["y"] < settings["box_maximum_heading_gap"]
    ]
    if not candidates:
        raise ValueError(
            "No input box boundary found below template heading at "
            f"y={label_box['baseline']:.1f}; check detection.box_maximum_heading_gap"
        )
    return max(candidates, key=lambda line: line["y"])


def draw_boxed_value(page_canvas, labels, lines, box, profile, config, style):
    marker_box = find_label(labels, box["marker"])
    text = config["text"]
    value = get_value(profile, box["path"])
    paragraph = Paragraph(escape(str(value or config["missing_value"])), style)
    box_line = find_box_start(find_label(labels, box["heading"]), lines, config)
    width = box_line["right"] - marker_box["left"] - text["box_padding"]
    _, height = paragraph.wrap(width, text["box_max_height"])
    paragraph.drawOn(
        page_canvas,
        marker_box["left"] + text["box_padding"],
        marker_box["top"] - text["box_padding"] - height,
    )


def remove_value_marker_annotations(page):
    """Remove placeholder annotations after their positions have been used."""
    annotations = page.get("/Annots")
    if not annotations:
        return
    page[NameObject("/Annots")] = ArrayObject(
        [
            annotation_ref
            for annotation_ref in annotations.get_object()
            if not str(
                annotation_ref.get_object().get("/Contents", "")
            ).strip().startswith("#")
        ]
    )


def draw_profile_photo(page_canvas, profile, page_index, config):
    """Draw a scraped profile photo in the template's photo frame."""
    settings = config["photo"]
    if not settings or page_index != settings["page_index"]:
        return
    photo = profile.get("photo")
    if not photo:
        return
    photo_path = Path(photo)
    if not photo_path.is_absolute():
        photo_path = PROJECT_ROOT / photo_path
    if not photo_path.is_file():
        LOGGER.warning("Profile photo not found: %s", photo_path)
        return

    left, bottom = settings["left"], settings["bottom"]
    width, height = settings["width"], settings["height"]
    page_canvas.drawImage(
        str(photo_path), left, bottom, width, height,
        preserveAspectRatio=True, anchor="c", mask="auto",
    )
    page_canvas.saveState()
    page_canvas.setStrokeColor(HexColor(settings["border_color"]))
    page_canvas.setLineWidth(settings["border_width"])
    page_canvas.rect(left, bottom, width, height, stroke=1, fill=0)
    page_canvas.restoreState()


def draw_gender_mark(page_canvas, labels, profile, config):
    settings = config["gender_mark"]
    gender = str(get_value(profile, settings["profile_path"])).casefold()
    option = settings["options"].get(gender)
    if option:
        option_box = find_label(labels, option)
        page_canvas.setFont(settings["font_name"], settings["font_size"])
        page_canvas.drawString(
            option_box["left"] - settings["left_offset"],
            option_box["baseline"],
            settings["text"],
        )


def main():
    setup_logging(PROJECT_ROOT / "logs" / "fill_profile_template.log")
    warning_filter = _ConsoleWarningFilter()
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler):
            handler.addFilter(warning_filter)
    config = load_config()
    data_path = PROJECT_ROOT / config["data_json"]
    template_path = PROJECT_ROOT / config["template_pdf"]
    output_dir = PROJECT_ROOT / config["output_dir"]
    box_output_dir = PROJECT_ROOT / config["output_box"]

    with data_path.open(encoding=config["encoding"]) as source:
        profiles = json.load(source)
    if not profiles:
        raise SystemExit(f"No profiles found in {data_path}")

    template_reader = PdfReader(str(template_path))
    if len(template_reader.pages) != config["expected_pages"]:
        raise ValueError(
            f"Expected {config['expected_pages']} template pages; "
            f"found {len(template_reader.pages)}"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    box_output_dir.mkdir(parents=True, exist_ok=True)
    save_bounding_box_previews(template_path, config["pages"], box_output_dir, config)
    export_bounding_boxes(template_path, config["pages"], config)
    for old_pdf in output_dir.glob(config["filename"]["cleanup_glob"]):
        old_pdf.unlink()

    filename_config = config["filename"]
    text_config = config["text"]
    style = ParagraphStyle(
        text_config["paragraph_style_name"],
        fontName=text_config["font_name"],
        fontSize=text_config["font_size"],
        leading=text_config["line_leading"],
        textColor=HexColor(text_config["color"]),
    )

    created_count = 0
    for index, profile in enumerate(profiles, start=filename_config["index_start"]):
        writer = PdfWriter()
        for page_index, page_config in enumerate(config["pages"]):
            reader = PdfReader(str(template_path))
            template_page = reader.pages[page_index]
            labels, lines = detect_template(template_page, reader, config)
            page_size = (
                float(template_page.mediabox.width),
                float(template_page.mediabox.height),
            )
            overlay_buffer = BytesIO()
            page_canvas = canvas.Canvas(overlay_buffer, pagesize=page_size)

            draw_profile_photo(page_canvas, profile, page_index, config)

            for field in page_config["fields"]:
                draw_labeled_value(page_canvas, labels, lines, field, profile, config)
            if page_index == 0:
                draw_gender_mark(page_canvas, labels, profile, config)
            for box in page_config.get("boxes", []):
                draw_boxed_value(page_canvas, labels, lines, box, profile, config, style)

            page_canvas.save()
            overlay_buffer.seek(0)
            writer.add_page(template_page)
            writer.pages[-1].merge_page(PdfReader(overlay_buffer).pages[0])
            remove_value_marker_annotations(writer.pages[-1])

        name_parts = [
            str(get_value(profile, path))
            for path in filename_config["name_paths"]
        ]
        full_name = filename_config["name_separator"].join(name_parts)
        name = full_name or filename_config["fallback_name"]
        index_text = str(index).zfill(filename_config["index_width"])
        output_name = filename_config["pattern"].format(index=index_text, name=name)
        output_path = output_dir / output_name
        try:
            with output_path.open("wb") as destination:
                writer.write(destination)
        except OSError:
            LOGGER.exception("Could not create PDF for profile %r at %s", name, output_path)
            continue
        created_count += 1
        LOGGER.info("Created profile %s", index_text)

    LOGGER.info("Created %d of %d profile PDFs in %s", created_count, len(profiles), output_dir)


if __name__ == "__main__":
    main()
