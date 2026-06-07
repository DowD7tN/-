"""Input provider using legacy Win32 keybd_event / mouse_event APIs.

Many modern games hook SendInput but forget to hook the older
keybd_event and mouse_event functions. This provider also uses
the WM_ACTIVATE trick (from MaaNTE) to fool the game into thinking
the window was legitimately activated by a mouse click, and uses
MapVirtualKeyW for real OEM scan codes.

API refs:
    keybd_event(bVk, bScan, dwFlags, dwExtraInfo)
    mouse_event(dwFlags, dx, dy, dwData, dwExtraInfo)
"""
import ctypes
import time
from ctypes import wintypes
from typing import Optional

from src.input.input_provider import InputProvider
from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)
config = ConfigManager()

# ---- Legacy API constants ---------------------------------------------------

# Legacy mouse event flags
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000

# Legacy keyboard event flags
KEYEVENTF_KEYDOWN = 0x0000
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_SCANCODE = 0x0008

# Window message constants
WM_ACTIVATE = 0x0006
WA_CLICKACTIVE = 2

# Non-zero dwExtraInfo to avoid LLMHF_INJECTED detection patterns
LEGACY_EXTRA_INFO = 0x4D41414E  # "MAAN" in hex

# Virtual key codes for common keys
VK_CODES: dict[str, int] = {
    "w": 0x57, "a": 0x41, "s": 0x53, "d": 0x44,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "f": 0x46, "e": 0x45, "q": 0x51, "r": 0x52,
    "l": 0x4C,
    "space": 0x20, "enter": 0x0D, "tab": 0x09,
    "esc": 0x1B, "escape": 0x1B,
    "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
}

# Hardcoded OEM scan codes (NTEFishingTool SimulateEventHandler constants).
# keybd_event with KEYEVENTF_SCANCODE uses these directly — exactly what
# the working C# reference sends.  Matching NTEFishingTool byte-for-byte.
SCAN_CODES: dict[str, int] = {
    "a": 0x1E, "d": 0x20, "f": 0x21,
    "q": 0x10, "e": 0x12, "r": 0x13, "w": 0x11,
    "l": 0x26,
    "esc": 0x01, "escape": 0x01,
    "space": 0x39, "enter": 0x1C, "tab": 0x0F,
}


