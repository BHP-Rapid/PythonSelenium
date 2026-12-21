from dataclasses import dataclass
from io import BytesIO
import json
import logging
from pathlib import Path
from xml.sax.saxutils import escape

from pypdf import PageObject, PdfReader, PdfWriter
from pypdf.generic import ContentStream
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

from my_automation.logger import setup_logging
from my_automation.utils.pdf_annotation_utils import (
    get_marker_annotation_bounds,
    remove_marker_annotations,
)
from my_automation.utils.pdf_math_log import (
    MATH_LOGGER,
    add,
    distance,
    log_math,
    setup_math_logging,
    subtract,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = PROJECT_ROOT / "config" / "profile_pdf_config.json"
LOG_PATH = PROJECT_ROOT / "logs" / "fill_profile_template.log"
MATH_LOG_PATH = PROJECT_ROOT / "logs" / "fill_profile_template_math.log"
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Bounds:
    left: float
    right: float
    bottom: float
    top: float
    baseline: float


@dataclass(frozen=True)
class Line:
    left: float
    right: float
    y: float


@dataclass(frozen=True)
class TemplatePage:
    page: PageObject
    labels: dict[str, list[Bounds]]  # Text or marker name -> every occurrence.
    lines: list[Line]


# --- Setup and input ---------------------------------------------------------


class _ConsoleWarningFilter(logging.Filter):
    def filter(self, record):
        return record.levelno < logging.WARNING


def configure_logging():
    setup_logging(LOG_PATH)
    setup_math_logging(MATH_LOG_PATH)
    warning_filter = _ConsoleWarningFilter()
    for handler in logging.getLogger().handlers:
        # FileHandler is a subclass of StreamHandler, so exclude it explicitly.
        is_console_handler = (
            isinstance(handler, logging.StreamHandler)
            and not isinstance(handler, logging.FileHandler)
        )
        if is_console_handler:
            handler.addFilter(warning_filter)


def load_config():
    with CONFIG_PATH.open(encoding="utf-8-sig") as source:
        return json.load(source)


def load_profiles(data_path, encoding):
    with data_path.open(encoding=encoding) as source:
        profiles = json.load(source)
    if not profiles:
        raise SystemExit(f"No profiles found in {data_path}")
    return profiles


def validate_template(template_path, expected_pages):
    page_count = len(PdfReader(str(template_path)).pages)
    if page_count != expected_pages:
        raise ValueError(
            f"Expected {expected_pages} template pages; found {page_count}"
        )


def get_value(record, path):
    for key in path:
        record = record[key]
    return record

# --- Template detection ------------------------------------------------------

def load_template_page(template_path, page_index, config):
    reader = PdfReader(str(template_path))
    page = reader.pages[page_index]
    labels = detect_text_labels(page, config["detection"])
    # Text added in PDF viewers is often stored as an annotation, not page text.
    # Identify markers by their contents and rectangle; their font color may vary.
    markers = get_marker_annotation_bounds(page, get_marker_names(config))
    for marker, occurrences in markers.items():
        labels.setdefault(marker, []).extend(
            Bounds(**bounds) for bounds in occurrences
        )
    lines = detect_horizontal_lines(page, reader, config["detection"])
    return TemplatePage(page, labels, lines)


def get_marker_names(config):
    return {
        box["marker"]
        for page_config in config["pages"]
        for box in page_config.get("boxes", [])
        if "marker" in box
    }


def detect_text_labels(page, settings):
    labels = {}

    def collect_text(text, _cm, text_matrix, font, font_size):
        label = text.strip()
        if not label:
            return
        font_name = str(
            font.get("/BaseFont", f"/{settings['default_font_name']}")
        ).lstrip("/")
        left, baseline = float(text_matrix[4]), float(text_matrix[5])
        bottom_factor = settings["bbox_bottom_factor"]
        top_factor = settings["bbox_top_factor"]

        width = log_math(
            f"stringWidth({label!r}, {font_name!r}, {font_size})",
            stringWidth(label, font_name, font_size),
        )
        right = add(left, width)
        bottom = log_math(
            f"{baseline} - {font_size} * {bottom_factor}",
            baseline - font_size * bottom_factor,
        )
        top = log_math(
            f"{baseline} + {font_size} * {top_factor}",
            baseline + font_size * top_factor,
        )
        labels.setdefault(label, []).append(
            Bounds(left=left, right=right, bottom=bottom, top=top, baseline=baseline)
        )

    page.extract_text(visitor_text=collect_text)
    return labels


def detect_horizontal_lines(page, reader, settings):
    lines = []
    start = None
    for operands, operator in ContentStream(page.get_contents(), reader).operations:
        if operator == b"m":  # Move to a point.
            start = (float(operands[0]), float(operands[1]))
        elif operator == b"l" and start:  # Draw a line to a point.
            end = (float(operands[0]), float(operands[1]))
            start_x, start_y = start
            end_x, end_y = end
            is_horizontal = (
                distance(start_y, end_y) < settings["horizontal_line_y_tolerance"]
            )
            if is_horizontal and end_x > start_x:
                lines.append(Line(left=start_x, right=end_x, y=start_y))
            start = end
    return lines


def find_label(labels, text, occurrence=0):
    matches = labels.get(text, [])
    if len(matches) <= occurrence:
        raise ValueError(f"Template label not found: {text}")
    return matches[occurrence]


def find_input_line(label, lines, settings):
    candidates = []
    for line in lines:
        minimum_left = subtract(label.right, settings["underline_left_tolerance"])
        y_distance = distance(line.y, label.baseline)
        if (
            line.left >= minimum_left
            and y_distance <= settings["underline_baseline_tolerance"]
        ):
            candidates.append(line)
    if not candidates:
        raise ValueError("No underline found to the right of a template label")

    nearest = min(candidates, key=lambda line: distance(line.y, label.baseline))
    MATH_LOGGER.info("nearest candidate line y = %r", nearest.y)
    return nearest


def find_box_top_line(heading, lines, settings):
    candidates = []
    for line in lines:
        maximum_left = add(heading.left, settings["box_left_tolerance"])
        minimum_right = add(heading.left, settings["box_minimum_width"])
        heading_gap = subtract(heading.baseline, line.y)
        if (
            line.left <= maximum_left
            and line.right > minimum_right
            and 0 < heading_gap < settings["box_maximum_heading_gap"]
        ):
            candidates.append(line)
    if not candidates:
        raise ValueError(
            "No input box boundary found below template heading at "
            f"y={heading.baseline:.1f}; check detection.box_maximum_heading_gap"
        )

    highest = max(candidates, key=lambda line: line.y)
    MATH_LOGGER.info("max candidate line y = %r", highest.y)
    return highest


# --- Drawing -----------------------------------------------------------------


def create_overlay(page):
    buffer = BytesIO()
    page_size = (float(page.mediabox.width), float(page.mediabox.height))
    return buffer, canvas.Canvas(buffer, pagesize=page_size)


def add_page_with_overlay(writer, page, buffer, page_canvas):
    page_canvas.save()
    buffer.seek(0)
    writer.add_page(page)
    output_page = writer.pages[-1]
    output_page.merge_page(PdfReader(buffer).pages[0])
    return output_page


def draw_field(page_canvas, template, field, profile, config):
    label = find_label(template.labels, field["label"], field.get("occurrence", 0))
    line = find_input_line(label, template.lines, config["detection"])
    value = get_value(profile, field["path"])
    text = config["text"]
    page_canvas.setFont(text["font_name"], text["font_size"])
    page_canvas.setFillColor(HexColor(text["color"]))
    page_canvas.drawString(
        line.left, label.baseline, str(value or config["missing_value"])
    )


def draw_text_box(page_canvas, template, box, profile, config, style):
    marker = find_label(template.labels, box["marker"])
    value = get_value(profile, box["path"])
    paragraph = Paragraph(escape(str(value or config["missing_value"])), style)
    heading = find_label(template.labels, box["heading"])
    box_line = find_box_top_line(heading, template.lines, config["detection"])

    padding = config["text"]["box_padding"]
    max_height = config["text"]["box_max_height"]
    width = subtract(box_line.right, marker.left, padding)
    wrapped_width, height = paragraph.wrap(width, max_height)
    MATH_LOGGER.info(
        "Paragraph.wrap(width=%r, max_height=%r) -> width=%r, height=%r",
        width, max_height, wrapped_width, height,
    )
    x = add(marker.left, padding)
    y = subtract(marker.top, padding, height)
    paragraph.drawOn(page_canvas, x, y)


def draw_gender_mark(page_canvas, template, profile, config):
    settings = config["gender_mark"]
    gender = str(get_value(profile, settings["profile_path"])).casefold()
    option = settings["options"].get(gender)
    if not option:
        return
    label = find_label(template.labels, option)
    page_canvas.setFont(settings["font_name"], settings["font_size"])
    x = subtract(label.left, settings["left_offset"])
    page_canvas.drawString(x, label.baseline, settings["text"])


def draw_profile_photo(page_canvas, profile, settings):
    photo = profile.get("photo")
    if not photo:
        return
    photo_path = PROJECT_ROOT / photo  # An absolute photo path is kept as is.
    if not photo_path.is_file():
        LOGGER.warning("Profile photo not found: %s", photo_path)
        return

    frame = (
        settings["left"], settings["bottom"], settings["width"], settings["height"]
    )
    page_canvas.drawImage(
        str(photo_path), *frame,
        preserveAspectRatio=True, anchor="c", mask="auto",
    )
    page_canvas.saveState()
    page_canvas.setStrokeColor(HexColor(settings["border_color"]))
    page_canvas.setLineWidth(settings["border_width"])
    page_canvas.rect(*frame, stroke=1, fill=0)
    page_canvas.restoreState()


# --- Bounding box debug output -----------------------------------------------


def draw_bounding_boxes(page_canvas, labels, settings):
    page_canvas.saveState()
    page_canvas.setLineWidth(settings["preview_line_width"])
    for name, occurrences in labels.items():
        is_marker = name.startswith("#")
        color = settings["marker_preview_color" if is_marker else "preview_color"]
        page_canvas.setStrokeColor(HexColor(color))
        for bounds in occurrences:
            width = subtract(bounds.right, bounds.left)
            height = subtract(bounds.top, bounds.bottom)
            page_canvas.rect(
                bounds.left, bounds.bottom, width, height, stroke=1, fill=0
            )
    page_canvas.restoreState()


def save_bounding_box_previews(template_path, output_dir, config):
    for page_index in range(len(config["pages"])):
        template = load_template_page(template_path, page_index, config)
        buffer, page_canvas = create_overlay(template.page)
        draw_bounding_boxes(page_canvas, template.labels, config["bounding_boxes"])
        writer = PdfWriter()
        add_page_with_overlay(writer, template.page, buffer, page_canvas)

        page_number = add(page_index, 1)
        output_path = output_dir / f"template_page_{page_number}_boxes.pdf"
        with output_path.open("wb") as destination:
            writer.write(destination)
        LOGGER.info("Saved bounding box preview to %s", output_path)


def export_bounding_boxes(template_path, config):
    settings = config["bounding_boxes"]
    boxes = []
    for page_index in range(len(config["pages"])):
        template = load_template_page(template_path, page_index, config)
        for name, occurrences in template.labels.items():
            for occurrence, bounds in enumerate(occurrences):
                boxes.append({
                    "name": name,
                    "page": add(page_index, 1),
                    "occurrence": occurrence,
                    "left": bounds.left,
                    "bottom": bounds.bottom,
                    "right": bounds.right,
                    "top": bounds.top,
                    "width": subtract(bounds.right, bounds.left),
                    "height": subtract(bounds.top, bounds.bottom),
                })

    export = {
        "template": str(template_path.relative_to(PROJECT_ROOT)),
        "coordinate_system": settings["coordinate_system"],
        "boxes": boxes,
    }
    output_path = PROJECT_ROOT / settings["export_json"]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(export, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    LOGGER.info("Exported %d template bounding boxes to %s", len(boxes), output_path)


# --- Profile PDF generation --------------------------------------------------


def create_paragraph_style(settings):
    return ParagraphStyle(
        settings["paragraph_style_name"],
        fontName=settings["font_name"],
        fontSize=settings["font_size"],
        leading=settings["line_leading"],
        textColor=HexColor(settings["color"]),
    )


def render_profile(profile, template_path, config, style):
    photo_settings = config["photo"]
    writer = PdfWriter()
    for page_index, page_config in enumerate(config["pages"]):
        template = load_template_page(template_path, page_index, config)
        buffer, page_canvas = create_overlay(template.page)

        if photo_settings and page_index == photo_settings["page_index"]:
            draw_profile_photo(page_canvas, profile, photo_settings)
        for field in page_config["fields"]:
            draw_field(page_canvas, template, field, profile, config)
        if page_index == 0:
            draw_gender_mark(page_canvas, template, profile, config)
        for box in page_config.get("boxes", []):
            draw_text_box(page_canvas, template, box, profile, config, style)

        output_page = add_page_with_overlay(
            writer, template.page, buffer, page_canvas
        )
        remove_marker_annotations(output_page)
    return writer


def get_profile_name(profile, settings):
    name_parts = [str(get_value(profile, path)) for path in settings["name_paths"]]
    return settings["name_separator"].join(name_parts) or settings["fallback_name"]


def create_profile_pdfs(profiles, template_path, output_dir, config):
    settings = config["filename"]
    style = create_paragraph_style(config["text"])
    first_index = settings["index_start"]
    created_count = 0
    for index, profile in enumerate(profiles, start=first_index):
        writer = render_profile(profile, template_path, config, style)

        name = get_profile_name(profile, settings)
        MATH_LOGGER.info(
            "Profile output index selected by enumerate(start=%r): %r",
            first_index, index,
        )
        index_text = str(index).zfill(settings["index_width"])
        output_path = output_dir / settings["pattern"].format(
            index=index_text, name=name
        )
        try:
            with output_path.open("wb") as destination:
                writer.write(destination)
        except OSError:
            LOGGER.exception(
                "Could not create PDF for profile %r at %s", name, output_path
            )
            continue
        created_count = add(created_count, 1)
        LOGGER.info("Created profile %s", index_text)
    return created_count


def remove_old_pdfs(output_dir, pattern):
    for old_pdf in output_dir.glob(pattern):
        old_pdf.unlink()


def main():
    configure_logging()
    config = load_config()
    template_path = PROJECT_ROOT / config["template_pdf"]
    output_dir = PROJECT_ROOT / config["output_dir"]
    preview_dir = PROJECT_ROOT / config["output_box"]

    profiles = load_profiles(PROJECT_ROOT / config["data_json"], config["encoding"])
    validate_template(template_path, config["expected_pages"])
    output_dir.mkdir(parents=True, exist_ok=True)
    preview_dir.mkdir(parents=True, exist_ok=True)

    save_bounding_box_previews(template_path, preview_dir, config)
    export_bounding_boxes(template_path, config)

    remove_old_pdfs(output_dir, config["filename"]["cleanup_glob"])
    created_count = create_profile_pdfs(profiles, template_path, output_dir, config)
    LOGGER.info(
        "Created %d of %d profile PDFs in %s",
        created_count, len(profiles), output_dir,
    )


if __name__ == "__main__":
    main()


"""Fill the profile PDF template with scraped profile data.

For every profile, each template page goes through three steps:

1. Detect: find the labels, "#marker" annotations and input lines on the page.
2. Draw: write the profile values on a transparent overlay at those positions.
3. Merge: place the overlay on top of the template page.

Positions, field mappings and styles come from ``config/profile_pdf_config.json``.
All coordinates are PDF points with the origin at the bottom-left of the page.
"""