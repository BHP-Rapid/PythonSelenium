from dataclasses import dataclass

from pypdf.generic import ContentStream


@dataclass(frozen=True)
class Marker:
    """Position of a marker annotation on the page."""

    left: float
    right: float
    bottom: float
    top: float


@dataclass(frozen=True)
class Line:
    """Horizontal line drawn on the template."""

    left: float
    right: float
    y: float


@dataclass(frozen=True)
class Rectangle:
    """Rectangle drawn on the template, such as the photo frame."""

    left: float
    bottom: float
    width: float
    height: float

    def contains(self, marker):
        """Return whether the centre of the marker is inside the rectangle."""
        x = (marker.left + marker.right) / 2
        y = (marker.bottom + marker.top) / 2
        return (
            self.left <= x <= self.left + self.width
            and self.bottom <= y <= self.bottom + self.height
        )



def read_markers(page):
    """Return every "#" marker on the page by name."""
    markers = {}
    for annotation_ref in page.get("/Annots") or []:
        annotation = annotation_ref.get_object()
        name = str(annotation.get("/Contents", "")).strip()
        if not name.startswith("#"):
            continue
        if name in markers:
            raise ValueError(f"Marker used more than once on a page: {name}")
        left, bottom, right, top = map(float, annotation["/Rect"])
        markers[name] = Marker(left, right, bottom, top)
    return markers


def find_marker(markers, name):
    if name not in markers:
        raise ValueError(f"Marker not found in template: {name}")
    return markers[name]


def read_horizontal_lines(page, pdf):
    """Return the lines drawn left to right on the page."""
    lines = []
    start = None
    for operands, operator in ContentStream(page.get_contents(), pdf).operations:
        if operator == b"m":  # Move to a point.
            start = tuple(map(float, operands))
        elif operator == b"l" and start:  # Draw a line to a point.
            end = tuple(map(float, operands))
            if abs(start[1] - end[1]) < 0.1 and end[0] > start[0]:
                lines.append(Line(left=start[0], right=end[0], y=start[1]))
            start = end
    return lines


def read_rectangles(page, pdf):
    """Return the rectangles drawn on the page."""
    rectangles = []
    for operands, operator in ContentStream(page.get_contents(), pdf).operations:
        if operator == b"re":  # Rectangle: left, bottom, width, height.
            left, bottom, width, height = map(float, operands)
            # A negative size means the rectangle was drawn leftwards or downwards.
            rectangles.append(Rectangle(
                left=min(left, left + width),
                bottom=min(bottom, bottom + height),
                width=abs(width),
                height=abs(height),
            ))
    return rectangles


def find_frame(page, pdf, marker_name):
    """Return the smallest rectangle around a marker, such as the photo frame."""
    marker = find_marker(read_markers(page), marker_name)
    frames = [
        rectangle for rectangle in read_rectangles(page, pdf)
        if rectangle.contains(marker)
    ]
    if not frames:
        raise ValueError(f"No frame found around marker {marker_name}")
    return min(frames, key=lambda frame: frame.width * frame.height)


def find_underlines(page, pdf, marker_names):
    """Return (marker, underline) for each marker: the nearest line below it."""
    markers = read_markers(page)
    lines = read_horizontal_lines(page, pdf)
    pairs = []
    for name in marker_names:
        marker = find_marker(markers, name)
        lines_below = [
            line for line in lines
            if line.y < marker.top
            and line.left < marker.right
            and line.right > marker.left
        ]
        if not lines_below:
            raise ValueError(f"No underline found below marker {name}")
        pairs.append((marker, max(lines_below, key=lambda line: line.y)))
    return pairs

"""Read the layout of a PDF template: "#" markers, lines and rectangles.

Markers are annotations whose text starts with "#", added in a PDF viewer to show
where a value goes. Lines and rectangles are read from the page's drawing
instructions, so underlines and frames can be found next to a marker.

All coordinates are PDF points with the origin at the bottom-left of the page.
"""