class LegacyInputProvider(InputProvider):
    """Input simulation via legacy keybd_event / mouse_event APIs.

    Techniques from MaaNTE:
      1. WM_ACTIVATE + WA_CLICKACTIVE via SendMessage before input
      2. MapVirtualKeyW for real OEM scan codes
      3. Non-zero dwExtraInfo on keybd_event calls
    """

    def __init__(self) -> None:
        self._user32 = None
        self._hwnd: Optional[int] = None
        self._screen_w: int = 1920
        self._screen_h: int = 1080
        self._extra_info = LEGACY_EXTRA_INFO

    def name(self) -> str:
        return "Legacy keybd_event/mouse_event"

    def is_available(self) -> bool:
        """Find the game window and load legacy API functions."""
        try:
            self._user32 = ctypes.windll.user32
            self._screen_w = self._user32.GetSystemMetrics(0)
            self._screen_h = self._user32.GetSystemMetrics(1)

            # Find game window by title
            title_keyword = config.get("game_window.title_keyword", "异环")
            found_hwnd = ctypes.c_void_p(0)

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def enum_callback(hwnd, _lparam):
                if not self._user32.IsWindowVisible(hwnd):
                    return True
                length = self._user32.GetWindowTextLengthW(hwnd)
                if length == 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                self._user32.GetWindowTextW(hwnd, buf, length + 1)
                if title_keyword in (buf.value or ""):
                    nonlocal found_hwnd
                    found_hwnd.value = hwnd
                    return False
                return True

            self._user32.EnumWindows(enum_callback, 0)
            self._hwnd = found_hwnd.value if found_hwnd.value else None

            if self._hwnd is None:
                logger.debug(
                    f"Legacy: no visible window with '{title_keyword}' found"
                )
                return False

            # Smoke test: call keybd_event with no-op (keyup on key 0)
            self._user32.keybd_event(0, 0, KEYEVENTF_KEYUP, 0)
            logger.info(f"Legacy provider ready, HWND=0x{self._hwnd:08X}")
            return True

        except Exception as e:
            logger.debug(f"Legacy provider not available: {e}")
            self._hwnd = None
            return False

    def _get_scan_code(self, key: str) -> int:
        """Get OEM scan code for a key.

        Uses NTEFishingTool hardcoded scan codes first (byte-exact match),
        falls back to MapVirtualKeyW for unknown keys.
        """
        key_lower = key.lower()
        if key_lower in SCAN_CODES:
            return SCAN_CODES[key_lower]
        vk = VK_CODES.get(key_lower)
        if vk is None or self._user32 is None:
            return 0
        try:
            return self._user32.MapVirtualKeyW(vk, 0)  # MAPVK_VK_TO_VSC = 0
        except Exception:
            return 0

    def _activate_window(self) -> None:
        """MaaNTE technique: Send WM_ACTIVATE + WA_CLICKACTIVE.

        This fools the game into thinking the window was activated by a
        real mouse click, which can unblock keyboard input that would
        otherwise be ignored.
        """
        if self._hwnd is None or self._user32 is None:
            return
        try:
            self._user32.SendMessageW(
                self._hwnd, WM_ACTIVATE, WA_CLICKACTIVE, 0
            )
        except Exception:
            pass

    def _focus_window(self) -> None:
        """Bring the game window to foreground (traditional method)."""
        if self._hwnd is None:
            return
        try:
            SW_RESTORE = 9
            if self._user32.IsIconic(self._hwnd):
                self._user32.ShowWindow(self._hwnd, SW_RESTORE)
            self._user32.SetForegroundWindow(self._hwnd)
            time.sleep(0.05)
        except Exception:
            pass

    def _screen_to_absolute(self, screen_x: int, screen_y: int) -> tuple[int, int]:
        """Convert screen coords to 0-65535 absolute coordinates."""
        abs_x = int(screen_x * 65535 / self._screen_w)
        abs_y = int(screen_y * 65535 / self._screen_h)
        return (abs_x, abs_y)

    # -- Mouse ----------------------------------------------------------------

    def click(self, x: Optional[int] = None, y: Optional[int] = None,
              button: str = "left") -> bool:
        try:
            if self._user32 is None or self._hwnd is None:
                return False

            self._activate_window()
            self._focus_window()

            if x is not None and y is not None:
                abs_x, abs_y = self._screen_to_absolute(x, y)
                self._user32.mouse_event(
                    MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE,
                    abs_x, abs_y, 0, self._extra_info,
                )
                time.sleep(0.01)

            if button == "left":
                down = MOUSEEVENTF_LEFTDOWN
                up = MOUSEEVENTF_LEFTUP
            else:
                down = MOUSEEVENTF_RIGHTDOWN
                up = MOUSEEVENTF_RIGHTUP

            self._user32.mouse_event(down, 0, 0, 0, self._extra_info)
            time.sleep(0.03)
            self._user32.mouse_event(up, 0, 0, 0, self._extra_info)
            return True
        except Exception as e:
            logger.error(f"Legacy click failed: {e}")
            return False

    def move_to(self, x: int, y: int) -> bool:
        try:
            if self._user32 is None:
                return False
            abs_x, abs_y = self._screen_to_absolute(x, y)
            self._user32.mouse_event(
                MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE,
                abs_x, abs_y, 0, self._extra_info,
            )
            return True
        except Exception as e:
            logger.error(f"Legacy move_to failed: {e}")
            return False

    # -- Keyboard -------------------------------------------------------------

    def press_key(self, key: str) -> bool:
        """Press and release a key via keybd_event with KEYEVENTF_SCANCODE.

        Matches NTEFishingTool SendScanCodeKeyPress exactly:
          keybd_event(0, scanCode, KEYEVENTF_SCANCODE | KEYEVENTF_KEYDOWN, 0)
          sleep(50ms)
          keybd_event(0, scanCode, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP, 0)
        """
        try:
            if self._user32 is None:
                return False

            scan = self._get_scan_code(key)
            if scan == 0:
                logger.warning(f"Legacy: unknown key '{key}'")
                return False

            self._user32.keybd_event(0, scan, KEYEVENTF_SCANCODE | KEYEVENTF_KEYDOWN, 0)
            time.sleep(0.05)
            self._user32.keybd_event(0, scan, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP, 0)
            return True
        except Exception as e:
            logger.error(f"Legacy press_key('{key}') failed: {e}")
            return False

    def key_down(self, key: str) -> bool:
        """Hold a key down via keybd_event with KEYEVENTF_SCANCODE.

        Matches NTEFishingTool SendScanCodeKeyDown exactly:
          keybd_event(0, scanCode, KEYEVENTF_SCANCODE | KEYEVENTF_KEYDOWN, 0)
        """
        try:
            if self._user32 is None:
                return False

            scan = self._get_scan_code(key)
            if scan == 0:
                return False

            self._user32.keybd_event(0, scan, KEYEVENTF_SCANCODE | KEYEVENTF_KEYDOWN, 0)
            return True
        except Exception as e:
            logger.error(f"Legacy key_down('{key}') failed: {e}")
            return False

    def key_up(self, key: str) -> bool:
        """Release a held key via keybd_event with KEYEVENTF_SCANCODE.

        Matches NTEFishingTool SendScanCodeKeyUp exactly:
          keybd_event(0, scanCode, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP, 0)
        """
        try:
            if self._user32 is None:
                return False

            scan = self._get_scan_code(key)
            if scan == 0:
                return False

            self._user32.keybd_event(0, scan, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP, 0)
            return True
        except Exception as e:
            logger.error(f"Legacy key_up('{key}') failed: {e}")
            return False
