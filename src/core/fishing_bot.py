"""Main fishing bot orchestrator.

Fishing flow (V7 - MaaNTE auto_fish.py port):
    Press F to cast -> Wait for fish to bite (timer/visual)
    -> Press F to hook -> Play slider QTE minigame (A/D keys via PostMessage)
    -> Dismiss result (Esc) -> Cooldown -> Loop

Slider tracking follows MaaNTE auto_fish.py template-matching pattern:
  - Green bar: template match valid_region_left.png / valid_region_right.png
  - Cursor: template match slider.png + HSV/BGR fallback + 15-frame persistence
  - Key control: PostMessage WM_KEYDOWN/UP directly to UnrealWindow HWND.
    Same approach as MaaNTE's controller.post_key_down/up.
    Continuous hold via set_ad_key() pattern — only change when direction differs.
    Every 10 frames: release A/D → tap F → resume A/D (MaaNTE pattern).
"""
import time
from typing import Optional

from src.core.state_machine import Event, FishingState, StateMachine
from src.detection.button_detector import ButtonDetector
from src.detection.game_screen_detector import GameScreenDetector
from src.detection.screen_capture import CaptureManager
from src.detection.slider_tracker import SliderDetector
from src.input.input_provider import InputProvider
from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager
from src.utils.window_focus import focus_game_window, offset_roi_to_window


logger = LogManager().get_logger(__name__)
config = ConfigManager()


# ---- Concrete States ------------------------------------------------------

class IdleState(FishingState):
    """Bot is not running; waiting for user to press Start."""

    def __init__(self, machine: StateMachine) -> None:
        super().__init__(machine, "IDLE")

    def tick(self) -> Optional[Event]:
        return None


class PausedState(FishingState):
    """Bot paused by user."""

    def __init__(self, machine: StateMachine) -> None:
        super().__init__(machine, "PAUSED")

    def tick(self) -> Optional[Event]:
        return None


class CastRodState(FishingState):
    """Pre-cast scene check + F×5 cast (MaaNTE ensure_fish_game pattern)."""

    def __init__(self, machine: StateMachine, input_provider: InputProvider,
                 screen: GameScreenDetector) -> None:
        super().__init__(machine, "CAST_ROD")
        self._input = input_provider
        self._screen = screen

    def _dismiss_click(self) -> None:
        """Click center of game window (same PostMessage method as F key)."""
        from src.utils.window_focus import get_game_window_rect
        rect = get_game_window_rect()
        if rect is not None:
            left, top, right, bottom = rect
            cx, cy = (left + right) // 2, (top + bottom) // 2
        else:
            cx, cy = 960, 540
        # Use same PostMessage pattern that works for F key
        self._input.click(cx, cy)
        time.sleep(0.1)

    def _ensure_fish_game(self) -> None:
        """Clear stuck settlement before casting (click only — Esc exits fishing UI)."""
        max_retries = config.get("timing.ensure_fish_game_retries", 10)
        for attempt in range(max_retries):
            found, conf = self._screen.check_settlement()
            if found:
                logger.info(
                    f"ensure_fish_game: settlement found (attempt {attempt + 1}), "
                    f"conf={conf:.2f}, dismissing via click"
                )
                self._dismiss_click()
                time.sleep(0.5)
                continue
            return
        logger.warning("ensure_fish_game: max retries, casting anyway")

    def on_enter(self) -> None:
        super().on_enter()
        focus_game_window()
        time.sleep(0.15)

        # Scene self-check before casting (MaaNTE ensure_fish_game)
        self._ensure_fish_game()

        logger.info("Casting (F ×5)...")
        for _ in range(5):
            self._input.key_down("f")
            time.sleep(0.08)
            self._input.key_up("f")
            time.sleep(0.05)
        logger.info("Cast complete")

    def tick(self) -> Optional[Event]:
        return Event.CAST_DONE


