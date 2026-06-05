"""Input provider using PyAutoGUI (last-resort fallback).

PyAutoGUI is the most compatible with desktop apps but many games
block its high-level API. Use only when DirectInput and SendInput fail.
"""
from typing import Optional

from src.input.input_provider import InputProvider
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)


class PyAutoGUIProvider(InputProvider):
    """Input simulation via PyAutoGUI."""

    def __init__(self) -> None:
        self._pyautogui = None

    def name(self) -> str:
        return "PyAutoGUI"

    def is_available(self) -> bool:
        """Check if pyautogui can be imported."""
        if self._pyautogui is not None:
            return True
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.PAUSE = 0.0
            self._pyautogui = pyautogui
            return True
        except ImportError:
            logger.debug("pyautogui not installed")
            return False
        except Exception as e:
            logger.debug(f"pyautogui not available: {e}")
            return False

    def click(self, x: Optional[int] = None, y: Optional[int] = None,
              button: str = "left") -> bool:
        try:
            if x is not None and y is not None:
                self._pyautogui.click(x, y, button=button)
            else:
                self._pyautogui.click(button=button)
            return True
        except Exception as e:
            logger.error(f"PyAutoGUI click failed: {e}")
            return False

    def press_key(self, key: str) -> bool:
        try:
            self._pyautogui.press(key)
            return True
        except Exception as e:
            logger.error(f"PyAutoGUI press_key('{key}') failed: {e}")
            return False

    def key_down(self, key: str) -> bool:
        try:
            self._pyautogui.keyDown(key)
            return True
        except Exception as e:
            logger.error(f"PyAutoGUI key_down('{key}') failed: {e}")
            return False

    def key_up(self, key: str) -> bool:
        try:
            self._pyautogui.keyUp(key)
            return True
        except Exception as e:
            logger.error(f"PyAutoGUI key_up('{key}') failed: {e}")
            return False

    def move_to(self, x: int, y: int) -> bool:
        try:
            self._pyautogui.moveTo(x, y)
            return True
        except Exception as e:
            logger.error(f"PyAutoGUI move_to failed: {e}")
            return False
