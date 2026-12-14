"""Create one PDF per team-season using config/pdf_config.json."""
from datetime import date
from io import BytesIO
from pathlib import Path
import json
import re

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import HexColor
from reportlab.pdfgen import canvas

from my_automation.utils.pdf_form_utils import detect_form_geometry, find_field_line

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = PROJECT_ROOT / "config" / "pdf_config.json"


def load_config():
    with CONFIG_PATH.open(encoding="utf-8-sig") as config_file:
        return json.load(config_file)


def safe_filename_part(value, config):
    return re.sub(
        config["invalid_characters_pattern"],
        config["replacement"],
        str(value),
    ).strip(config["strip_characters"])


def build_team_page(page_size, row, config, template_path):
    """Return a template page filled with one team's season statistics."""
    width, height = page_size
    form = config["form"]
    buffer = BytesIO()
    page_canvas = canvas.Canvas(buffer, pagesize=(width, height))
    page_canvas.setFillColor(HexColor(form["text_color"]))
    page_canvas.setFont(form["font_name"], form["font_size"])

    template_reader = PdfReader(str(template_path))
    template_page = template_reader.pages[0]
    labels, lines = detect_form_geometry(template_page, template_reader)
    for field in form["fields"]:
        key = field["key"]
        value = form["league_value"] if key == "league" else row.get(key, "") or form["empty_value"]
        if key == "plus_minus" and value != form["empty_value"]:
            value = form["plus_minus_format"].format(int(value))
        line = find_field_line(labels, lines, field["label"])
        page_canvas.drawString(line["left"], line["y"] + field["line_offset"], str(value))

    page_canvas.setFont(form["font_name"], form["footer_font_size"])
    footer = form["footer_labels"]
    completed_line = find_field_line(labels, lines, footer["completed_by"])
    date_line = find_field_line(labels, lines, footer["date"])
    page_canvas.drawString(completed_line["left"], completed_line["y"] + form["footer_line_offset"], form["completed_by_value"])
    page_canvas.drawString(date_line["left"], date_line["y"] + form["footer_line_offset"], date.today().strftime(form["date_format"]))
    page_canvas.save()
    buffer.seek(0)

    reader = PdfReader(str(template_path))
    writer = PdfWriter()
    writer.add_page(reader.pages[0])
    writer.pages[0].merge_page(PdfReader(buffer).pages[0])
    return writer.pages[0]


def main():
    config = load_config()
    template_path = PROJECT_ROOT / config["template_pdf"]
    data_path = PROJECT_ROOT / config["data_json"]
    output_dir = PROJECT_ROOT / config["output_dir"]

    with data_path.open(encoding="utf-8") as source:
        records = json.load(source)[:config["expected_records"]]
    if len(records) != config["expected_records"]:
        raise SystemExit(
            f"Expected {config['expected_records']} records, found {len(records)}"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    base_page = PdfReader(str(template_path)).pages[0]
    page_size = (float(base_page.mediabox.width), float(base_page.mediabox.height))
    filename = config["filename"]

    for row in records:
        team = safe_filename_part(row["team"], filename)
        season = safe_filename_part(
            row.get("year") or row.get("season") or filename["season_fallback"],
            filename,
        )
        output_path = output_dir / (
            f"{team}{filename['separator']}{season}{filename['extension']}"
        )
        writer = PdfWriter()
        writer.add_page(build_team_page(page_size, row, config, template_path))
        with output_path.open("wb") as destination:
            writer.write(destination)
        print(f"Created {output_path.name}")

    print(f"Created {len(records)} team-season PDFs in {output_dir}")


if __name__ == "__main__":
    main()

