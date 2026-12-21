"""Arithmetic helpers that record every PDF layout calculation in a dedicated log.

Using ``subtract(a, b)`` instead of ``a - b`` keeps layout code readable while
still leaving a trace that can be used to debug wrong coordinates.
"""
import logging
from pathlib import Path

MATH_LOGGER = logging.getLogger("my_automation.pdf_math")


def setup_math_logging(log_path):
    """Send calculations to ``log_path`` only, without adding duplicate handlers."""
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    resolved_path = str(log_path.resolve())
    already_configured = any(
        getattr(handler, "baseFilename", None) == resolved_path
        for handler in MATH_LOGGER.handlers
    )
    if already_configured:
        return

    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s"
    ))
    MATH_LOGGER.addHandler(handler)
    MATH_LOGGER.setLevel(logging.INFO)
    MATH_LOGGER.propagate = False


def log_math(operation, result):
    """Log ``operation = result`` and return the result."""
    MATH_LOGGER.info("%s = %r", operation, result)
    return result


def add(first, second):
    return log_math(f"{first} + {second}", first + second)


def subtract(first, *others):
    """Subtract each of ``others`` from ``first``, left to right."""
    result = first
    for other in others:
        result -= other
    return log_math(" - ".join(str(number) for number in (first, *others)), result)


def distance(first, second):
    return log_math(f"abs({first} - {second})", abs(first - second))
