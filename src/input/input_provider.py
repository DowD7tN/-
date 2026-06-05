"""Abstract input provider interface for the auto-fishing bot.

Defines the contract that all input backends must implement.
Also provides a factory function to auto-detect the best available provider.
"""
import time
from abc import ABC, abstractmethod
from typing import List, Optional

from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)


class InputProvider(ABC):
    """Abstract base class for input simulation backends."""

    @abstractmethod
    def name(self) -> str:
        """Return a human-readable name for this provider."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Check whether this provider can be used right now."""
        ...

    @abstractmethod
    def click(self, x: Optional[int] = None, y: Optional[int] = None,
              button: str = "left") -> bool:
        """Click at the given coordinates (or current position if None)."""
        ...

    @abstractmethod
    def press_key(self, key: str) -> bool:
        """Press and release a single key."""
        ...

    @abstractmethod
    def key_down(self, key: str) -> bool:
        """Hold a key down (for charge mechanics)."""
        ...

    @abstractmethod
    def key_up(self, key: str) -> bool:
        """Release a held key."""
        ...

    @abstractmethod
    def move_to(self, x: int, y: int) -> bool:
        """Move the mouse cursor to absolute coordinates."""
        ...

    def sleep(self, seconds: float) -> None:
        """Small delay helper."""
        time.sleep(seconds)


class InputFactory:
    """Factory that auto-detects and creates the best available input provider."""

    # Provider priority: MaaNTE uses PostMessage to UnrealWindow for keyboard.
    # This sends WM_KEYDOWN/UP directly to the game window, bypassing
    # SendInput's LLMHF_INJECTED detection. Requires Admin privileges.
    # If PostMessage fails, fall back to Win32 SendInput → Legacy → etc.
    PROVIDER_ORDER = [
        "ArduinoInputProvider",
        "PostMessageProvider",
        "Win32InputProvider",
        "LegacyInputProvider",
        "DirectInputProvider",
        "PyAutoGUIProvider",
    ]

    _provider: Optional[InputProvider] = None

    @classmethod
    def create(cls, preferred: Optional[str] = None) -> Optional[InputProvider]:
        """Create the best available input provider.

        Args:
            preferred: Force use of a specific provider name, or 'auto' for
                       automatic detection.

        Returns:
            An InputProvider instance, or None if no provider works.
        """
        config = ConfigManager()
        method = preferred or config.get("input.method", "auto")
        methods_order = config.get("input.methods", cls.PROVIDER_ORDER)

        if method != "auto":
            # Force a specific method
            methods_order = [method]

        for method_name in methods_order:
            provider = cls._try_create(method_name)
            if provider and provider.is_available():
                logger.info(f"Input provider selected: {provider.name()}")
                cls._provider = provider
                return provider

        logger.error("No input provider available!")
        return None

    @classmethod
    def get_provider(cls) -> Optional[InputProvider]:
        """Return the currently active provider (or None)."""
        return cls._provider

    @classmethod
    def _try_create(cls, method_name: str) -> Optional[InputProvider]:
        """Try to instantiate a provider by its descriptive name."""
        mapping = {
            "pydirectinput": "DirectInputProvider",
            "win32api": "Win32InputProvider",
            "pyautogui": "PyAutoGUIProvider",
            "postmessage": "PostMessageProvider",
            "legacy": "LegacyInputProvider",
            "arduino": "ArduinoInputProvider",
        }
        class_name = mapping.get(method_name, method_name)

        if class_name == "ArduinoInputProvider":
            try:
                from src.input.arduino_provider import ArduinoInputProvider
                return ArduinoInputProvider()
            except Exception as e:
                logger.debug(f"ArduinoInputProvider not available: {e}")
        elif class_name == "LegacyInputProvider":
            try:
                from src.input.legacy_provider import LegacyInputProvider
                return LegacyInputProvider()
            except Exception as e:
                logger.debug(f"LegacyInputProvider not available: {e}")
        elif class_name == "PostMessageProvider":
            try:
                from src.input.postmessage_provider import PostMessageProvider
                return PostMessageProvider()
            except Exception as e:
                logger.debug(f"PostMessageProvider not available: {e}")
        elif class_name == "DirectInputProvider":
            try:
                from src.input.directinput_provider import DirectInputProvider
                return DirectInputProvider()
            except Exception as e:
                logger.debug(f"DirectInputProvider not available: {e}")
        elif class_name == "Win32InputProvider":
            try:
                from src.input.win32_provider import Win32InputProvider
                return Win32InputProvider()
            except Exception as e:
                logger.debug(f"Win32InputProvider not available: {e}")
        elif class_name == "PyAutoGUIProvider":
            try:
                from src.input.pyautogui_provider import PyAutoGUIProvider
                return PyAutoGUIProvider()
            except Exception as e:
                logger.debug(f"PyAutoGUIProvider not available: {e}")

        return None
