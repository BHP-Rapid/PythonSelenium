"""Locate PDF form fields from their text labels and underline bounding boxes."""
from pypdf.generic import ContentStream
from reportlab.pdfbase.pdfmetrics import stringWidth


def detect_form_geometry(page, reader):
    labels = {}

    def collect_text(text, cm, tm, font, font_size):
        label = " ".join(text.split()).upper()
        if not label:
            return
        font_name = str(font.get("/BaseFont", "/Helvetica")).lstrip("/")
        left, baseline = float(tm[4]), float(tm[5])
        width = stringWidth(label, font_name, font_size)
        labels.setdefault(label, []).append({
            "left": left,
            "right": left + width,
            "baseline": baseline,
            "bottom": baseline - float(font_size) * 0.25,
        })

    page.extract_text(visitor_text=collect_text)
    lines = []
    current = None
    for operands, operator in ContentStream(page.get_contents(), reader).operations:
        if operator == b"m":
            current = (float(operands[0]), float(operands[1]))
        elif operator == b"l" and current:
            end = (float(operands[0]), float(operands[1]))
            if abs(current[1] - end[1]) < 0.1 and end[0] > current[0]:
                lines.append({"left": current[0], "right": end[0], "y": current[1]})
            current = end
    return labels, lines


def find_field_line(labels, lines, label, max_gap=40):
    label = " ".join(label.split()).upper()
    matches = labels.get(label, [])
    if not matches:
        raise ValueError(f"Template label not found: {label}")
    box = matches[0]
    candidates = [
        line for line in lines
        if abs(line["left"] - box["left"]) <= 3
        and 0 < box["bottom"] - line["y"] <= max_gap
    ]
    if not candidates:
        raise ValueError(f"No input underline found below template label: {label}")
    return min(candidates, key=lambda line: box["bottom"] - line["y"])
