"""Screen and region capture using MSS (Multi-Screen Shot).

Provides a simple CaptureManager that wraps mss for fast screen capture.
Supports capturing full screen, specific monitor, or arbitrary bounding boxes.
"""
import time
from typing import Optional, Tuple

import numpy as np

from src.utils.config_manager import ConfigManager
from src.utils.helpers import roi_to_bbox
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)


class CaptureManager:
    """Manages screen capture via MSS.

    MSS uses OS-level APIs (BitBlt on Windows, XShm on Linux, etc.)
    and is fast enough for our 20 FPS target.
    """

    def __init__(self) -> None:
        self._sct = None
        self._monitor: dict = {}
        self._screen_w: int = 0
        self._screen_h: int = 0

    def initialize(self) -> bool:
        """Initialize MSS and detect primary monitor dimensions.

        Returns:
            True if successful.
        """
        try:
            import mss
            self._sct = mss.mss()
            # Use the primary monitor
            self._monitor = self._sct.monitors[1]
            self._screen_w = self._monitor["width"]
            self._screen_h = self._monitor["height"]
            logger.info(
                f"Screen capture initialized: {self._screen_w}x{self._screen_h}"
            )
            return True
        except ImportError:
            logger.error(
                "mss not installed. Run: pip install mss"
            )
            return False
        except Exception as e:
            logger.error(f"Failed to initialize screen capture: {e}")
            return False

    @property
    def screen_width(self) -> int:
        return self._screen_w

    @property
    def screen_height(self) -> int:
        return self._screen_h

    def capture_full(self) -> np.ndarray:
        """Capture the entire primary monitor as a BGRA numpy array.

        Returns:
            numpy array of shape (H, W, 4) in BGRA format.
        """
        if self._sct is None:
            raise RuntimeError("CaptureManager not initialized")
        img = self._sct.grab(self._monitor)
        return np.array(img)

    def capture_roi(self, roi: dict) -> np.ndarray:
        """Capture a specific region of interest.

        Args:
            roi: dict with x, y, width, height in screen coordinates.

        Returns:
            numpy array of shape (H, W, 4) in BGRA format.
        """
        if self._sct is None:
            raise RuntimeError("CaptureManager not initialized")
        bbox = roi_to_bbox(roi)
        # Clamp to screen bounds
        left = max(0, bbox[0])
        top = max(0, bbox[1])
        right = min(bbox[2], self._screen_w)
        bottom = min(bbox[3], self._screen_h)
        monitor = {"left": left, "top": top, "width": right - left, "height": bottom - top}
        img = self._sct.grab(monitor)
        return np.array(img)

    def capture_bbox(self, bbox: Tuple[int, int, int, int]) -> np.ndarray:
        """Capture a bounding box directly.

        Args:
            bbox: (left, top, right, bottom) in screen coordinates.

        Returns:
            numpy array of shape (H, W, 4) in BGRA format.
        """
        if self._sct is None:
            raise RuntimeError("CaptureManager not initialized")
        left, top, right, bottom = bbox
        left = max(0, left)
        top = max(0, top)
        right = min(right, self._screen_w)
        bottom = min(bottom, self._screen_h)
        monitor = {
            "left": left, "top": top,
            "width": right - left, "height": bottom - top,
        }
        img = self._sct.grab(monitor)
        return np.array(img)

    def get_screen_for_roi_selection(self) -> np.ndarray:
        """Capture a full screenshot suitable for ROI selection in the GUI.

        Returns an RGB numpy array (for tkinter/PIL compatibility).
        """
        bgra = self.capture_full()
        # Convert BGRA to RGB
        rgb = bgra[..., [2, 1, 0]]
        return rgb
