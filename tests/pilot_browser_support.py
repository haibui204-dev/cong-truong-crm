"""Small helpers shared by the synthetic localhost browser suites."""
from contextlib import contextmanager
import os
from pathlib import Path


@contextmanager
def failure_screenshot(context, suite, width, height):
    """Capture the current synthetic page before its browser context closes."""
    try:
        yield
    except Exception:
        directory = os.environ.get("CRM_SCREENSHOTS")
        if directory and context.pages:
            try:
                destination = Path(directory)
                destination.mkdir(parents=True, exist_ok=True)
                context.pages[-1].screenshot(
                    path=str(destination / f"failure-{suite}-{width}x{height}.png"))
            except Exception:
                pass  # A capture failure must not hide the original test failure.
        raise
