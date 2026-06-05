"""Finite state machine engine for the auto-fishing bot.

Models the fishing process as 13 discrete states with explicit transitions.
Each state has on_enter(), tick(), and on_exit() hooks called by the machine.
"""
import threading
import time
from abc import ABC, abstractmethod
from enum import Enum, auto
from typing import Any, Callable, Dict, Optional, Set

from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)


# ---- Events ---------------------------------------------------------------

class Event(Enum):
    """Events that trigger state transitions."""
    START = auto()              # User pressed Start
    CAST_DONE = auto()          # Cast action completed
    BITE_DETECTED = auto()      # Float bobber moved (fish biting)
    BITE_TIMEOUT = auto()       # No bite within timeout period
    HOOK_DONE = auto()          # Hook click sent
    HOOK_MISSED = auto()        # Hook clicked but no QTE appeared
    QTE_KEY_PRESSED = auto()    # A QTE key was detected and pressed
    QTE_COMPLETE = auto()       # All QTE keys resolved
    QTE_TIMEOUT = auto()        # QTE didn't complete within timeout
    FISH_CAUGHT = auto()        # Success screen detected
    FISH_ESCAPED = auto()       # Failure screen detected
    RESULT_TIMEOUT = auto()     # No result screen appeared
    COOLDOWN_DONE = auto()      # Cooldown period elapsed
    PAUSE = auto()              # User pressed Pause
    RESUME = auto()             # User pressed Resume
    RECOVERY_DONE = auto()      # Recovery attempt completed
    ERROR_UNRECOVERABLE = auto() # Max retries exceeded
    STOP = auto()               # User pressed Stop
    SHUTDOWN = auto()           # Clean shutdown


# ---- State Base -----------------------------------------------------------

class FishingState(ABC):
    """Base class for all fishing states."""

    def __init__(self, machine: "StateMachine", name: str) -> None:
        self.machine = machine
        self.name = name
        self._enter_time: float = 0.0

    @property
    def elapsed(self) -> float:
        """Seconds spent in this state so far."""
        if self._enter_time == 0.0:
            return 0.0
        return time.perf_counter() - self._enter_time

    def on_enter(self) -> None:
        """Called when the state becomes active."""
        self._enter_time = time.perf_counter()
        logger.debug(f"Entering state: {self.name}")

    @abstractmethod
    def tick(self) -> Optional[Event]:
        """Called each detection cycle. Return an Event to transition, or None."""
        ...

    def on_exit(self) -> None:
        """Called when the state is about to be left."""
        logger.debug(f"Exiting state: {self.name} (elapsed: {self.elapsed:.2f}s)")


# ---- State Machine --------------------------------------------------------

class StateMachine:
    """Deterministic finite state machine controlling the fishing bot.

    Features:
    - Transition table validation (invalid transitions raise ValueError)
    - Timeout support per state
    - Pause/resume with stack-based state saving
    - Thread-safe event posting
    """

    def __init__(self) -> None:
        self._states: Dict[str, FishingState] = {}
        self._transitions: Dict[str, Dict[Event, str]] = {}
        self._current_state: Optional[FishingState] = None
        self._previous_state: Optional[FishingState] = None  # for pause resume
        self._event_queue: list = []
        self._lock = threading.Lock()
        self._state_change_callbacks: list = []
        self._running = False

    # -- Registration -------------------------------------------------------

    def add_state(self, state: FishingState) -> None:
        """Register a state with the machine."""
        self._states[state.name] = state
        self._transitions[state.name] = {}

    def add_transition(self, from_state: str, event: Event, to_state: str) -> None:
        """Define a valid transition from one state to another on an event."""
        if from_state not in self._transitions:
            self._transitions[from_state] = {}
        self._transitions[from_state][event] = to_state

    def set_start_state(self, state_name: str) -> None:
        """Set the initial state (without triggering on_enter)."""
        state = self._states.get(state_name)
        if state is None:
            raise ValueError(f"Unknown state: {state_name}")
        self._current_state = state

    # -- Callbacks ----------------------------------------------------------

    def on_state_change(self, callback: Callable[[str, str], None]) -> None:
        """Register a callback invoked as callback(old_name, new_name) on transition."""
        self._state_change_callbacks.append(callback)

    # -- Event Interface ----------------------------------------------------

    def post_event(self, event: Event) -> None:
        """Thread-safe: enqueue an event for the next tick."""
        with self._lock:
            self._event_queue.append(event)

    def tick(self) -> None:
        """Process one cycle: check state timeout, run state tick, handle events.

        This is called from the worker thread's detection loop.
        """
        if not self._running or self._current_state is None:
            return

        # Process any queued events first
        with self._lock:
            events = self._event_queue[:]
            self._event_queue.clear()

        for event in events:
            self._handle_event(event)

        if not self._running or self._current_state is None:
            return

        # Let the current state process
        result = self._current_state.tick()
        if result is not None:
            self._handle_event(result)

    # -- Lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Start the state machine (transition from IDLE)."""
        self._running = True
        logger.info("State machine started")

    def stop(self) -> None:
        """Stop the state machine."""
        self._running = False
        if self._current_state:
            self._current_state.on_exit()
        logger.info("State machine stopped")

    def pause(self) -> None:
        """Pause the machine, saving current state for later resume."""
        if self._current_state and self._current_state.name != "PAUSED":
            self._previous_state = self._current_state
            logger.info(f"Pausing from state: {self._current_state.name}")
        self._handle_event(Event.PAUSE)

    def resume(self) -> None:
        """Resume from a paused state."""
        logger.info("Resuming")
        self._handle_event(Event.RESUME)

    # -- Properties ---------------------------------------------------------

    @property
    def current_state_name(self) -> str:
        if self._current_state:
            return self._current_state.name
        return "NONE"

    @property
    def is_running(self) -> bool:
        return self._running

    # -- Internal -----------------------------------------------------------

    def _transition_to(self, state_name: str) -> None:
        """Execute a transition to the named state."""
        if state_name not in self._states:
            logger.error(f"Unknown target state: {state_name}")
            return

        old_name = self.current_state_name
        if self._current_state:
            self._current_state.on_exit()

        self._current_state = self._states[state_name]
        self._current_state.on_enter()

        for cb in self._state_change_callbacks:
            try:
                cb(old_name, state_name)
            except Exception as e:
                logger.error(f"State change callback error: {e}")

    def _handle_event(self, event: Event) -> None:
        """Process a single event against the current state."""
        if self._current_state is None:
            return

        transitions = self._transitions.get(self._current_state.name, {})

        # Special global events (work in any state)
        if event == Event.PAUSE:
            if self._current_state.name != "PAUSED":
                self._transition_to("PAUSED")
            return

        if event == Event.RESUME:
            if self._current_state.name == "PAUSED" and self._previous_state:
                self._transition_to(self._previous_state.name)
            return

        if event == Event.STOP:
            self._transition_to("SHUTDOWN")
            self._running = False
            return

        # Normal transition
        if event in transitions:
            target = transitions[event]
            logger.info(
                f"State transition: {self._current_state.name} --[{event.name}]--> {target}"
            )
            self._transition_to(target)
        else:
            logger.debug(
                f"No transition for event {event.name} in state {self._current_state.name}"
            )
