"""Main fishing bot orchestrator.

Fishing flow (V4 - AFK Menu Trick):
    Press F to cast -> Wait for button to turn blue (BGR ColorMatch)
    -> Press F to hook -> Press L to open team formation menu
    -> Wait ~15s for fish to auto-catch -> Press Esc to dismiss -> Loop

The AFK trick: opening the team formation menu (L key) pauses the
slider UI but the fish still exhausts in the background, resulting
in an automatic catch after ~10-15 seconds.
"""
import time
from typing import Optional

from src.core.state_machine import Event, FishingState, StateMachine
from src.detection.button_detector import ButtonDetector
from src.detection.screen_capture import CaptureManager
from src.input.input_provider import InputProvider
from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager
from src.utils.window_focus import focus_game_window, is_game_focused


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
    """Press F to cast the fishing line."""

    def __init__(self, machine: StateMachine, input_provider: InputProvider) -> None:
        super().__init__(machine, "CAST_ROD")
        self._input = input_provider

    def on_enter(self) -> None:
        super().on_enter()
        focus_game_window()
        time.sleep(0.15)
        logger.info("Pressing F to cast")
        self._input.press_key("f")
        time.sleep(0.5)

    def tick(self) -> Optional[Event]:
        return Event.CAST_DONE


class WaitBiteState(FishingState):
    """Wait for fish to hook (button turns blue)."""

    def __init__(self, machine: StateMachine, capture: CaptureManager,
                 button_detector: ButtonDetector) -> None:
        super().__init__(machine, "WAIT_BITE")
        self._capture = capture
        self._detector = button_detector
        self._timeout: float = config.get("timing.blue_wait_timeout", 30.0)

    def on_enter(self) -> None:
        super().on_enter()
        self._detector.reset()

    def tick(self) -> Optional[Event]:
        if self.elapsed > self._timeout:
            logger.warning(f"Bite timeout after {self.elapsed:.1f}s")
            return Event.BITE_TIMEOUT

        roi = config.get_roi("fishing_button_area")
        frame = self._capture.capture_roi(roi)
        is_blue, _ = self._detector.tick(frame)

        if is_blue:
            logger.info(f"Fish hooked! (blue_pixels={self._detector.blue_pixels})")
            return Event.BITE_DETECTED
        return None


class HookState(FishingState):
    """Press F to hook the fish."""

    def __init__(self, machine: StateMachine, input_provider: InputProvider) -> None:
        super().__init__(machine, "HOOK")
        self._input = input_provider

    def on_enter(self) -> None:
        super().on_enter()
        focus_game_window()
        time.sleep(0.1)
        logger.info("Pressing F to hook")
        self._input.press_key("f")
        time.sleep(0.3)

    def tick(self) -> Optional[Event]:
        return Event.HOOK_DONE


