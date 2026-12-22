"""Find the bounding boxes of a PDF's text and "#" markers, for debugging.

``save_bounding_box_preview`` outlines text in red and "#" marker annotations in
blue, so you can see what the fill scripts detect. ``save_bounding_boxes_json``
writes the same boxes as coordinates.

All coordinates are PDF points with the origin at the bottom-left of the page.
"""
from dataclasses import asdict, dataclass
from io import BytesIO
import json

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

TEXT_COLOR = "#ff0000"  # Red.
MARKER_COLOR = "#0077d9"  # Blue.
FALLBACK_FONT = "Helvetica"
# Text height relative to the font size, measured from the baseline.
TEXT_BOTTOM_FACTOR = 0.25  # Below the baseline, for letters such as "g" and "p".
TEXT_TOP_FACTOR = 0.8  # Above the baseline, for capital letters.


@dataclass(frozen=True)
class Box:
    """Rectangle around a piece of text or a marker."""

    name: str
    kind: str  # "text" or "marker".
    left: float
    bottom: float
    right: float
    top: float


def find_text_boxes(page):
    """Return a Box for every piece of text on the page."""
    boxes = []

    def collect_text(text, _cm, text_matrix, font, font_size):
        text = text.strip()
        if not text:
            return
        left, baseline = float(text_matrix[4]), float(text_matrix[5])
        font_name = str(font.get("/BaseFont", FALLBACK_FONT)).lstrip("/")
        try:
            width = stringWidth(text, font_name, font_size)
        except KeyError:  # A font ReportLab does not know; close enough.
            width = stringWidth(text, FALLBACK_FONT, font_size)
        boxes.append(Box(
            name=text,
            kind="text",
            left=left,
            bottom=baseline - font_size * TEXT_BOTTOM_FACTOR,
            right=left + width,
            top=baseline + font_size * TEXT_TOP_FACTOR,
        ))

    page.extract_text(visitor_text=collect_text)
    return boxes


def find_marker_boxes(page):
    """Return a Box for every "#" marker annotation on the page."""
    boxes = []
    for annotation_ref in page.get("/Annots") or []:
        annotation = annotation_ref.get_object()
        name = str(annotation.get("/Contents", "")).strip()
        if name.startswith("#") and "/Rect" in annotation:
            left, bottom, right, top = map(float, annotation["/Rect"])
            boxes.append(Box(name, "marker", left, bottom, right, top))
    return boxes


def draw_boxes(page_canvas, boxes, color):
    page_canvas.setStrokeColor(HexColor(color))
    for box in boxes:
        page_canvas.rect(
            box.left, box.bottom, box.right - box.left, box.top - box.bottom,
            stroke=1, fill=0,
        )


def save_bounding_box_preview(pdf_path, output_path):
    """Save a copy of the PDF with text boxed in red and markers in blue."""
    writer = PdfWriter(clone_from=str(pdf_path))
    for page in writer.pages:
        buffer = BytesIO()
        page_size = (float(page.mediabox.width), float(page.mediabox.height))
        page_canvas = canvas.Canvas(buffer, pagesize=page_size)
        page_canvas.setLineWidth(1)
        draw_boxes(page_canvas, find_text_boxes(page), TEXT_COLOR)
        draw_boxes(page_canvas, find_marker_boxes(page), MARKER_COLOR)
        page_canvas.save()
        buffer.seek(0)
        page.merge_page(PdfReader(buffer).pages[0])

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as destination:
        writer.write(destination)


def save_bounding_boxes_json(pdf_path, output_path):
    """Save the coordinates of every text and marker box as JSON.

    Returns the number of boxes saved.
    """
    boxes = []
    for page_number, page in enumerate(PdfReader(str(pdf_path)).pages, start=1):
        for box in find_text_boxes(page) + find_marker_boxes(page):
            boxes.append({
                "page": page_number,
                **asdict(box),
                "width": box.right - box.left,
                "height": box.top - box.bottom,
            })

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps({
            "pdf": pdf_path.name,
            "coordinate_system": "PDF points; origin at bottom-left",
            "boxes": boxes,
        }, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return len(boxes)
