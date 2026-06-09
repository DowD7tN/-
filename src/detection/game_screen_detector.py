"""Shared game-screen detector using NTEFishingTool templates.

Detects settlement (fish caught) via FishWeightGram template matching
on full game screen, exactly like NTEFishingTool auto_fish.py does.
"""
import os
from typing import Optional, Tuple

import cv2
import numpy as np

from src.detection.screen_capture import CaptureManager
from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


class GameScreenDetector:
    """Detect settlement (fish caught) screen — NTEFishingTool pattern."""

    # Search area: bottom-center of screen for fish weight display
    # Proportion of screen height where the weight appears
    SEARCH_Y_RATIO = 0.55   # search from 55% down
    THRESHOLD = 0.6          # lowered for partial match

    def __init__(self, capture: CaptureManager) -> None:
        self._capture = capture
        self._config = ConfigManager()
        self._log = LogManager().get_logger(__name__)

        self._weight_tpl: Optional[np.ndarray] = None
        self._load_templates()

    def _load_templates(self) -> None:
        td = self._config.get("template.template_dir", "./config/templates")
        if not os.path.isabs(td):
            from src.utils.paths import get_project_root
            td = os.path.normpath(os.path.join(get_project_root(), td))
        # NTEFishingTool FishWeightGram template (1440p native)
        path = os.path.join(td, "fish_weight.png")
        if os.path.isfile(path):
            tpl = cv2.imread(path, cv2.IMREAD_COLOR)
            if tpl is not None and tpl.size > 0:
                self._weight_tpl = tpl
                self._log.info(
                    f"FishWeightGram template: {tpl.shape[1]}x{tpl.shape[0]}"
                )

    @property
    def has_settlement_template(self) -> bool:
        return self._weight_tpl is not None

    @property
    def has_escape_template(self) -> bool:
        return False  # not needed for NTEFishingTool pattern

    # ---- Public API -------------------------------------------------------

    def check_result(self) -> Optional[str]:
        """Full screen check for fish caught (NTEFishingTool pattern).

        Captures full game window, searches for FishWeightGram template
        in the lower portion of the screen. Returns 'caught' or None.
        """
        if self._weight_tpl is None:
            return None

        try:
            # Capture game window (not full screen)
            from src.utils.window_focus import get_game_window_rect
            rect = get_game_window_rect()
            if rect is None:
                frame = self._capture.capture_full()
            else:
                left, top, right, bottom = rect
                roi = {"x": left, "y": top, "width": right - left, "height": bottom - top}
                frame = self._capture.capture_roi(roi)

            if frame is None or frame.size == 0:
                return None

            bgr = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
            fh, fw = bgr.shape[:2]
            th, tw = self._weight_tpl.shape[:2]

            # Search only lower portion of screen (where weight display appears)
            y_start = int(fh * self.SEARCH_Y_RATIO)
            if y_start >= fh - th:
                y_start = max(0, fh - th - 10)
            search_region = bgr[y_start:, :]

            if search_region.shape[0] < th or search_region.shape[1] < tw:
                return None

            res = cv2.matchTemplate(
                search_region, self._weight_tpl, cv2.TM_CCOEFF_NORMED
            )
            _, max_val, _, max_loc = cv2.minMaxLoc(res)

            if max_val >= self.THRESHOLD:
                self._log.info(
                    f"FishWeightGram found! conf={max_val:.3f} "
                    f"at y={y_start + max_loc[1]}"
                )
                return "caught"

        except Exception as e:
            self._log.debug(f"check_result error: {e}")

        return None

    def check_settlement(self) -> Tuple[bool, float]:
        """Legacy interface — delegates to check_result."""
        result = self.check_result()
        if result == "caught":
            return (True, 1.0)
        return (False, 0.0)

    def check_escape(self) -> Tuple[bool, float]:
        """Not implemented — NTEFishingTool doesn't template-match escape."""
        return (False, 0.0)
