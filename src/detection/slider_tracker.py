"""Slider minigame detector — MaaNTE auto_fish.py template matching port.

Primary method:
  - valid_region_left.png  → template match → green bar LEFT boundary x
  - valid_region_right.png → template match → green bar RIGHT boundary x
  - slider.png             → template match → cursor x
  - Green bar center = (left + right) / 2, with partial-visibility estimation
  - Cursor persistence: miss < 15 frames → reuse last position
  - EMA smoothing on green_x and cursor_x to reduce jitter
  - Subpixel refinement via 1D parabola fit on correlation surface

Fallback (when templates unavailable): HSV/BGR color matching.
"""
import os

import cv2
import numpy as np

from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


class SliderDetector:
    """Template-matching slider detector with smoothing (MaaNTE auto_fish.py method)."""

    MISS_LIMIT = 15            # frames before giving up on cursor
    GREEN_EMA_ALPHA = 0.4      # smoothing factor for green bar (slower)
    CURSOR_EMA_ALPHA = 0.5     # smoothing factor for cursor (more responsive)

    def __init__(self) -> None:
        self._config = ConfigManager()
        self._log = LogManager().get_logger(__name__)

        # Templates
        self._tpl_slider: np.ndarray | None = None
        self._tpl_left: np.ndarray | None = None
        self._tpl_right: np.ndarray | None = None
        self._has_tpl = False
        self._load_templates()

        # Detection state
        self._green_x: float | None = None
        self._green_left: float | None = None
        self._green_right: float | None = None
        self._cursor_x: float | None = None
        self._last_cursor_x: float | None = None
        self._cursor_miss: int = 0
        self._green_px: int = 0
        self._cursor_px: int = 0

        # EMA smoothing state
        self._green_x_smooth: float | None = None
        self._cursor_x_smooth: float | None = None

        # Partial-visibility tracking (MaaNTE auto_fish.py)
        self._last_bar_width: float = 100.0
        self._last_target: float = 0.0

    # ---- Template loading -------------------------------------------------

    def _load_templates(self) -> None:
        td = self._config.get("template.template_dir", "./config/templates")
        if not os.path.isabs(td):
            td = os.path.normpath(
                os.path.join(os.path.dirname(__file__), "..", "..", td)
            )

        def _load(name):
            path = os.path.join(td, name)
            if os.path.isfile(path):
                img = cv2.imread(path, cv2.IMREAD_COLOR)
                if img is not None and img.size > 0:
                    return img
            return None

        self._tpl_slider = _load("slider.png")
        self._tpl_left = _load("valid_region_left.png")
        self._tpl_right = _load("valid_region_right.png")

        self._has_tpl = all(
            t is not None for t in [self._tpl_slider, self._tpl_left, self._tpl_right]
        )
        if self._has_tpl:
            self._log.info(
                f"Templates loaded: slider={self._tpl_slider.shape[1]}x{self._tpl_slider.shape[0]}, "
                f"left={self._tpl_left.shape[1]}x{self._tpl_left.shape[0]}, "
                f"right={self._tpl_right.shape[1]}x{self._tpl_right.shape[0]}"
            )
        else:
            missing = []
            if self._tpl_slider is None: missing.append("slider.png")
            if self._tpl_left is None: missing.append("valid_region_left.png")
            if self._tpl_right is None: missing.append("valid_region_right.png")
            self._log.info(f"Templates missing: {missing} — using color fallback")

    @property
    def has_template(self) -> bool:
        return self._has_tpl

    # ---- Public API -------------------------------------------------------

    def reset(self) -> None:
        self._green_x = None
        self._green_left = None
        self._green_right = None
        self._cursor_x = None
        self._last_cursor_x = None
        self._cursor_miss = 0
        self._green_px = 0
        self._cursor_px = 0
        self._green_x_smooth = None
        self._cursor_x_smooth = None
        self._last_bar_width = 100.0
        self._last_target = 0.0

    def tick(self, frame_bgra: np.ndarray) -> dict:
        """Process one BGRA frame. Returns detection dict with smoothed positions."""
        result = {
            "green_x": None, "cursor_x": None, "offset": None,
            "green_px": 0, "cursor_px": 0,
            "has_green": False, "has_cursor": False,
        }
        if frame_bgra is None or frame_bgra.size == 0:
            return result

        bgr = cv2.cvtColor(frame_bgra, cv2.COLOR_BGRA2BGR)
        h, w = bgr.shape[:2]

        # Scale factor: actual width → 1280 baseline width (481)
        BASELINE_W = 481.0
        scale = BASELINE_W / w if w > 0 else 1.0

        if self._has_tpl and abs(scale - 1.0) > 0.02:
            baseline_h = int(h * scale)
            bgr_scaled = cv2.resize(bgr, (int(BASELINE_W), baseline_h))
            self._detect_templates(bgr_scaled, result)
            if result["green_x"] is not None:
                result["green_x"] /= scale
            if result["cursor_x"] is not None:
                result["cursor_x"] /= scale
        elif self._has_tpl:
            self._detect_templates(bgr, result)
        else:
            self._detect_color(bgr, result)

        # ---- EMA smoothing on raw positions ----
        self._apply_smoothing(result)

        # ---- Offset ----
        if result["green_x"] is not None and result["cursor_x"] is not None:
            result["offset"] = result["cursor_x"] - result["green_x"]

        return result

    def _apply_smoothing(self, result: dict) -> None:
        """Apply exponential moving average to reduce frame-to-frame jitter."""
        if result["has_green"] and result["green_x"] is not None:
            if self._green_x_smooth is None:
                self._green_x_smooth = result["green_x"]
            else:
                self._green_x_smooth = (
                    self.GREEN_EMA_ALPHA * result["green_x"]
                    + (1.0 - self.GREEN_EMA_ALPHA) * self._green_x_smooth
                )
            result["green_x"] = self._green_x_smooth
            self._green_x = self._green_x_smooth

        if result["has_cursor"] and result["cursor_x"] is not None:
            if self._cursor_x_smooth is None:
                self._cursor_x_smooth = result["cursor_x"]
            else:
                self._cursor_x_smooth = (
                    self.CURSOR_EMA_ALPHA * result["cursor_x"]
                    + (1.0 - self.CURSOR_EMA_ALPHA) * self._cursor_x_smooth
                )
            result["cursor_x"] = self._cursor_x_smooth
            self._cursor_x = self._cursor_x_smooth

    # ---- Template matching (MaaNTE auto_fish.py) --------------------------

    def _match(self, frame_bgr, template, threshold=0.55):
        """Match template within frame. Returns (found, x_center, confidence).

        Uses subpixel refinement: fits a 1D parabola to the 3 correlation
        values around the peak to get subpixel precision.
        """
        fh, fw = frame_bgr.shape[:2]
        th, tw = template.shape[:2]
        if fh < th or fw < tw:
            return (False, None, 0.0)

        res = cv2.matchTemplate(frame_bgr, template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)

        if max_val < threshold:
            return (False, None, max_val)

        # Subpixel refinement: 1D parabola fit in x-direction
        mx, my = max_loc
        sub_x = float(mx)
        if 1 <= mx < fw - tw - 1:
            left_val = res[my, mx - 1]
            center_val = res[my, mx]
            right_val = res[my, mx + 1]
            denominator = 2.0 * center_val - left_val - right_val
            if abs(denominator) > 1e-6:
                sub_x = float(mx) + (left_val - right_val) / (2.0 * denominator)

        return (True, sub_x + tw / 2.0, max_val)

    def _detect_templates(self, bgr, result) -> None:
        """MaaNTE auto_fish.py template matching for slider elements."""
        # Match slider cursor
        m_slider, x_slider, _ = self._match(bgr, self._tpl_slider, 0.50)

        if m_slider:
            self._cursor_x = x_slider
            self._last_cursor_x = x_slider
            self._cursor_miss = 0
            result["has_cursor"] = True
            result["cursor_x"] = x_slider
            result["cursor_px"] = 1
        else:
            self._cursor_miss += 1
            if self._cursor_miss < self.MISS_LIMIT and self._last_cursor_x is not None:
                self._cursor_x = self._last_cursor_x
                result["has_cursor"] = True
                result["cursor_x"] = self._cursor_x
            else:
                self._cursor_x = None

        # Match green bar left / right boundaries
        m_left, x_left, _ = self._match(bgr, self._tpl_left)
        m_right, x_right, _ = self._match(bgr, self._tpl_right)

        if m_left and m_right:
            bar_left = min(x_left, x_right)
            bar_right = max(x_left, x_right)
            self._last_bar_width = bar_right - bar_left
            self._green_x = (bar_left + bar_right) / 2.0
            self._last_target = self._green_x
            result["has_green"] = True
            result["green_x"] = self._green_x
            result["green_px"] = 1
        elif m_left and not m_right:
            self._green_x = x_left + self._last_bar_width / 2.0
            self._last_target = self._green_x
            result["has_green"] = True
            result["green_x"] = self._green_x
            result["green_px"] = 1
        elif not m_left and m_right:
            self._green_x = x_right - self._last_bar_width / 2.0
            self._last_target = self._green_x
            result["has_green"] = True
            result["green_x"] = self._green_x
            result["green_px"] = 1
        elif self._last_target > 0:
            self._green_x = self._last_target
            result["has_green"] = True
            result["green_x"] = self._green_x
        else:
            self._green_x = None

    # ---- Color fallback (when templates unavailable) ----------------------

    def _detect_color(self, bgr, result) -> None:
        """HSV/BGR color detection fallback."""
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        h, w = bgr.shape[:2]

        # Green bar: wide HSV range
        gmask = cv2.inRange(
            hsv,
            np.array([30, 30, 40], dtype=np.uint8),
            np.array([110, 255, 255], dtype=np.uint8),
        )
        self._green_px = int(cv2.countNonZero(gmask))
        if self._green_px >= 5:
            kernel = cv2.getStructuringElement(
                cv2.MORPH_RECT, (max(2, int(w * 0.015)), max(2, int(h * 0.6)))
            )
            closed = cv2.morphologyEx(gmask, cv2.MORPH_CLOSE, kernel)
            contours, _ = cv2.findContours(
                closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            if contours:
                largest = max(contours, key=cv2.contourArea)
                if cv2.contourArea(largest) >= 3:
                    rx, ry, rw, rh = cv2.boundingRect(largest)
                    self._green_x = float(rx + rw / 2.0)
                    result["has_green"] = True
                    result["green_x"] = self._green_x
                    result["green_px"] = self._green_px
        else:
            self._green_x = None

        # Cursor: template first, then HSV blue, then white
        found = False
        if self._tpl_slider is not None:
            m, cx, _ = self._match(bgr, self._tpl_slider)
            if m:
                self._cursor_x = cx
                self._last_cursor_x = cx
                self._cursor_miss = 0
                found = True

        if not found:
            cm = cv2.inRange(
                hsv,
                np.array([90, 30, 80], dtype=np.uint8),
                np.array([135, 255, 255], dtype=np.uint8),
            )
            self._cursor_px = int(cv2.countNonZero(cm))
            if self._cursor_px >= 5:
                cy, cx = np.where(cm > 0)
                self._cursor_x = float(np.mean(cx))
                self._last_cursor_x = self._cursor_x
                self._cursor_miss = 0
                found = True

        if not found:
            cm = cv2.inRange(
                hsv,
                np.array([0, 0, 160], dtype=np.uint8),
                np.array([180, 40, 255], dtype=np.uint8),
            )
            wp = int(cv2.countNonZero(cm))
            if wp >= 5:
                wy, wx = np.where(cm > 0)
                self._cursor_x = float(np.mean(wx))
                self._last_cursor_x = self._cursor_x
                self._cursor_miss = 0
                self._cursor_px = wp
                found = True

        if not found:
            self._cursor_miss += 1
            if self._cursor_miss < self.MISS_LIMIT and self._last_cursor_x is not None:
                self._cursor_x = self._last_cursor_x
                found = True
            else:
                self._cursor_x = None

        result["has_cursor"] = found
        if self._cursor_x is not None:
            result["cursor_x"] = self._cursor_x
            result["cursor_px"] = max(result.get("cursor_px", 0), self._cursor_px)

    # ---- Properties -------------------------------------------------------

    @property
    def green_x(self) -> float | None:
        return self._green_x

    @property
    def cursor_x(self) -> float | None:
        return self._cursor_x

    @property
    def green_px(self) -> int:
        return self._green_px

    @property
    def cursor_px(self) -> int:
        return self._cursor_px

    @property
    def cursor_miss(self) -> int:
        return self._cursor_miss

    @property
    def game_active(self) -> bool:
        return self._green_x is not None or self._cursor_x is not None