class WaitBiteState(FishingState):
    """Wait for fish to bite (button turns blue).

    Two detection modes (config: bot.bite_detect_mode):
      "timer" — wait fixed seconds then auto-hook (simple, reliable)
      "visual" — BGR color match on button area
    """

    def __init__(self, machine: StateMachine, capture: CaptureManager,
                 button_detector: ButtonDetector) -> None:
        super().__init__(machine, "WAIT_BITE")
        self._capture = capture
        self._detector = button_detector
        self._mode: str = config.get("bot.bite_detect_mode", "timer")
        self._timer_wait: float = config.get("bot.bite_timer_seconds", 10.0)
        self._timeout: float = config.get("timing.blue_wait_timeout", 30.0)
        self._last_log: float = 0.0

    def on_enter(self) -> None:
        super().on_enter()
        self._detector.reset()
        self._last_log = 0.0
        if self._mode == "timer":
            logger.info(f"Timer mode: waiting {self._timer_wait}s...")
        else:
            logger.info(f"Visual mode: monitoring button (timeout {self._timeout}s)")

    def tick(self) -> Optional[Event]:
        if self._mode == "timer":
            return self._tick_timer()
        return self._tick_visual()

    def _tick_timer(self) -> Optional[Event]:
        if self.elapsed - self._last_log >= 2.0:
            self._last_log = self.elapsed
            remaining = max(0, self._timer_wait - self.elapsed)
            logger.info(f"Waiting for bite... {remaining:.0f}s")
        if self.elapsed >= self._timer_wait:
            logger.info(f"Timer elapsed ({self._timer_wait}s), hooking")
            return Event.BITE_DETECTED
        return None

    def _tick_visual(self) -> Optional[Event]:
        roi = offset_roi_to_window(config.get_roi("fishing_button_area"))
        frame = self._capture.capture_roi(roi)
        is_blue, _ = self._detector.tick(frame)
        if is_blue:
            logger.info(f"Fish hooked! (blue_px={self._detector.blue_pixels})")
            return Event.BITE_DETECTED
        # Fallback: if the bite is never visually confirmed, hook anyway once
        # the timeout elapses (don't abandon the cast).
        if self.elapsed > self._timeout:
            logger.info(
                f"Bite not seen in {self._timeout:.0f}s — hooking as fallback "
                f"(last blue_px={self._detector.blue_pixels})"
            )
            return Event.BITE_DETECTED
        if self.elapsed - self._last_log >= 2.0:
            self._last_log = self.elapsed
            remaining = max(0, self._timeout - self.elapsed)
            logger.info(f"Watching for bite... {remaining:.0f}s")
        return None


class HookState(FishingState):
    """Press F to set the hook (MaaNTE pattern: F×3)."""

    def __init__(self, machine: StateMachine, input_provider: InputProvider) -> None:
        super().__init__(machine, "HOOK")
        self._input = input_provider

    def on_enter(self) -> None:
        super().on_enter()
        focus_game_window()
        logger.info("Hooking (F ×3)...")
        for _ in range(3):
            self._input.key_down("f")
            time.sleep(0.06)
            self._input.key_up("f")
            time.sleep(0.04)
        time.sleep(0.3)
        logger.info("Hook complete")

    def tick(self) -> Optional[Event]:
        return Event.HOOK_DONE


