"""Shared game-screen template detector.

Provides settlement/escape screen detection via template matching,
used by CastRodState, SliderGameState, and DismissResultState.

Templates are at 1280x720 baseline; ROIs are auto-scaled via
offset_roi_to_window() to the actual game window size.
"""
import os
from typing import Any, Optional, Tuple

import cv2
import numpy as np

from src.detection.screen_capture import CaptureManager
from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager
from src.utils.window_focus import offset_roi_to_window


class GameScreenDetector:
    """Detect settlement (fish caught) and escape (fish escaped) screens."""

    # 1280x720 baseline ROIs (MaaNTE auto_fish.py)
    SETTLE_ROI = {"x": 566, "y": 642, "width": 150, "height": 23}
    ESCAPE_ROI = {"x": 590, "y": 349, "width": 99, "height": 22}
    THRESHOLD = 0.8

    def __init__(self, capture: CaptureManager) -> None:
        self._capture = capture
        self._config = ConfigManager()
        self._log = LogManager().get_logger(__name__)

        self._settle_tpl: Optional[np.ndarray] = None
        self._escape_tpl: Optional[np.ndarray] = None
        self._load_templates()

    # ---- Template loading ---------------------------------------------------

    def _load_templates(self) -> None:
        td = self._config.get("template.template_dir", "./config/templates")
        if not os.path.isabs(td):
            td = os.path.normpath(
                os.path.join(os.path.dirname(__file__), "..", "..", td)
            )
        for name, attr in [("settlement_blank.png", "_settle_tpl"),
                           ("escape.png", "_escape_tpl")]:
            path = os.path.join(td, name)
            if os.path.isfile(path):
                tpl = cv2.imread(path, cv2.IMREAD_COLOR)
                if tpl is not None and tpl.size > 0:
                    setattr(self, attr, tpl)
        if self._settle_tpl is not None:
            self._log.info(
                f"Templates: settle={self._settle_tpl.shape[1]}x{self._settle_tpl.shape[0]}"
            )
        if self._escape_tpl is not None:
            self._log.info(
                f"Templates: escape={self._escape_tpl.shape[1]}x{self._escape_tpl.shape[0]}"
            )

    # ---- Properties ---------------------------------------------------------

    @property
    def has_settlement_template(self) -> bool:
        return self._settle_tpl is not None

    @property
    def has_escape_template(self) -> bool:
        return self._escape_tpl is not None

    # ---- Detection ----------------------------------------------------------

    def check_settlement(self) -> Tuple[bool, float]:
        """Check if settlement (fish caught) screen is visible.

        Returns (found, confidence).
        """
        return self._match_template(self._settle_tpl, self.SETTLE_ROI)

    def check_escape(self) -> Tuple[bool, float]:
        """Check if escape (fish escaped) screen is visible.

        Returns (found, confidence).
        """
        return self._match_template(self._escape_tpl, self.ESCAPE_ROI)

    def _match_template(self, template: Optional[np.ndarray],
                        baseline_roi: dict) -> Tuple[bool, float]:
        """Capture scaled ROI and match template. Returns (found, confidence)."""
        if template is None:
            return (False, 0.0)
        try:
            scaled_roi = offset_roi_to_window(baseline_roi)
            frame = self._capture.capture_roi(scaled_roi)
            if frame is None or frame.size == 0:
                return (False, 0.0)
            bgr = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
            th, tw = template.shape[:2]
            if bgr.shape[0] < th or bgr.shape[1] < tw:
                return (False, 0.0)
            res = cv2.matchTemplate(bgr, template, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, _ = cv2.minMaxLoc(res)
            return (max_val >= self.THRESHOLD, max_val)
        except Exception:
            return (False, 0.0)
