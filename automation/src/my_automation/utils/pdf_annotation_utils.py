"""Helpers for working with PDF text marker annotations."""

import logging

from pypdf.generic import ArrayObject, FloatObject, NameObject

MATH_LOGGER = logging.getLogger("my_automation.pdf_math")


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
        aligned_right = aligned_left + width
        MATH_LOGGER.info("%s - %s = %r (annotation width)", right, left, width)
        MATH_LOGGER.info(
            "%s + %s = %r (aligned annotation right)",
            aligned_left,
            width,
            aligned_right,
        )
        annotation[NameObject("/Rect")] = ArrayObject([
            FloatObject(aligned_left),
            FloatObject(bottom),
            FloatObject(aligned_right),
            FloatObject(top),
        ])


def get_marker_annotation_bounds(page, marker_names):
    """Align markers and return their rectangles in text-bounds format."""
    marker_names = set(marker_names)
    align_marker_annotations(page, marker_names)
    bounds_by_marker = {}
    annotations = page.get("/Annots")
    if not annotations:
        return bounds_by_marker

    for annotation_ref in annotations.get_object():
        annotation = annotation_ref.get_object()
        marker = str(annotation.get("/Contents", "")).strip()
        if marker not in marker_names or "/Rect" not in annotation:
            continue
        left, bottom, right, top = map(float, annotation["/Rect"])
        bounds_by_marker.setdefault(marker, []).append({
            "left": left,
            "right": right,
            "bottom": bottom,
            "top": top,
            "baseline": bottom,
        })
    return bounds_by_marker


def remove_marker_annotations(page):
    """Remove marker annotations after their positions have been used."""
    annotations = page.get("/Annots")
    if not annotations:
        return
    page[NameObject("/Annots")] = ArrayObject([
        annotation_ref
        for annotation_ref in annotations.get_object()
        if not str(
            annotation_ref.get_object().get("/Contents", "")
        ).strip().startswith("#")
    ])
