"""Create one filled staff-directory PDF per person."""
from io import BytesIO
from pathlib import Path
import json
import re
from xml.sax.saxutils import escape

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

from my_automation.utils.pdf_form_utils import detect_form_geometry, find_field_line

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = PROJECT_ROOT / "config" / "staff_pdf_config.json"


def load_config():
    with CONFIG_PATH.open(encoding="utf-8-sig") as source:
        return json.load(source)


def draw_wrapped(page_canvas, value, field, line, style, missing_value):
    paragraph = Paragraph(escape(str(value or missing_value)), style)
    width = line["right"] - line["left"]
    _, height = paragraph.wrap(width, field["max_height"])
    paragraph.drawOn(page_canvas, line["left"], line["y"] + field["line_offset"] - height)


def main():
    config = load_config()
    data_path = PROJECT_ROOT / config["data_json"]
    template_path = PROJECT_ROOT / config["template_pdf"]
    output_dir = PROJECT_ROOT / config["output_dir"]

    with data_path.open(encoding=config["input_encoding"]) as source:
        records = json.load(source)
    if len(records) < config["expected_minimum_records"]:
        raise SystemExit(f"No staff records found in {data_path}")

    output_dir.mkdir(parents=True, exist_ok=True)
    size = PdfReader(str(template_path)).pages[0].mediabox
    page_size = (float(size.width), float(size.height))
    form = config["form"]
    style = ParagraphStyle(
        form["paragraph_style_name"],
        fontName=form["font_name"],
        fontSize=form["font_size"],
        leading=form["line_leading"],
        textColor=HexColor(form["text_color"]),
    )
    naming = config["filename"]

    for index, person in enumerate(records, start=naming["index_start"]):
        buffer = BytesIO()
        page_canvas = canvas.Canvas(buffer, pagesize=page_size)
        page_canvas.setFillColor(HexColor(form["text_color"]))
        page_canvas.setFont(form["font_name"], form["font_size"])
        template_reader = PdfReader(str(template_path))
        template_page = template_reader.pages[0]
        labels, lines = detect_form_geometry(template_page, template_reader)
        for field in form["fields"]:
            line = find_field_line(labels, lines, field["label"])
            draw_wrapped(
                page_canvas,
                person.get(field["key"]),
                field,
                line,
                style,
                form["missing_value"],
            )
        page_canvas.save()
        buffer.seek(0)

        page_reader = PdfReader(str(template_path))
        writer = PdfWriter()
        writer.add_page(page_reader.pages[0])
        writer.pages[0].merge_page(PdfReader(buffer).pages[0])

        name = person.get("name", naming["fallback_name"])
        safe_name = re.sub(
            naming["invalid_characters_pattern"],
            naming["replacement"],
            str(name),
        ).strip(naming["strip_characters"]) or naming["fallback_name"]
        prefix = str(index).zfill(naming["index_width"])
        output_path = output_dir / f"{prefix}_{safe_name}{naming['extension']}"
        with output_path.open("wb") as destination:
            writer.write(destination)
        print(f"Created {output_path.name}")

    print(f"Created {len(records)} staff PDFs in {output_dir}")


if __name__ == "__main__":
    main()

