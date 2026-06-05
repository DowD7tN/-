"""Helper utilities for the auto-fishing bot.

Includes bounding-box math, image utilities, FPS counter, and other
small functions used across modules.
"""
import time
from collections import deque
from typing import Deque, Tuple


# ---- Bounding Box Helpers -------------------------------------------------

def roi_to_bbox(roi: dict) -> Tuple[int, int, int, int]:
    """Convert an ROI dict (x, y, width, height) to MSS bbox (left, top, right, bottom)."""
    x, y, w, h = roi["x"], roi["y"], roi["width"], roi["height"]
    return (x, y, x + w, y + h)


def clamp_roi_to_screen(roi: dict, screen_w: int, screen_h: int) -> dict:
    """Clamp an ROI dict to be within screen bounds."""
    x = max(0, min(roi["x"], screen_w - 1))
    y = max(0, min(roi["y"], screen_h - 1))
    w = min(roi["width"], screen_w - x)
    h = min(roi["height"], screen_h - y)
    return {"x": x, "y": y, "width": w, "height": h}


# ---- FPS Counter -----------------------------------------------------------

class FPSCounter:
    """Running-average FPS counter over a configurable window."""

    def __init__(self, window_size: int = 60) -> None:
        self._timestamps: Deque[float] = deque(maxlen=window_size)

    def tick(self) -> float:
        """Record a frame; return current FPS (0.0 if not enough data)."""
        now = time.perf_counter()
        self._timestamps.append(now)
        if len(self._timestamps) < 2:
            return 0.0
        elapsed = self._timestamps[-1] - self._timestamps[0]
        if elapsed <= 0:
            return 0.0
        return (len(self._timestamps) - 1) / elapsed

    def reset(self) -> None:
        """Clear the timestamp buffer."""
        self._timestamps.clear()


# ---- Image Utilities -------------------------------------------------------

def crop_roi(image, roi: dict):
    """Crop an ROI rectangle from a numpy image array.

    Args:
        image: numpy array (H, W, C) or (H, W).
        roi: dict with x, y, width, height.

    Returns:
        Cropped numpy array.
    """
    import numpy as np
    x, y, w, h = roi["x"], roi["y"], roi["width"], roi["height"]
    return image[y:y + h, x:x + w]


# ---- Time Helpers ----------------------------------------------------------

class Timer:
    """Simple elapsed-time timer."""

    def __init__(self) -> None:
        self._start = time.perf_counter()

    def elapsed(self) -> float:
        """Return seconds since creation or last reset."""
        return time.perf_counter() - self._start

    def reset(self) -> None:
        """Restart the timer."""
        self._start = time.perf_counter()
