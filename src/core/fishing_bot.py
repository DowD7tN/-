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
from typing import Any, Optional

from src.core.state_machine import Event, FishingState, StateMachine
from src.detection.button_detector import ButtonDetector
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
    """Pre-cast scene check + F×5 cast (MaaNTE ensure_fish_game pattern).

    Before casting, verifies we're actually in the fishing UI.
    If a settlement screen is stuck from a previous run, dismisses it first.
    """

    def __init__(self, machine: StateMachine, input_provider: InputProvider,
                 capture: CaptureManager) -> None:
        super().__init__(machine, "CAST_ROD")
        self._input = input_provider
        self._capture = capture
        self._settle_tpl: Any = None
        self._settle_roi = {"x": 566, "y": 642, "width": 150, "height": 23}
        self._load_settle_template()

    def _load_settle_template(self) -> None:
        import os, cv2
        td = config.get("template.template_dir", "./config/templates")
        if not os.path.isabs(td):
            td = os.path.normpath(
                os.path.join(os.path.dirname(__file__), "..", "..", td)
            )
        path = os.path.join(td, "settlement_blank.png")
        if os.path.isfile(path):
            self._settle_tpl = cv2.imread(path, cv2.IMREAD_COLOR)

    def _ensure_fish_game(self) -> None:
        """MaaNTE ensure_fish_game: clear stuck settlement, verify fishing UI.

        Checks up to 10 times. If settlement screen is detected, dismisses it
        and retries. Uses offset_roi_to_window() to scale ROI from 1280x720
        baseline to actual screen coordinates.
        """
        import cv2
        max_retries = config.get("timing.ensure_fish_game_retries", 10)
        for attempt in range(max_retries):
            if self._settle_tpl is not None:
                # Scale ROI from 1280x720 baseline → screen coordinates
                scaled_roi = offset_roi_to_window(self._settle_roi)
                frame = self._capture.capture_roi(scaled_roi)
                if frame is not None and frame.size > 0:
                    bgr = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
                    th, tw = self._settle_tpl.shape[:2]
                    if bgr.shape[0] >= th and bgr.shape[1] >= tw:
                        res = cv2.matchTemplate(bgr, self._settle_tpl, cv2.TM_CCOEFF_NORMED)
                        _, max_val, _, _ = cv2.minMaxLoc(res)
                        if max_val >= 0.8:
                            logger.info(
                                f"ensure_fish_game: settlement found (attempt {attempt + 1}), "
                                f"conf={max_val:.2f}, dismissing"
                            )
                            self._input.press_key("esc")
                            time.sleep(0.5)
                            self._input.press_key("esc")
                            time.sleep(0.3)
                            continue

            # No settlement detected — assume we're in fishing UI
            logger.debug(f"ensure_fish_game: OK (attempt {attempt + 1})")
            return

        logger.warning("ensure_fish_game: max retries reached, casting anyway")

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
        if self.elapsed > self._timeout:
            logger.warning(f"Bite timeout after {self.elapsed:.1f}s")
            return Event.BITE_TIMEOUT
        roi = offset_roi_to_window(config.get_roi("fishing_button_area"))
        frame = self._capture.capture_roi(roi)
        is_blue, _ = self._detector.tick(frame)
        if is_blue:
            logger.info(f"Fish hooked! (blue_px={self._detector.blue_pixels})")
            return Event.BITE_DETECTED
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
                 stats: dict) -> None:
        super().__init__(machine, "SLIDER_GAME")
        self._capture = capture
        self._input = input_provider
        self._detector = slider_detector
        self._stats = stats

        self._timeout: float = config.get("timing.slider_timeout", 30.0)
        self._dead_zone: int = config.get("detection.slider_dead_zone", 10)
        self._grace_period: float = config.get("timing.slider_start_grace_period", 5.0)
        self._hook_retry_interval: float = 2.0
        self._game_end_frames: int = config.get("timing.slider_game_end_confirm_frames", 5)
        self._frame: int = 0
        self._roi: dict = {}
        self._slider_appeared: bool = False
        self._confirm_frames: int = 0
        self._game_end_ticks: int = 0
        self._last_retry: float = -999.0
        self._current_ad_key: Optional[str] = None  # "a", "d", or None

        # Game-end templates
        self._settle_tpl: Any = None
        self._escape_tpl: Any = None
        self._settle_roi = {"x": 566, "y": 642, "width": 150, "height": 23}
        self._escape_roi = {"x": 590, "y": 349, "width": 99, "height": 22}
        self._load_game_end_templates()

    def on_enter(self) -> None:
        super().on_enter()
        focus_game_window()
        time.sleep(0.15)
        self._detector.reset()
        self._frame = 0
        self._slider_appeared = False
        self._confirm_frames = 0
        self._game_end_ticks = 0
        self._last_retry = -999.0
        self._current_ad_key = None

        base_roi = config.get_roi("slider_area")
        self._roi = offset_roi_to_window(base_roi)
        self._dead_zone = max(1, int(10.0 * self._roi["width"] / 481.0))

        logger.info(
            f"Slider: ROI=({self._roi['x']},{self._roi['y']}) "
            f"{self._roi['width']}x{self._roi['height']} dz={self._dead_zone}px"
        )

    # ---- set_ad_key (MaaNTE auto_fish.py pattern) -------------------------

    def _set_ad_key(self, key: Optional[str]) -> None:
        """MaaNTE set_ad_key: hold key_down until direction changes.

        Only sends key_up/key_down when the held key actually changes.
        Uses PostMessage (same as MaaNTE controller.post_key_down/up).
        """
        if self._current_ad_key == key:
            return
        if self._current_ad_key is not None:
            self._input.key_up(self._current_ad_key)
        if key is not None:
            self._input.key_down(key)
            logger.info(f"Slider key: {self._current_ad_key or 'none'} → {key}")
        elif self._current_ad_key is not None:
            logger.info(f"Slider key: {self._current_ad_key} → RELEASE")
        self._current_ad_key = key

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

        # ---- Wait for slider UI ----
        if not self._slider_appeared:
            if det["has_green"] and det["has_cursor"]:
                self._confirm_frames += 1
                if self._confirm_frames >= 3:
                    self._slider_appeared = True
                    logger.info(
                        f"Slider UI detected: green_x={det['green_x']:.0f} "
                        f"cursor_x={det['cursor_x']:.0f} "
                        f"[green={det['green_px']}px cursor={det['cursor_px']}px]"
                    )
                    self._save_diag(frame, self._roi, "start")
            else:
                self._confirm_frames = max(0, self._confirm_frames - 1)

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

        # ---- Game end: both cursor and green bar gone ----
        if not det["has_cursor"] and not det["has_green"]:
            self._game_end_ticks += 1
            if self._game_end_ticks >= self._game_end_frames:
                logger.info(f"Slider ended (UI gone {self._game_end_ticks}frames)")
                self._release_all()
                self._stats["caught"] = self._stats.get("caught", 0) + 1
                self._stats["casts"] = self._stats.get("casts", 0) + 1
                return Event.QTE_COMPLETE
        else:
            self._game_end_ticks = max(0, self._game_end_ticks - 1)

        # ---- Periodic: F key + game-end check every 10 frames ----
        # MaaNTE auto_fish.py pattern: release A/D → tap F → resume A/D
        if self._frame % 10 == 0:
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

        # ---- Direction control (MaaNTE set_ad_key) ----
        green_x = det["green_x"]
        cursor_x = det["cursor_x"]

        if cursor_x is not None and green_x is not None:
            offset = cursor_x - green_x
            if abs(offset) <= self._dead_zone:
                self._set_ad_key(None)
            elif offset > 0:
                self._set_ad_key("a")  # cursor right of green → A (move left)
            else:
                self._set_ad_key("d")  # cursor left of green → D (move right)

            if self._frame % 5 == 0:
                logger.info(
                    f"Slider: cursor={cursor_x:.0f} green={green_x:.0f} "
                    f"offset={offset:+.0f} key={self._current_ad_key or 'none'}"
                )
        else:
            self._set_ad_key(None)

        return None

    # ---- Diagnostics ------------------------------------------------------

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

    def _load_game_end_templates(self) -> None:
        import os, cv2
        td = config.get("template.template_dir", "./config/templates")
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
            logger.info(f"Templates: settle={self._settle_tpl.shape[1]}x{self._settle_tpl.shape[0]}")
        if self._escape_tpl is not None:
            logger.info(f"Templates: escape={self._escape_tpl.shape[1]}x{self._escape_tpl.shape[0]}")

    def _match_template_roi(self, template, baseline_roi: dict) -> tuple:
        import cv2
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
            return (max_val >= 0.8, max_val)
        except Exception:
            return (False, 0.0)

    def _check_game_end(self) -> Optional[Event]:
        """Check for settlement (caught) or escape screen via template matching."""
        found, conf = self._match_template_roi(self._settle_tpl, self._settle_roi)
        if found:
            logger.info(f"Caught! (settlement conf={conf:.2f})")
            self._stats["caught"] = self._stats.get("caught", 0) + 1
            self._stats["casts"] = self._stats.get("casts", 0) + 1
            return Event.QTE_COMPLETE
        found, conf = self._match_template_roi(self._escape_tpl, self._escape_roi)
        if found:
            logger.info(f"Escaped! (escape conf={conf:.2f})")
            self._stats["escaped"] = self._stats.get("escaped", 0) + 1
            self._stats["casts"] = self._stats.get("casts", 0) + 1
            return Event.QTE_TIMEOUT
        return None

    def on_exit(self) -> None:
        self._release_all()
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
    """Wait for settlement screen, then dismiss it (MaaNTE auto_fish.py pattern).

    Flow:
      1. Wait up to 15s for settlement screen to appear (template match)
      2. Once found: press Esc, verify it disappears, retry up to 5 times
      3. If settlement never appears after timeout, continue anyway
    """

    SETTLE_TIMEOUT = 15.0       # max wait for settlement to appear
    DISMISS_MAX_RETRIES = 5     # max Esc presses to close settlement
    DISMISS_CHECK_INTERVAL = 0.1

    def __init__(self, machine: StateMachine, input_provider: InputProvider,
                 capture: CaptureManager) -> None:
        super().__init__(machine, "DISMISS_RESULT")
        self._input = input_provider
        self._capture = capture
        self._dismiss_delay: float = config.get(
            "timing.slider_result_dismiss_delay", 0.8
        )
        self._settle_tpl = None  # type: cv2 template image | None
        self._settle_roi: dict = {"x": 566, "y": 642, "width": 150, "height": 23}
        self._load_template()

    def _load_template(self) -> None:
        import os
        td = config.get("template.template_dir", "./config/templates")
        if not os.path.isabs(td):
            td = os.path.normpath(
                os.path.join(os.path.dirname(__file__), "..", "..", td)
            )
        path = os.path.join(td, "settlement_blank.png")
        if os.path.isfile(path):
            import cv2
            self._settle_tpl = cv2.imread(path, cv2.IMREAD_COLOR)
            if self._settle_tpl is not None:
                logger.info(f"Settlement template loaded: "
                            f"{self._settle_tpl.shape[1]}x{self._settle_tpl.shape[0]}")

    def _check_settlement(self) -> tuple[bool, float]:
        """Capture scaled settlement ROI and template-match. Returns (found, conf)."""
        if self._settle_tpl is None:
            return (False, 0.0)
        try:
            import cv2
            scaled_roi = offset_roi_to_window(self._settle_roi)
            frame = self._capture.capture_roi(scaled_roi)
            if frame is None or frame.size == 0:
                return (False, 0.0)
            bgr = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
            th, tw = self._settle_tpl.shape[:2]
            if bgr.shape[0] < th or bgr.shape[1] < tw:
                return (False, 0.0)
            res = cv2.matchTemplate(bgr, self._settle_tpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, _ = cv2.minMaxLoc(res)
            return (max_val >= 0.8, max_val)
        except Exception:
            return (False, 0.0)

    def _wait_for_settlement(self) -> bool:
        """Wait for settlement screen to appear (scaled ROI capture)."""
        start = time.time()
        while time.time() - start < self.SETTLE_TIMEOUT:
            found, conf = self._check_settlement()
            if found:
                logger.info(f"Settlement detected (conf={conf:.2f})")
                return True
            time.sleep(self.DISMISS_CHECK_INTERVAL)
        logger.info("Settlement not detected within timeout, proceeding")
        return False

    def _dismiss_settlement(self) -> None:
        """Press Esc repeatedly until settlement disappears (verified via capture)."""
        for i in range(self.DISMISS_MAX_RETRIES):
            self._input.press_key("esc")
            time.sleep(0.35)
            found, _ = self._check_settlement()
            if not found:
                logger.info(f"Settlement dismissed (attempt {i + 1})")
                return
            time.sleep(0.15)
        logger.info("Settlement dismiss: max retries reached")

    def on_enter(self) -> None:
        super().on_enter()
        focus_game_window()
        time.sleep(self._dismiss_delay)
        # Phase 1: wait for settlement to appear
        if self._settle_tpl is not None:
            self._wait_for_settlement()
        # Phase 2: dismiss it
        if self._settle_tpl is not None:
            self._dismiss_settlement()
        else:
            # No template — fallback: press Esc twice
            logger.info("No settlement template, pressing Esc ×2")
            self._input.press_key("esc")
            time.sleep(0.4)
            self._input.press_key("esc")
            time.sleep(0.3)

    def tick(self) -> Optional[Event]:
        return Event.COOLDOWN_DONE


class CooldownState(FishingState):
    """Delay between fishing attempts."""

    def __init__(self, machine: StateMachine) -> None:
        super().__init__(machine, "COOLDOWN")
        self._cooldown: float = config.get("timing.cooldown_delay", 2.0)

    def on_enter(self) -> None:
        super().on_enter()
        logger.debug(f"Cooldown {self._cooldown}s")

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

        # Press Esc ×3 to clear any stuck menus/UI (settlement, team menu, etc.)
        focus_game_window()
        time.sleep(0.1)
        for i in range(3):
            self._input.press_key("esc")
            time.sleep(0.3)
        logger.info("Recovery: cleared menus (Esc ×3)")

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

        idle = IdleState(m)
        paused = PausedState(m)
        cast = CastRodState(m, self._input, self._capture)
        wait_bite = WaitBiteState(m, self._capture, self._button_detector)
        hook = HookState(m, self._input)
        slider_game = SliderGameState(
            m, self._capture, self._input, self._slider_detector, self._stats
        )
        afk_wait = AfkWaitState(m, self._input, self._stats)
        dismiss = DismissResultState(m, self._input, self._capture)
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

        # Slider outcomes
        m.add_transition("SLIDER_GAME", Event.QTE_COMPLETE, "DISMISS_RESULT")
        m.add_transition("SLIDER_GAME", Event.QTE_TIMEOUT, "RECOVERING")
        m.add_transition("SLIDER_GAME", Event.HOOK_MISSED, "RECOVERING")

        # AFK outcomes
        m.add_transition("AFK_WAIT", Event.QTE_COMPLETE, "DISMISS_RESULT")

        # Post-result flow
        m.add_transition("DISMISS_RESULT", Event.COOLDOWN_DONE, "COOLDOWN")
        m.add_transition("COOLDOWN", Event.COOLDOWN_DONE, "CAST_ROD")

        # Error / recovery
        m.add_transition("WAIT_BITE", Event.BITE_TIMEOUT, "RECOVERING")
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