class SliderGameState(FishingState):
    """Slider QTE minigame — MaaNTE auto_fish.py pattern.

    Detection:
      - Green bar: template match valid_region_left/right.png
      - Cursor: template match slider.png + 15-frame persistence
      - HSV/BGR color fallback when templates unavailable

    Control (MaaNTE set_ad_key pattern via PostMessage):
      - key_down when direction changes, key_up on release
      - Every 10 frames: release A/D → tap F → resume A/D
      - All keys via PostMessage (same as MaaNTE controller.post_key_down/up)
    """

    def __init__(self, machine: StateMachine, capture: CaptureManager,
                 input_provider: InputProvider, slider_detector: SliderDetector,
                 screen: GameScreenDetector, stats: dict) -> None:
        super().__init__(machine, "SLIDER_GAME")
        self._capture = capture
        self._input = input_provider
        self._detector = slider_detector
        self._screen = screen
        self._stats = stats

        self._timeout: float = config.get("timing.slider_timeout", 30.0)
        self._dead_zone: int = config.get("detection.slider_dead_zone", 20)
        self._enter_zone: int = self._dead_zone
        self._exit_zone: int = self._dead_zone // 2
        self._grace_period: float = config.get("timing.slider_start_grace_period", 5.0)
        self._hook_retry_interval: float = 2.0
        self._game_end_frames: int = config.get("timing.slider_game_end_confirm_frames", 5)
        self._frame: int = 0
        self._roi: dict = {}
        self._slider_appeared: bool = False
        self._confirm_frames: int = 0
        self._game_end_ticks: int = 0
        self._last_retry: float = -999.0
        self._current_ad_key: Optional[str] = None

        # Velocity prediction for control
        self._last_cursor_x: Optional[float] = None
        self._last_green_x: Optional[float] = None
        self._cursor_v: float = 0.0
        self._green_v: float = 0.0

        # Minimum key hold time (anti-chatter)
        self._last_key_change_time: float = 0.0

        # CSV debug logging
        self._csv_file: object = None
        self._csv_path: str = ""

    # Class constant: minimum hold time before allowing direction change
    MIN_KEY_HOLD_S = 0.08      # 80ms — emergency override still allowed

    # Consecutive invalid detection frames before releasing A/D key
    CONTROL_INVALID_RELEASE_FRAMES = 8

    # Cursor confidence threshold for valid control (lowered from 0.65
    # because template=3x12 is too small — single-frame drops are common)
    CONTROL_CURSOR_CONF_MIN = 0.60

    def on_enter(self) -> None:
        super().on_enter()
        focus_game_window()
        self._detector.reset()
        self._frame = 0
        self._slider_appeared = False
        self._confirm_frames = 0
        self._midgame_saves = 0
        self._game_end_ticks = 0
        self._last_retry = -999.0
        self._current_ad_key = None
        self._last_cursor_x = None
        self._last_green_x = None
        self._cursor_v = 0.0
        self._green_v = 0.0
        self._last_key_change_time = 0.0
        self._control_invalid_frames = 0

        # Mid-game frame capture (for offline tuning of green/forest scenes).
        # Gated by debug.save_slider_frames; throttled + capped per game.
        self._midgame_saves = 0

        # Init CSV debug log if enabled
        self._init_csv()

        base_roi = config.get_roi("slider_area")
        self._roi = offset_roi_to_window(base_roi)
        base_dz = config.get("detection.slider_dead_zone", 20)
        self._dead_zone = max(1, int(base_dz * self._roi["width"] / 481.0))
        # Hysteresis: enter zone (start pressing) vs exit zone (stop pressing)
        self._enter_zone = self._dead_zone
        self._exit_zone = max(1, self._dead_zone // 2)

        logger.info(
            f"Slider: ROI=({self._roi['x']},{self._roi['y']}) "
            f"{self._roi['width']}x{self._roi['height']} "
            f"enter={self._enter_zone}px exit={self._exit_zone}px"
        )

    # ---- set_ad_key (MaaNTE auto_fish.py pattern) -------------------------

    def _set_ad_key(self, key: Optional[str], force: bool = False,
                     reason: str = "control") -> None:
        """MaaNTE set_ad_key: hold key_down until direction changes.

        Minimum hold time enforced HERE (centralized) unless force=True.
        All call sites are protected — even early exits for low confidence.

        Args:
            key: "a", "d", or None (release)
            force: bypass minimum hold time
            reason: why this key change is happening (for debugging)
        """
        if self._current_ad_key == key:
            return

        # Centralized minimum hold time (blocks all key changes, incl. release)
        if not force:
            elapsed = time.monotonic() - self._last_key_change_time
            if elapsed < self.MIN_KEY_HOLD_S:
                return  # too soon, block this change

        old = self._current_ad_key
        if old is not None:
            self._input.key_up(old)
        if key is not None:
            self._input.key_down(key)
        self._current_ad_key = key
        self._last_key_change_time = time.monotonic()

        logger.info(
            "Slider key: %s → %s reason=%s",
            old or "none",
            key or "RELEASE",
            reason,
        )

    def _release_all(self) -> None:
        """Release held A/D key (safe to call even if nothing held)."""
        if self._current_ad_key is not None:
            try:
                self._input.key_up(self._current_ad_key)
            except Exception:
                pass
            self._current_ad_key = None

    # ---- Main tick --------------------------------------------------------

    def tick(self) -> Optional[Event]:
        self._frame += 1

        # Timeout
        if self.elapsed > self._timeout:
            logger.warning(f"Slider timeout ({self._timeout}s)")
            self._release_all()
            self._stats["escaped"] = self._stats.get("escaped", 0) + 1
            self._stats["casts"] = self._stats.get("casts", 0) + 1
            return Event.QTE_TIMEOUT

        # Capture & detect
        frame = self._capture.capture_roi(self._roi)
        det = self._detector.tick(frame)

        # ---- Periodic result screen check (NTEFishingTool pattern) ----
        # Every 10 frames, scan full screen for caught/escaped indicators.
        # Runs regardless of slider detection state — catches result even
        # if template matching gives false positives on the slider ROI.
        if self._frame % 10 == 0 and self._slider_appeared:
            end_event = self._check_game_end()
            if end_event is not None:
                self._release_all()
                return end_event

        # ---- Wait for slider UI ----
        if not self._slider_appeared:
            # Periodic wait-phase diagnostic log (every 5 frames)
            if self._frame % 5 == 0:
                tpl_w = self._detector._tpl_slider.shape[1] if self._detector._tpl_slider is not None else 0
                tpl_h = self._detector._tpl_slider.shape[0] if self._detector._tpl_slider is not None else 0
                logger.info(
                    "wait slider frame=%d roi=%dx%d tpl=%dx%d "
                    "has_g=%s gx=%s gw=%s g_src=%s g_px=%s "
                    "has_c=%s cx=%s c_conf=%.2f c_px=%s",
                    self._frame,
                    self._roi.get("width", 0), self._roi.get("height", 0),
                    tpl_w, tpl_h,
                    det.get("has_green"),
                    f"{det.get('green_x', 0):.0f}" if det.get("green_x") else "None",
                    det.get("green_w", 0),
                    det.get("green_source", "?"),
                    det.get("green_px", 0),
                    det.get("has_cursor"),
                    f"{det.get('cursor_x', 0):.0f}" if det.get("cursor_x") else "None",
                    det.get("cursor_conf", -1),
                    det.get("cursor_px", 0),
                )

            # Validate detection before counting as "slider appeared"
            green_valid = det["has_green"] and det["green_x"] is not None
            cursor_valid = det["has_cursor"] and det["cursor_x"] is not None
            cursor_conf = det.get("cursor_conf", 1.0)
            green_w = det.get("green_w", 0)
            roi_w = self._roi.get("width", 481)

            # Green bar width sanity check: must be in [20*scale, 180*scale]
            # and must not exceed half the ROI width
            scale = roi_w / 481.0
            min_w = max(3, int(20 * scale))
            max_w = int(180 * scale)
            green_w_ok = min_w <= green_w <= max_w and green_w < roi_w * 0.5

            # Cursor confidence check — aligned with control-layer threshold
            # (CONTROL_CURSOR_CONF_MIN) so cold-start isn't stricter than control.
            cursor_conf_ok = (
                cursor_conf >= self.CONTROL_CURSOR_CONF_MIN
                or cursor_conf == 0.0  # 0.0 = reused
            )

            if green_valid and cursor_valid and green_w_ok and cursor_conf_ok:
                self._confirm_frames += 1
                if self._confirm_frames >= 2:
                    self._slider_appeared = True
                    logger.info(
                        f"Slider UI detected: green_x={det['green_x']:.0f} "
                        f"cursor_x={det['cursor_x']:.0f} "
                        f"green_w={green_w}px cursor_conf={cursor_conf:.2f} "
                        f"(raw: green_px={det['green_px']} cursor_px={det['cursor_px']})"
                    )
                    self._save_diag(frame, self._roi, "start")
            else:
                self._confirm_frames = 0
                if det["has_green"] and not green_w_ok:
                    logger.debug(
                        f"Slider UI wait: green rejected — green_w={green_w} "
                        f"(valid range [{min_w}, {max_w}], roi_w={roi_w})"
                    )

            if not self._slider_appeared:
                # Periodic F key + game-end check during wait
                if self.elapsed - self._last_retry >= self._hook_retry_interval:
                    self._last_retry = self.elapsed
                    logger.info("Waiting for slider, pressing F...")
                    self._input.press_key("f")
                    end_event = self._check_game_end()
                    if end_event is not None:
                        return end_event
                if self.elapsed > self._grace_period:
                    self._save_diag(frame, self._roi, "timeout")
                    logger.warning(
                        f"Slider never appeared ({self._grace_period}s). "
                        f"green_px={det['green_px']} cursor_px={det['cursor_px']}"
                    )
                    self._stats["escaped"] = self._stats.get("escaped", 0) + 1
                    self._stats["casts"] = self._stats.get("casts", 0) + 1
                    return Event.HOOK_MISSED
                return None

        # ---- Game end: cursor + green bar gone → check settlement ----
        if not det["has_cursor"] and not det["has_green"]:
            self._game_end_ticks += 1
            # Check settlement/escape every frame during potential game end
            end_event = self._check_game_end()
            if end_event is not None:
                self._release_all()
                return end_event
            if self._game_end_ticks >= self._game_end_frames:
                logger.info(f"Slider ended (UI gone {self._game_end_ticks}frames)")
                self._release_all()
                self._stats["caught"] = self._stats.get("caught", 0) + 1
                self._stats["casts"] = self._stats.get("casts", 0) + 1
                return Event.QTE_COMPLETE
        else:
            self._game_end_ticks = max(0, self._game_end_ticks - 1)

        # ---- Periodic: F key + game-end check every 20 frames ----
        # MaaNTE auto_fish.py pattern: release A/D → tap F → resume A/D
        # Tuned from 10 to 20 frames — balance between UI polling and control stability.
        if self._frame % 20 == 0:
            held = self._current_ad_key
            if held is not None:
                self._input.key_up(held)
            self._input.key_down("f")
            time.sleep(0.05)
            self._input.key_up("f")
            if held is not None:
                self._input.key_down(held)
            # Also check for settlement/escape
            end_event = self._check_game_end()
            if end_event is not None:
                self._release_all()
                return end_event

        # ---- Direction control with invalid-frame tolerance ----
        # Transient detection drops are normal (template is only 3x12 px).
        # Single-frame failures should NOT release the key — only release
        # after CONTROL_INVALID_RELEASE_FRAMES consecutive invalid frames.
        green_x = det.get("green_x")
        cursor_x = det.get("cursor_x")
        cursor_conf = det.get("cursor_conf", 1.0)
        green_source = det.get("green_source", "")

        # Mid-game capture: save raw ROI + overlay every 10th active frame
        # (capped) so green/forest failures can be analysed offline.
        if (config.get("debug.save_slider_frames", False)
                and self._frame % 10 == 0 and self._midgame_saves < 30):
            self._midgame_saves += 1
            self._save_diag(frame, self._roi, f"mid{self._frame:04d}")
            self.save_slider_debug(frame, det, tag=f"mid{self._frame:04d}")

        # cursor_conf == 0.0 means "reused" (template miss but within
        # CURSOR_MISS_LIMIT) — position is still valid, allow it.
        cursor_conf_ok = (
            cursor_conf >= self.CONTROL_CURSOR_CONF_MIN
            or cursor_conf == 0.0
        )

        valid_control = (
            self._slider_appeared
            and green_x is not None
            and cursor_x is not None
            and cursor_conf_ok
            and bool(green_source)
        )

        if not valid_control:
            self._control_invalid_frames += 1

            logger.info(
                "slider frame=%d valid=False invalid=%d gx=%s cx=%s c_conf=%.2f "
                "g_src=%s key=%s",
                self._frame,
                self._control_invalid_frames,
                f"{green_x:.1f}" if green_x is not None else "None",
                f"{cursor_x:.1f}" if cursor_x is not None else "None",
                cursor_conf,
                green_source or "?",
                self._current_ad_key or "none",
            )

            if self._control_invalid_frames >= self.CONTROL_INVALID_RELEASE_FRAMES:
                self._set_ad_key(None, reason="invalid_control_5frames")

            # Still log CSV for invalid frames (offset=None)
            self._log_csv(det, green_x, cursor_x, None, None)
            return None

        self._control_invalid_frames = 0

        # Simple offset
        offset = cursor_x - green_x

        # ---- Hysteresis control ----
        new_key: Optional[str] = None

        if self._current_ad_key is None:
            if offset > self._enter_zone:
                new_key = "a"
            elif offset < -self._enter_zone:
                new_key = "d"
        else:
            if abs(offset) <= self._exit_zone:
                new_key = None  # release
            elif offset > self._enter_zone:
                new_key = "a"
            elif offset < -self._enter_zone:
                new_key = "d"
            else:
                new_key = self._current_ad_key  # keep in hysteresis band

        self._set_ad_key(new_key, reason="normal_control")

        # ---- Detailed per-frame control log (INFO level, every frame) ----
        logger.info(
            "slider control frame=%d appeared=%s gx=%.1f cx=%.1f offset=%+.1f "
            "g_w=%s g_src=%s c_conf=%.2f key=%s->%s enter=%d exit=%d",
            self._frame,
            self._slider_appeared,
            green_x if green_x else -1,
            cursor_x if cursor_x else -1,
            offset,
            det.get("green_w", "?"),
            green_source or "?",
            cursor_conf,
            self._current_ad_key or "none",
            new_key or "none",
            self._enter_zone,
            self._exit_zone,
        )

        # CSV debug logging
        self._log_csv(det, green_x, cursor_x, offset, offset)

        return None

    # ---- Diagnostics ------------------------------------------------------

    def _init_csv(self) -> None:
        """Create CSV debug log file with headers if enabled in config."""
        if not config.get("debug.csv_log_enabled", False):
            self._csv_file = None
            return
        try:
            import os, csv
            from datetime import datetime
            log_dir = config.get("debug.log_dir", "./logs")
            os.makedirs(log_dir, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            self._csv_path = os.path.join(log_dir, f"slider_debug_{ts}.csv")
            self._csv_file = open(self._csv_path, "w", newline="")
            writer = csv.writer(self._csv_file)
            writer.writerow([
                "frame", "time", "green_raw", "green_smooth", "green_source",
                "cursor_raw", "cursor_smooth", "cursor_source",
                "cursor_conf", "offset", "pred_offset", "key",
                "cursor_v", "green_v", "enter_zone", "exit_zone"
            ])
            self._csv_file.flush()
            logger.info(f"CSV debug log: {self._csv_path}")
        except Exception as e:
            logger.debug(f"CSV init failed: {e}")
            self._csv_file = None

    def _log_csv(self, det: dict, raw_green: float, raw_cursor: float,
                 offset: float, pred_offset: float) -> None:
        """Write one frame of detection data to CSV."""
        if self._csv_file is None:
            return
        try:
            import csv
            writer = csv.writer(self._csv_file)
            writer.writerow([
                self._frame, f"{self.elapsed:.3f}",
                f"{raw_green:.1f}" if raw_green else "",
                f"{det.get('green_x', ''):.1f}" if det.get("green_x") else "",
                det.get("green_source", ""),
                f"{raw_cursor:.1f}" if raw_cursor else "",
                f"{det.get('cursor_x', ''):.1f}" if det.get("cursor_x") else "",
                det.get("cursor_source", ""),
                f"{det.get('cursor_conf', 0):.3f}",
                f"{offset:.1f}" if offset is not None else "",
                f"{pred_offset:.1f}" if pred_offset is not None else "",
                self._current_ad_key or "",
                f"{self._cursor_v:.2f}", f"{self._green_v:.2f}",
                self._enter_zone, self._exit_zone
            ])
            if self._frame % 10 == 0:
                self._csv_file.flush()
        except Exception:
            pass

    def _close_csv(self) -> None:
        """Close CSV log file."""
        if self._csv_file is not None:
            try:
                self._csv_file.close()
                logger.info(f"CSV log saved: {self._csv_path}")
            except Exception:
                pass
            self._csv_file = None

    def save_slider_debug(self, frame, det, tag=""):
        """Save a debug image of the slider ROI with detection overlay.

        Call from tick() e.g. every 20 frames: self.save_slider_debug(frame, det)
        Saves to debug_screenshots/slider_debug_<tag>_<ts>.png
        """
        try:
            import os, cv2
            from datetime import datetime
            debug_dir = config.get("debug.screenshot_dir", "./debug_screenshots")
            os.makedirs(debug_dir, exist_ok=True)

            if frame is None or frame.size == 0:
                return
            img = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR).copy()
            h, w = img.shape[:2]

            green_x = det.get("green_x")
            cursor_x = det.get("cursor_x")
            green_w = det.get("green_w", 0)
            offset = det.get("offset")

            # Green bar center line
            if green_x is not None:
                gx = int(green_x)
                cv2.line(img, (gx, 0), (gx, h - 1), (0, 255, 0), 2)
                # Width box
                if green_w > 0:
                    x1 = max(0, int(green_x - green_w / 2))
                    x2 = min(w - 1, int(green_x + green_w / 2))
                    cv2.rectangle(img, (x1, 2), (x2, h - 3), (0, 255, 0), 1)
                cv2.putText(img, f"G {gx} w={green_w}", (gx + 5, 15),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.35, (0, 255, 0), 1)

            # Cursor line
            if cursor_x is not None:
                cx = int(cursor_x)
                cv2.line(img, (cx, 0), (cx, h - 1), (255, 0, 0), 2)
                cv2.putText(img, f"C {cx}", (cx + 5, 30),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 0, 0), 1)

            # Dead zones
            if green_x is not None:
                gx = int(green_x)
                for zx, color, label in [
                    (gx - self._enter_zone, (0, 140, 255), "enter"),
                    (gx + self._enter_zone, (0, 140, 255), ""),
                    (gx - self._exit_zone, (255, 140, 0), "exit"),
                    (gx + self._exit_zone, (255, 140, 0), ""),
                ]:
                    if 0 <= zx < w:
                        cv2.line(img, (zx, 0), (zx, min(6, h - 1)), color, 1)
                        if label:
                            cv2.putText(img, label, (zx + 2, 10),
                                        cv2.FONT_HERSHEY_SIMPLEX, 0.3, color, 1)

            # Info text
            texts = [
                f"frame={self._frame} offset={offset:+.1f}" if offset else f"frame={self._frame}",
                f"key={self._current_ad_key or 'none'}",
                f"g_src={det.get('green_source','')} c_src={det.get('cursor_source','')}",
                f"g_px={det.get('green_px',0)} c_px={det.get('cursor_px',0)}",
                f"c_conf={det.get('cursor_conf',0):.2f}",
            ]
            y0 = h - 8 * len(texts) - 4
            for text in texts:
                cv2.putText(img, text, (4, y0),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.33, (255, 255, 255), 1,
                            cv2.LINE_AA)
                y0 += 12

            ts = datetime.now().strftime("%H%M%S")
            tag_str = f"_{tag}" if tag else ""
            path = os.path.join(debug_dir, f"slider_debug{tag_str}_{ts}_{self._frame:04d}.png")
            cv2.imwrite(path, img)
            return path
        except Exception as e:
            logger.debug(f"save_slider_debug error: {e}")
            return None

    def _save_diag(self, frame, roi: dict, tag: str = "diag") -> None:
        try:
            import os, cv2
            from datetime import datetime
            debug_dir = config.get("debug.screenshot_dir", "./debug_screenshots")
            os.makedirs(debug_dir, exist_ok=True)
            ts = datetime.now().strftime("%H%M%S")
            if frame is not None and frame.size > 0:
                path = os.path.join(debug_dir, f"slider_{tag}_{ts}.png")
                cv2.imwrite(path, cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR))
            full = self._capture.capture_full()
            if full is not None and full.size > 0:
                path = os.path.join(debug_dir, f"full_{tag}_{ts}.png")
                cv2.imwrite(path, cv2.cvtColor(full, cv2.COLOR_BGRA2BGR))
        except Exception as e:
            logger.debug(f"Save diag: {e}")

    # ---- Game-end detection -----------------------------------------------

    def _check_game_end(self) -> Optional[Event]:
        """Check result screen via multi-template full-area scan."""
        result = self._screen.check_result()
        if result == "caught":
            logger.info("Caught! (result screen detected)")
            self._stats["caught"] = self._stats.get("caught", 0) + 1
            self._stats["casts"] = self._stats.get("casts", 0) + 1
            return Event.QTE_COMPLETE
        if result == "escaped":
            logger.info("Escaped! (escape screen detected)")
            self._stats["escaped"] = self._stats.get("escaped", 0) + 1
            self._stats["casts"] = self._stats.get("casts", 0) + 1
            return Event.QTE_TIMEOUT
        return None

    def on_exit(self) -> None:
        self._release_all()
        self._close_csv()
        super().on_exit()


