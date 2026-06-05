"""Fishing button "hooked" detector using BGR ColorMatch.

Detects when the fishing button turns bright blue (fish hooked)
by counting pixels matching a specific BGR color in the button ROI.
Inspired by MaaNTE's FishHooked ColorMatch recognition.

The hooked indicator color is approximately BGR [108, 223, 254]
(a vivid cyan-blue used by the game's UI).
"""
import numpy as np

from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


class ButtonDetector:
    """Detects when the fishing button turns blue (fish hooked)."""

    def __init__(self) -> None:
        self._config = ConfigManager()
        self._logger = LogManager().get_logger(__name__)

        # BGR color range for the "hooked" blue (from MaaNTE FishHooked)
        self._blue_bgr_low = np.array(
            self._config.get("detection.button_blue_bgr_low", [100, 215, 250]),
            dtype=np.uint8,
        )
        self._blue_bgr_high = np.array(
            self._config.get("detection.button_blue_bgr_high", [115, 230, 255]),
            dtype=np.uint8,
        )

        # Minimum connected pixels to confirm hooked
        self._min_pixels = self._config.get("detection.button_blue_min_pixels", 40)
        self._confirm_frames = self._config.get("detection.button_blue_confirm_frames", 3)

        # State
        self._confirm_count: int = 0
        self._last_is_blue: bool = False
        self._blue_pixels: int = 0

    def reset(self) -> None:
        self._confirm_count = 0
        self._last_is_blue = False
        self._blue_pixels = 0

    def tick(self, frame_bgra: np.ndarray):
        """Process one frame of the fishing button ROI.

        Args:
            frame_bgra: BGRA numpy array (H, W, 4).

        Returns:
            Tuple of (is_blue: bool, match_ratio: float).
        """
        import cv2

        if frame_bgra is None or frame_bgra.size == 0:
            return (False, 0.0)

        # BGRA -> BGR
        bgr = cv2.cvtColor(frame_bgra, cv2.COLOR_BGRA2BGR)
        total_pixels = bgr.shape[0] * bgr.shape[1]

        # Color match: count pixels within BGR range
        mask = cv2.inRange(bgr, self._blue_bgr_low, self._blue_bgr_high)
        self._blue_pixels = int(cv2.countNonZero(mask))
        ratio = self._blue_pixels / total_pixels if total_pixels > 0 else 0.0

        # Confirmation: require consecutive frames with enough matching pixels
        if self._blue_pixels >= self._min_pixels:
            self._confirm_count += 1
        else:
            self._confirm_count = max(0, self._confirm_count - 1)

        self._last_is_blue = self._confirm_count >= self._confirm_frames

        if self._last_is_blue and self._confirm_count == self._confirm_frames:
            self._logger.debug(
                f"Hooked! blue_pixels={self._blue_pixels}, "
                f"ratio={ratio:.3f}, confirm={self._confirm_count}/{self._confirm_frames}"
            )

        return (self._last_is_blue, ratio)

    @property
    def blue_pixels(self) -> int:
        return self._blue_pixels

    @property
    def confirm_count(self) -> int:
        return self._confirm_count
