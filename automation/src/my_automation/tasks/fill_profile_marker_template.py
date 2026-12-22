"""Fill the profile PDF template using "#marker" annotations as positions.

Each marker in the template (for example "#first_name") shows where one value
goes. ``config/profile_marker_pdf_config.json`` maps markers to profile values.

The photo goes in the frame (a rectangle drawn on the template) that contains
the "#photo" marker, so moving or resizing the frame needs no config change.

Hand-placed markers are never perfectly even, so single-line values are placed
relative to the underline below their marker. The user enters one height and one
left margin, which are used for every field:

    x = underline.left + left margin
    y = underline.y + height

To add a field: put a new marker in the template PDF, then add it to the config.
All coordinates are PDF points with the origin at the bottom-left of the page.
"""
from dataclasses import dataclass
from io import BytesIO
import json
import logging
from pathlib import Path
from xml.sax.saxutils import escape

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

from my_automation.logger import setup_logging
from my_automation.utils.pdf_annotation_utils import remove_marker_annotations
from my_automation.utils.pdf_bounding_boxes import (
    save_bounding_box_preview,
    save_bounding_boxes_json,
)
from my_automation.utils.pdf_template_layout import (
    find_frame,
    find_marker,
    find_underlines,
    read_markers,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = PROJECT_ROOT / "config" / "profile_marker_pdf_config.json"
LOG_PATH = PROJECT_ROOT / "logs" / "fill_profile_marker_template.log"
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class FieldSpacing:
    """Distance from an underline to the start of the value written on it."""

    height: float
    left_margin: float


# --- Input -------------------------------------------------------------------


def load_json(path):
    with path.open(encoding="utf-8-sig") as source:
        return json.load(source)


def get_value(record, path):
    """Follow a list of keys into nested dictionaries."""
    for key in path:
        record = record[key]
    return record


def get_marker_names(fields):
    return [field["marker"] for field in fields]


def get_text(profile, path, config):
    return str(get_value(profile, path) or config["missing_value"])


# --- User input --------------------------------------------------------------


def ask_number(label, values):
    """Ask for a number between the lowest and highest of the given values."""
    minimum, maximum = round(min(values), 1), round(max(values), 1)
    while True:
        answer = input(f"{label} (minimum {minimum}, maximum {maximum}): ")
        try:
            number = float(answer)
        except ValueError:
            print("Please enter a number, for example 3 or 3.5.")
            continue
        if minimum <= number <= maximum:
            return number
        print(f"Please enter a number between {minimum} and {maximum}.")


def ask_field_spacing(template_path, config):
    """Show how uneven the markers are and ask for one value to use instead."""
    reader = PdfReader(str(template_path))
    pairs = [
        pair
        for page, page_config in zip(reader.pages, config["pages"])
        for pair in find_underlines(
            page, reader, get_marker_names(page_config.get("fields", []))
        )
    ]
    print("Spacing for all fields, in PDF points (1 point = 0.35 mm)")
    return FieldSpacing(
        height=ask_number(
            "Height above the line", [marker.bottom - line.y for marker, line in pairs]
        ),
        left_margin=ask_number(
            "Left margin", [marker.left - line.left for marker, line in pairs]
        ),
    )


# --- Drawing -----------------------------------------------------------------


def draw_fields(page_canvas, underlines, fields, spacing, profile, config):
    """Write each single-line value at the same distance from its underline."""
    text = config["text"]
    page_canvas.setFont(text["font_name"], text["font_size"])
    page_canvas.setFillColor(HexColor(text["color"]))
    for field, (_, line) in zip(fields, underlines):
        page_canvas.drawString(
            line.left + spacing.left_margin,
            line.y + spacing.height,
            get_text(profile, field["path"], config),
        )


def draw_text_box(page_canvas, markers, box, profile, config):
    """Write a wrapped, multi-line value downwards from the top of its marker."""
    text = config["text"]
    style = ParagraphStyle(
        "profile_value",
        fontName=text["font_name"],
        fontSize=text["font_size"],
        leading=text["line_leading"],
        textColor=HexColor(text["color"]),
    )
    marker = find_marker(markers, box["marker"])
    paragraph = Paragraph(escape(get_text(profile, box["path"], config)), style)
    _, height = paragraph.wrap(box["width"], box["height"])
    if height > box["height"]:
        LOGGER.warning("Text for %s is taller than its box", box["marker"])
    paragraph.drawOn(page_canvas, marker.left, marker.top - height)


def draw_gender_mark(page_canvas, markers, settings, profile):
    """Draw the mark at the marker of the matching gender option, if any."""
    gender = str(get_value(profile, settings["path"])).casefold()
    marker_name = settings["markers"].get(gender)
    if not marker_name:
        return
    marker = find_marker(markers, marker_name)
    page_canvas.setFont(settings["font_name"], settings["font_size"])
    page_canvas.setFillColor(HexColor(settings["color"]))
    y = marker.bottom + settings["baseline_offset"]
    page_canvas.drawString(marker.left, y, settings["text"])


def draw_photo(page_canvas, frame, settings, profile):
    """Draw the photo in its frame; skip it when the profile has no photo."""
    photo = profile.get("photo")
    if not photo:
        return
    photo_path = PROJECT_ROOT / photo  # An absolute photo path is kept as is.
    if not photo_path.is_file():
        LOGGER.warning("Profile photo not found: %s", photo_path)
        return
    position = (frame.left, frame.bottom, frame.width, frame.height)
    page_canvas.drawImage(
        str(photo_path), *position,
        preserveAspectRatio=True, anchor="c", mask="auto",
    )
    page_canvas.setStrokeColor(HexColor(settings["border_color"]))
    page_canvas.setLineWidth(settings["border_width"])
    page_canvas.rect(*position, stroke=1, fill=0)


# --- PDF generation ----------------------------------------------------------


def fill_page(page, pdf, page_config, spacing, profile, config):
    """Draw the profile values on top of a template page."""
    markers = read_markers(page)
    fields = page_config.get("fields", [])
    underlines = find_underlines(page, pdf, get_marker_names(fields))
    photo_settings = page_config.get("photo")
    if photo_settings:
        photo_frame = find_frame(page, pdf, photo_settings["marker"])
    buffer = BytesIO()
    page_size = (float(page.mediabox.width), float(page.mediabox.height))
    page_canvas = canvas.Canvas(buffer, pagesize=page_size)

    if photo_settings:
        draw_photo(page_canvas, photo_frame, photo_settings, profile)
    draw_fields(page_canvas, underlines, fields, spacing, profile, config)
    if "gender_mark" in page_config:
        draw_gender_mark(page_canvas, markers, page_config["gender_mark"], profile)
    for box in page_config.get("boxes", []):
        draw_text_box(page_canvas, markers, box, profile, config)

    page_canvas.save()
    buffer.seek(0)
    page.merge_page(PdfReader(buffer).pages[0])
    remove_marker_annotations(page)


def fill_template(template_path, spacing, profile, config):
    """Return a PdfWriter containing the filled template for one profile."""
    writer = PdfWriter(clone_from=str(template_path))
    if len(writer.pages) != len(config["pages"]):
        raise ValueError(
            f"Expected {len(config['pages'])} template pages; "
            f"found {len(writer.pages)}"
        )
    for page, page_config in zip(writer.pages, config["pages"]):
        fill_page(page, writer, page_config, spacing, profile, config)
    return writer


def get_output_name(index, profile, settings):
    name = " ".join(str(get_value(profile, path)) for path in settings["name_paths"])
    return settings["pattern"].format(index=index, name=name.strip() or "person")


def main():
    setup_logging(LOG_PATH)
    config = load_json(CONFIG_PATH)
    template_path = PROJECT_ROOT / config["template_pdf"]
    output_dir = PROJECT_ROOT / config["output_dir"]
    profiles = load_json(PROJECT_ROOT / config["data_json"])
    if not profiles:
        raise SystemExit(f"No profiles found in {config['data_json']}")

    spacing = ask_field_spacing(template_path, config)
    LOGGER.info("Using %s", spacing)

    preview_path = PROJECT_ROOT / config["bounding_box_preview"]
    save_bounding_box_preview(template_path, preview_path)
    LOGGER.info("Saved bounding box preview to %s", preview_path)
    json_path = PROJECT_ROOT / config["bounding_box_json"]
    box_count = save_bounding_boxes_json(template_path, json_path)
    LOGGER.info("Saved %d bounding boxes to %s", box_count, json_path)

    output_dir.mkdir(parents=True, exist_ok=True)
    for old_pdf in output_dir.glob(config["filename"]["cleanup_glob"]):
        old_pdf.unlink()

    created_count = 0
    for index, profile in enumerate(profiles, start=1):
        writer = fill_template(template_path, spacing, profile, config)
        output_path = output_dir / get_output_name(index, profile, config["filename"])
        try:
            with output_path.open("wb") as destination:
                writer.write(destination)
        except OSError:
            LOGGER.exception("Could not create %s", output_path)
            continue
        created_count += 1
        LOGGER.info("Created %s", output_path.name)
    LOGGER.info(
        "Created %d of %d profile PDFs in %s", created_count, len(profiles), output_dir
    )


if __name__ == "__main__":
    main()