class AfkWaitState(FishingState):
    """Press L to open team menu, then wait for auto-catch (fallback mode).

    The AFK trick: opening a menu pauses the slider UI but the fish
    still exhausts in the background.
    """

    def __init__(self, machine: StateMachine, input_provider: InputProvider,
                 stats: dict) -> None:
        super().__init__(machine, "AFK_WAIT")
        self._input = input_provider
        self._stats = stats
        self._afk_wait: float = config.get("timing.afk_wait_delay", 15.0)

    def on_enter(self) -> None:
        super().on_enter()
        focus_game_window()
        time.sleep(0.15)
        logger.info("Pressing L (AFK menu trick)")
        self._input.press_key("l")
        time.sleep(0.5)
        logger.info(f"Waiting {self._afk_wait}s...")

    def tick(self) -> Optional[Event]:
        if self.elapsed >= self._afk_wait:
            self._stats["caught"] = self._stats.get("caught", 0) + 1
            self._stats["casts"] = self._stats.get("casts", 0) + 1
            return Event.QTE_COMPLETE
        return None


class DismissResultState(FishingState):
    """After a successful catch: wait 2s, click to dismiss result screen.

    Only Esc or click dismisses the result — we use click (matching
    NTEFishingTool HandleClickToClose).

    Failures go directly to CooldownState — no dismiss in that case.
    """

    DISMISS_WAIT = 2.0          # seconds to wait for result screen
    DISMISS_POST_CLICK = 0.3    # seconds after click

    def __init__(self, machine: StateMachine, input_provider: InputProvider) -> None:
        super().__init__(machine, "DISMISS_RESULT")
        self._input = input_provider

    def on_enter(self) -> None:
        super().on_enter()
        focus_game_window()
        time.sleep(0.1)

        logger.info(f"Fish caught! Waiting {self.DISMISS_WAIT}s for result screen...")
        time.sleep(self.DISMISS_WAIT)

        from src.utils.window_focus import get_game_window_rect
        rect = get_game_window_rect()
        if rect is not None:
            left, top, right, bottom = rect
            cx, cy = (left + right) // 2, (top + bottom) // 2
        else:
            cx, cy = 960, 540
        logger.info(f"Clicking ({cx}, {cy}) to dismiss result screen")
        self._input.click(cx, cy)
        time.sleep(self.DISMISS_POST_CLICK)

    def tick(self) -> Optional[Event]:
        return Event.COOLDOWN_DONE


