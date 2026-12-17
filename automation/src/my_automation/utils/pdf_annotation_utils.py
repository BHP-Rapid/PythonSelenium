"""Helpers for working with PDF text marker annotations."""

from pypdf.generic import ArrayObject, FloatObject, NameObject


def align_marker_annotations(page, marker_names):
    """Align configured marker annotations to the smallest left coordinate.

    Each annotation keeps its original width and vertical position.
    """
    wanted = set(marker_names)
    annotations = page.get("/Annots")
    if not annotations or not wanted:
        return

    matches = []
    for annotation_ref in annotations.get_object():
        annotation = annotation_ref.get_object()
        marker = str(annotation.get("/Contents", "")).strip()
        if marker not in wanted or "/Rect" not in annotation:
            continue
        rect = annotation["/Rect"]
        left, bottom, right, top = map(float, rect)
        matches.append((annotation, left, right, bottom, top))

    if not matches:
        return

    aligned_left = min(left for _, left, _, _, _ in matches)
    for annotation, left, right, bottom, top in matches:
        width = right - left
        annotation[NameObject("/Rect")] = ArrayObject([
            FloatObject(aligned_left),
            FloatObject(bottom),
            FloatObject(aligned_left + width),
            FloatObject(top),
        ])
