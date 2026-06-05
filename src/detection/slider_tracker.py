"""Slider minigame tracker using BGR ColorMatch.

Detects the green bar (valid zone) and the player cursor (vertical line)
in the horizontal slider trough using BGR color range matching,
inspired by MaaNTE's FishGreenBar + FishCursor recognition.

The green bar:    BGR ~[78-86, 141-209, 170-241] — dark teal/green
The cursor:       BGR ~[24-30, 64-154, 253-255] — bright blue/purple indicator

Direction: press A when cursor is RIGHT of green bar center,
           press D when cursor is LEFT of green bar center.
           (offset = cursor_x - green_center_x)
"""
import numpy as np

from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


class SliderTracker:
    """Tracks the green bar and player cursor in the slider QTE minigame."""

    def __init__(self) -> None:
        self._config = ConfigManager()
        self._logger = LogManager().get_logger(__name__)

        # Green bar BGR range (from MaaNTE FishGreenBar)
        self._green_low = np.array(
            self._config.get("detection.slider_green_bgr_low", [78, 141, 170]),
            dtype=np.uint8,
        )
        self._green_high = np.array(
            self._config.get("detection.slider_green_bgr_high", [86, 209, 241]),
            dtype=np.uint8,
        )

        # Cursor BGR range (from MaaNTE FishCursor)
        self._cursor_low = np.array(
            self._config.get("detection.slider_cursor_bgr_low", [24, 64, 253]),
            dtype=np.uint8,
        )
        self._cursor_high = np.array(
            self._config.get("detection.slider_cursor_bgr_high", [30, 154, 255]),
            dtype=np.uint8,
        )

        # Dead zone (pixels) — when cursor is within this distance of green center, hold
        self._dead_zone = self._config.get("detection.slider_dead_zone", 15)

        # Completion params
        self._on_target_required = self._config.get("timing.slider_on_target_required", 1.5)
        self._detection_interval = self._config.get("timing.detection_interval", 0.05)
        self._required_ticks = int(self._on_target_required / self._detection_interval)

        # State
        self._on_target_ticks: int = 0
        self._green_x: float | None = None
        self._cursor_x: float | None = None
        self._offset: float | None = None
        self._is_complete: bool = False

    def reset(self) -> None:
        self._on_target_ticks = 0
        self._green_x = None
        self._cursor_x = None
        self._offset = None
        self._is_complete = False

    def tick(self, frame_bgra: np.ndarray) -> dict:
        """Process one frame of the slider area ROI.

        Returns:
            Dict with keys:
                direction:    "a" | "d" | "hold" | "none"
                green_x:      float or None
                cursor_x:     float or None
                offset:       float or None  (cursor_x - green_center_x)
                on_target_ratio: float
                is_complete:  bool
        """
        import cv2

        result = {
            "direction": "none",
            "green_x": None,
            "cursor_x": None,
            "offset": None,
            "on_target_ratio": 0.0,
            "is_complete": False,
        }

        if frame_bgra is None or frame_bgra.size == 0:
            return result

        bgr = cv2.cvtColor(frame_bgra, cv2.COLOR_BGRA2BGR)

        # --- Green bar detection ---
        green_mask = cv2.inRange(bgr, self._green_low, self._green_high)
        green_y, green_x = np.where(green_mask > 0)

        if len(green_x) >= 5:  # minimum pixels to consider valid
            self._green_x = float(np.mean(green_x))
        else:
            self._green_x = None

        # --- Cursor detection ---
        cursor_mask = cv2.inRange(bgr, self._cursor_low, self._cursor_high)
        cursor_y, cursor_x = np.where(cursor_mask > 0)

        if len(cursor_x) >= 3:
            self._cursor_x = float(np.mean(cursor_x))
        else:
            self._cursor_x = None

        # --- Direction decision ---
        # offset = cursor_x - green_center_x
        # positive offset = cursor is RIGHT of green -> press A (left)
        # negative offset = cursor is LEFT of green -> press D (right)
        if self._green_x is not None and self._cursor_x is not None:
            self._offset = self._cursor_x - self._green_x

            if abs(self._offset) <= self._dead_zone:
                result["direction"] = "hold"
                self._on_target_ticks += 1
            elif self._offset > 0:
                result["direction"] = "a"  # cursor to the right, press A to move left
                self._on_target_ticks = max(0, self._on_target_ticks - 1)
            else:
                result["direction"] = "d"  # cursor to the left, press D to move right
                self._on_target_ticks = max(0, self._on_target_ticks - 1)
        else:
            self._offset = None
            result["direction"] = "none"
            self._on_target_ticks = max(0, self._on_target_ticks - 1)

        # --- Completion ---
        if self._on_target_ticks >= self._required_ticks:
            self._is_complete = True

        result["green_x"] = self._green_x
        result["cursor_x"] = self._cursor_x
        result["offset"] = self._offset
        result["on_target_ratio"] = (
            min(1.0, self._on_target_ticks / self._required_ticks)
            if self._required_ticks > 0
            else 0.0
        )
        result["is_complete"] = self._is_complete

        return result

    # ---- Debug properties ----

    @property
    def green_x(self) -> float | None:
        return self._green_x

    @property
    def cursor_x(self) -> float | None:
        return self._cursor_x

    @property
    def offset(self) -> float | None:
        return self._offset

    @property
    def on_target_ticks(self) -> int:
        return self._on_target_ticks

    @property
    def required_ticks(self) -> int:
        return self._required_ticks

    @property
    def is_complete(self) -> bool:
        return self._is_complete
