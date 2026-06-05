"""Input provider using pydirectinput (DirectInput API).

pydirectinput uses DirectInput scan codes via SendInput. Many modern
games can detect and block this, but it's still effective for some.
For better results, use PostMessage or Legacy provider first.
"""
from typing import Optional

from src.input.input_provider import InputProvider
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)


class DirectInputProvider(InputProvider):
    """Input simulation via pydirectinput library.

    Note: pydirectinput is the standard recommendation for game
    automation, but many modern anti-cheat systems (including 异环's)
    block the LLMHF_INJECTED-flagged events it generates. We keep it
    as a mid-tier fallback after PostMessage and Legacy providers.
    """

    def __init__(self) -> None:
        self._pydirectinput = None

    def name(self) -> str:
        return "pydirectinput (DirectInput)"

    def is_available(self) -> bool:
        """Check if pydirectinput can be imported and used."""
        if self._pydirectinput is not None:
            return True
        try:
            import pydirectinput
            # Disable the default 0.1s pause between actions
            pydirectinput.FAILSAFE = False
            pydirectinput.PAUSE = 0.0
            self._pydirectinput = pydirectinput
            # Quick smoke test: move mouse by 0 pixels (harmless)
            pydirectinput.moveRel(0, 0, _pause=False)
            return True
        except ImportError:
            logger.debug("pydirectinput not installed")
            return False
        except Exception as e:
            logger.debug(f"pydirectinput not available: {e}")
            return False

    def click(self, x: Optional[int] = None, y: Optional[int] = None,
              button: str = "left") -> bool:
        try:
            di = self._pydirectinput
            if x is not None and y is not None:
                di.moveTo(x, y, _pause=False)
            mouse_button = button if button in ("left", "right", "middle") else "left"
            di.click(button=mouse_button, _pause=False)
            return True
        except Exception as e:
            logger.error(f"DirectInput click failed: {e}")
            return False

    def press_key(self, key: str) -> bool:
        try:
            self._pydirectinput.press(key, _pause=False)
            return True
        except Exception as e:
            logger.error(f"DirectInput press_key('{key}') failed: {e}")
            return False

    def key_down(self, key: str) -> bool:
        try:
            self._pydirectinput.keyDown(key, _pause=False)
            return True
        except Exception as e:
            logger.error(f"DirectInput key_down('{key}') failed: {e}")
            return False

    def key_up(self, key: str) -> bool:
        try:
            self._pydirectinput.keyUp(key, _pause=False)
            return True
        except Exception as e:
            logger.error(f"DirectInput key_up('{key}') failed: {e}")
            return False

    def move_to(self, x: int, y: int) -> bool:
        try:
            self._pydirectinput.moveTo(x, y, _pause=False)
            return True
        except Exception as e:
            logger.error(f"DirectInput move_to failed: {e}")
            return False