class CooldownState(FishingState):
    """Delay between fishing attempts."""

    def __init__(self, machine: StateMachine) -> None:
        super().__init__(machine, "COOLDOWN")
        self._cooldown: float = config.get("timing.cooldown_delay", 2.0)

    def on_enter(self) -> None:
        super().on_enter()
        logger.debug(f"Cooldown {self._cooldown:.0f}s")

    def tick(self) -> Optional[Event]:
        if self.elapsed >= self._cooldown:
            return Event.COOLDOWN_DONE
        return None


class RecoveringState(FishingState):
    """Attempt recovery after error/timeout.

    MaaNTE auto_fish.py pattern: press Esc to clear any stuck menus/UI,
    then wait retry_delay before retrying.
    """

    def __init__(self, machine: StateMachine, input_provider: InputProvider) -> None:
        super().__init__(machine, "RECOVERING")
        self._input = input_provider
        self._failures: int = 0
        self._max_failures: int = config.get("bot.max_consecutive_failures", 5)
        self._retry_delay: float = config.get("timing.retry_delay", 3.0)

    def on_enter(self) -> None:
        super().on_enter()
        self._failures += 1
        logger.warning(f"Recovering ({self._failures}/{self._max_failures})")

        # Click to clear any stuck UI (Esc exits fishing, so click only)
        focus_game_window()
        time.sleep(0.1)
        for i in range(3):
            self._input.click(960, 540)
            time.sleep(0.5)
        logger.info("Recovery: cleared UI (click ×3)")

        # Wait retry delay
        logger.info(f"Recovery: waiting {self._retry_delay}s before retry")
        time.sleep(self._retry_delay)

    def tick(self) -> Optional[Event]:
        if self._failures >= self._max_failures:
            logger.error(f"Max failures ({self._max_failures}) — stopping")
            return Event.ERROR_UNRECOVERABLE
        logger.info("Recovery OK")
        return Event.RECOVERY_DONE

    def reset_failures(self) -> None:
        self._failures = 0