class AfkWaitState(FishingState):
    """Press L to open team formation menu, then wait for auto-catch.

    The AFK trick: opening a menu (L for team formation, M for map)
    pauses the slider minigame UI but the fish still exhausts in the
    background. After ~afk_wait_delay seconds, the fish is caught.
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
        logger.info("Pressing L to open team menu (AFK trick)")
        self._input.press_key("l")
        time.sleep(0.5)
        logger.info(f"Waiting {self._afk_wait}s for fish to auto-catch...")

    def tick(self) -> Optional[Event]:
        if self.elapsed >= self._afk_wait:
            self._stats["caught"] = self._stats.get("caught", 0) + 1
            self._stats["casts"] = self._stats.get("casts", 0) + 1
            logger.info(
                f"AFK wait complete. Stats: {self._stats['caught']} caught, "
                f"{self._stats.get('escaped', 0)} escaped"
            )
            return Event.QTE_COMPLETE
        return None


class DismissResultState(FishingState):
    """Press Esc to close the result screen and the team menu."""

    def __init__(self, machine: StateMachine, input_provider: InputProvider) -> None:
        super().__init__(machine, "DISMISS_RESULT")
        self._input = input_provider

    def on_enter(self) -> None:
        super().on_enter()
        focus_game_window()
        time.sleep(0.1)
        delay = config.get("timing.button_click_delay", 0.3)
        # Press Esc twice: once to close result, once to close team menu
        logger.info("Pressing Esc to dismiss result screen")
        self._input.press_key("esc")
        time.sleep(0.4)
        logger.info("Pressing Esc again to close menu")
        self._input.press_key("esc")
        time.sleep(delay)

    def tick(self) -> Optional[Event]:
        return Event.COOLDOWN_DONE


class CooldownState(FishingState):
    """Short delay between fishing attempts."""

    def __init__(self, machine: StateMachine) -> None:
        super().__init__(machine, "COOLDOWN")
        self._cooldown: float = config.get("timing.cooldown_delay", 2.0)

    def on_enter(self) -> None:
        super().on_enter()
        logger.debug(f"Cooling down for {self._cooldown}s")

    def tick(self) -> Optional[Event]:
        if self.elapsed >= self._cooldown:
            return Event.COOLDOWN_DONE
        return None


class RecoveringState(FishingState):
    """Attempt recovery after an error or timeout."""

    def __init__(self, machine: StateMachine) -> None:
        super().__init__(machine, "RECOVERING")
        self._failures: int = 0
        self._max_failures: int = config.get("bot.max_consecutive_failures", 5)
        self._retry_delay: float = config.get("timing.retry_delay", 3.0)

    def on_enter(self) -> None:
        super().on_enter()
        self._failures += 1
        logger.warning(f"Recovering (attempt {self._failures}/{self._max_failures})")
        # Press Esc a few times to close any stuck menus
        time.sleep(self._retry_delay)

    def tick(self) -> Optional[Event]:
        if self._failures >= self._max_failures:
            logger.error(f"Max failures ({self._max_failures}) reached - stopping")
            return Event.ERROR_UNRECOVERABLE
        logger.info("Recovery OK, retrying")
        return Event.RECOVERY_DONE

    def reset_failures(self) -> None:
        self._failures = 0


class ErrorStopState(FishingState):
    """Unrecoverable error."""

    def __init__(self, machine: StateMachine) -> None:
        super().__init__(machine, "ERROR_STOP")

    def on_enter(self) -> None:
        super().on_enter()
        logger.critical("Bot stopped due to unrecoverable errors!")

    def tick(self) -> Optional[Event]:
        return None


class ShutdownState(FishingState):
    """Bot is shutting down cleanly."""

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

        self._stats: dict = {"caught": 0, "escaped": 0, "casts": 0}

        self._machine = StateMachine()
        self._recovery_state: Optional[RecoveringState] = None
        self._build_machine()

    def _build_machine(self) -> None:
        m = self._machine

        idle = IdleState(m)
        paused = PausedState(m)
        cast = CastRodState(m, self._input)
        wait_bite = WaitBiteState(m, self._capture, self._button_detector)
        hook = HookState(m, self._input)
        afk_wait = AfkWaitState(m, self._input, self._stats)
        dismiss = DismissResultState(m, self._input)
        cooldown = CooldownState(m)
        recovering = RecoveringState(m)
        error_stop = ErrorStopState(m)
        shutdown = ShutdownState(m)

        self._recovery_state = recovering

        for s in [idle, paused, cast, wait_bite, hook, afk_wait,
                   dismiss, cooldown, recovering, error_stop, shutdown]:
            m.add_state(s)

        # Normal flow: CAST -> WAIT -> HOOK -> AFK -> DISMISS -> COOLDOWN -> loop
        m.add_transition("IDLE", Event.START, "CAST_ROD")
        m.add_transition("CAST_ROD", Event.CAST_DONE, "WAIT_BITE")
        m.add_transition("WAIT_BITE", Event.BITE_DETECTED, "HOOK")
        m.add_transition("HOOK", Event.HOOK_DONE, "AFK_WAIT")
        m.add_transition("AFK_WAIT", Event.QTE_COMPLETE, "DISMISS_RESULT")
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
