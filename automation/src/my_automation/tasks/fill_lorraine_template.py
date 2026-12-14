"""Create one two-page Information Form PDF per Lorraine member."""
from io import BytesIO
from pathlib import Path
import json
from xml.sax.saxutils import escape

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

from my_automation.utils.pdf_form_utils import detect_form_geometry, find_field_line

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = PROJECT_ROOT / "config" / "lorraine_pdf_config.json"


def load_config():
    with CONFIG_PATH.open(encoding="utf-8-sig") as source:
        return json.load(source)


def safe_filename(value, fallback_name):
    return str(value) if value not in (None, "") else fallback_name


def main():
    config = load_config()
    data_path = PROJECT_ROOT / config["data_json"]
    template_path = PROJECT_ROOT / config["template_pdf"]
    output_dir = PROJECT_ROOT / config["output_dir"]

    with data_path.open(encoding=config["input_encoding"]) as source:
        records = json.load(source)
    if len(records) < config["minimum_records"]:
        raise SystemExit(f"No member records found in {data_path}")

    output_dir.mkdir(parents=True, exist_ok=True)
    for old_pdf in output_dir.glob("*.pdf"):
        if old_pdf.stem.split("_", 1)[0].isdigit():
            old_pdf.unlink()

    form = config["form"]
    style = ParagraphStyle(
        form["style_name"],
        fontName=form["font_name"],
        fontSize=form["font_size"],
        leading=form["line_leading"],
        textColor=HexColor(form["text_color"]),
    )
    page_number_config = form["page_number"]

    template_page_count = len(PdfReader(str(template_path)).pages)
    for index, person in enumerate(records, start=config["filename"]["index_start"]):
        writer = PdfWriter()
        # Load a fresh page object each time to keep merged page content independent.
        for page_index in range(template_page_count):
            page_number = page_number_config["start"] + page_index
            template_page = PdfReader(str(template_path)).pages[page_index]
            page_size = (
                float(template_page.mediabox.width),
                float(template_page.mediabox.height),
            )
            labels, lines = detect_form_geometry(template_page, PdfReader(str(template_path)))
            buffer = BytesIO()
            page_canvas = canvas.Canvas(buffer, pagesize=page_size)
            for field in form["fields"]:
                value = Paragraph(
                    escape(str(person.get(field["key"], "") or config["missing_value"])),
                    style,
                )
                line = find_field_line(labels, lines, field["label"])
                available_width = line["right"] - line["left"] - form["right_margin"]
                _, height = value.wrap(available_width, field["max_height"])
                value.drawOn(page_canvas, line["left"], line["y"] + field["line_offset"] - height)

            page_canvas.setFont(form["font_name"], page_number_config["font_size"])
            # Move the page number by editing x/y under form.page_number in config/lorraine_pdf_config.json.
            page_canvas.drawString(
                page_number_config["x"],
                page_number_config["y"],
                page_number_config["format"].format(number=page_number),
            )
            page_canvas.save()
            buffer.seek(0)

            writer.add_page(template_page)
            writer.pages[-1].merge_page(PdfReader(buffer).pages[0])

        filename_config = config["filename"]
        name = safe_filename(
            person.get(filename_config["name_field_key"], ""),
            filename_config["fallback_name"],
        )
        index_text = str(index).zfill(filename_config["index_width"])
        filename = filename_config["pattern"].format(index=index_text, name=name)
        output_path = output_dir / filename
        try:
            destination = output_path.open("wb")
        except OSError:
            filename = filename_config["pattern"].format(
                index=index_text,
                name=filename_config["fallback_name"],
            )
            output_path = output_dir / filename
            destination = output_path.open("wb")
        with destination:
            writer.write(destination)
        print(f"Created person {index_text}")

    print(f"Created {len(records)} member PDFs in {output_dir}")


if __name__ == "__main__":
    main()