class ErrorStopState(FishingState):
    """Unrecoverable error."""

    def __init__(self, machine: StateMachine) -> None:
        super().__init__(machine, "ERROR_STOP")

    def on_enter(self) -> None:
        super().on_enter()
        logger.critical("Bot stopped — unrecoverable error!")

    def tick(self) -> Optional[Event]:
        return None


class ShutdownState(FishingState):
    """Bot shutting down."""

    def __init__(self, machine: StateMachine) -> None:
        super().__init__(machine, "SHUTDOWN")

    def on_enter(self) -> None:
        super().on_enter()
        logger.info("Bot shutting down")

    def tick(self) -> Optional[Event]:
        return None


# ---- Bot Orchestrator -----------------------------------------------------

class FishingBot:
    """High-level orchestrator for the auto-fishing bot."""

    def __init__(
        self,
        capture: CaptureManager,
        input_provider: InputProvider,
    ) -> None:
        self._capture = capture
        self._input = input_provider

        self._button_detector = ButtonDetector()
        self._slider_detector = SliderDetector()

        self._stats: dict = {"caught": 0, "escaped": 0, "casts": 0}

        self._machine = StateMachine()
        self._recovery_state: Optional[RecoveringState] = None
        self._build_machine()

    def _build_machine(self) -> None:
        m = self._machine
        slider_mode = config.get("bot.slider_mode", "active")

        # Shared game-screen detector (settlement / escape templates)
        screen = GameScreenDetector(self._capture)

        idle = IdleState(m)
        paused = PausedState(m)
        cast = CastRodState(m, self._input, screen)
        wait_bite = WaitBiteState(m, self._capture, self._button_detector)
        hook = HookState(m, self._input)
        slider_game = SliderGameState(
            m, self._capture, self._input, self._slider_detector, screen, self._stats
        )
        afk_wait = AfkWaitState(m, self._input, self._stats)
        dismiss = DismissResultState(m, self._input)
        cooldown = CooldownState(m)
        recovering = RecoveringState(m, self._input)
        error_stop = ErrorStopState(m)
        shutdown = ShutdownState(m)

        self._recovery_state = recovering

        for s in [idle, paused, cast, wait_bite, hook, slider_game, afk_wait,
                   dismiss, cooldown, recovering, error_stop, shutdown]:
            m.add_state(s)

        # Main flow: CAST → WAIT → HOOK → SLIDER_GAME → DISMISS → COOLDOWN → loop
        m.add_transition("IDLE", Event.START, "CAST_ROD")
        m.add_transition("CAST_ROD", Event.CAST_DONE, "WAIT_BITE")
        m.add_transition("WAIT_BITE", Event.BITE_DETECTED, "HOOK")

        if slider_mode == "afk":
            m.add_transition("HOOK", Event.HOOK_DONE, "AFK_WAIT")
            logger.info("Mode: AFK (menu trick)")
        else:
            m.add_transition("HOOK", Event.HOOK_DONE, "SLIDER_GAME")
            logger.info(
                f"Mode: Slider (template={'yes' if self._slider_detector.has_template else 'no'})"
            )

        # Slider outcomes — failures go to COOLDOWN (simple wait, no Esc/click)
        m.add_transition("SLIDER_GAME", Event.QTE_COMPLETE, "DISMISS_RESULT")
        m.add_transition("SLIDER_GAME", Event.QTE_TIMEOUT, "COOLDOWN")
        m.add_transition("SLIDER_GAME", Event.HOOK_MISSED, "COOLDOWN")

        # AFK outcomes
        m.add_transition("AFK_WAIT", Event.QTE_COMPLETE, "DISMISS_RESULT")

        # Post-result flow
        m.add_transition("DISMISS_RESULT", Event.COOLDOWN_DONE, "COOLDOWN")
        m.add_transition("COOLDOWN", Event.COOLDOWN_DONE, "CAST_ROD")

        # Error / recovery
        m.add_transition("WAIT_BITE", Event.BITE_TIMEOUT, "COOLDOWN")
        m.add_transition("RECOVERING", Event.RECOVERY_DONE, "CAST_ROD")
        m.add_transition("RECOVERING", Event.ERROR_UNRECOVERABLE, "ERROR_STOP")
        m.add_transition("ERROR_STOP", Event.STOP, "SHUTDOWN")

        m.set_start_state("IDLE")

    @property
    def machine(self) -> StateMachine:
        return self._machine

    @property
    def stats(self) -> dict:
        return dict(self._stats)

    def reset_stats(self) -> None:
        self._stats.update({"caught": 0, "escaped": 0, "casts": 0})

    @property
    def button_detector(self) -> ButtonDetector:
        return self._button_detector

    @property
    def slider_detector(self) -> SliderDetector:
        return self._slider_detector
