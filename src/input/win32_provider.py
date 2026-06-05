"""Input provider using Win32 SendInput API via ctypes.

Key techniques (from MaaNTE/MaaFramework):
  1. Non-zero dwExtraInfo — helps bypass LLMHF_INJECTED detection.
  2. MapVirtualKeyW for real OEM scan codes (not hardcoded).
  3. KEYEVENTF_SCANCODE flag so the game sees proper scan codes.
  4. Batched SendInput (keydown+keyup in single call) for atomicity.

CRITICAL: dwExtraInfo is ULONG_PTR (pointer-sized integer), NOT a pointer.
Using ctypes.POINTER was the root cause of ERROR_INVALID_PARAMETER.
"""
import ctypes
import time
from ctypes import wintypes
from typing import Optional

from src.input.input_provider import InputProvider
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)


# ---- Win32 constants and structures -----------------------------------------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

# Mouse events
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_MOVE = 0x0001

# Keyboard events
KEYEVENTF_KEYDOWN = 0x0000
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

# Non-zero dwExtraInfo value (ULONG_PTR, so pointer-sized integer).
# Set directly as an integer value, NOT through ctypes.pointer().
SENDINPUT_EXTRA_INFO = 0x4D41414E  # "MAAN" in hex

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


class MOUSEINPUT(ctypes.Structure):
    """MOUSEINPUT with correct ULONG_PTR for dwExtraInfo."""
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", wintypes.LPARAM),  # ULONG_PTR, NOT a pointer!
    ]


class KEYBDINPUT(ctypes.Structure):
    """KEYBDINPUT with correct ULONG_PTR for dwExtraInfo."""
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", wintypes.LPARAM),  # ULONG_PTR, NOT a pointer!
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", INPUT_UNION),
    ]


class Win32InputProvider(InputProvider):
    """Input simulation via Win32 SendInput API.

    Uses batched SendInput (keydown+keyup in one call) with proper
    OEM scan codes and non-zero dwExtraInfo. This is the most
    reliable software-only approach for DirectInput/RawInput games.
    """

    def __init__(self) -> None:
        self._user32 = None
        self._screen_w: int = 1920
        self._screen_h: int = 1080

    def name(self) -> str:
        return "Win32 SendInput"

    def is_available(self) -> bool:
        """Check if we can access user32.dll on Windows."""
        if self._user32 is not None:
            return True
        try:
            self._user32 = ctypes.windll.user32
            self._screen_w = self._user32.GetSystemMetrics(0)
            self._screen_h = self._user32.GetSystemMetrics(1)
            return True
        except Exception as e:
            logger.debug(f"Win32 SendInput not available: {e}")
            return False

    def _get_scan_code(self, vk: int) -> int:
        """Get the real OEM scan code via MapVirtualKeyW."""
        if self._user32 is None:
            return 0
        try:
            return self._user32.MapVirtualKeyW(vk, 0)  # MAPVK_VK_TO_VSC = 0
        except Exception:
            return 0

    # -- Mouse ----------------------------------------------------------------

    def click(self, x: Optional[int] = None, y: Optional[int] = None,
              button: str = "left") -> bool:
        try:
            if x is not None and y is not None:
                self._send_mouse_move(x, y)
                time.sleep(0.01)

            if button == "left":
                self._send_mouse_event(MOUSEEVENTF_LEFTDOWN)
                time.sleep(0.025)
                self._send_mouse_event(MOUSEEVENTF_LEFTUP)
            elif button == "right":
                self._send_mouse_event(MOUSEEVENTF_RIGHTDOWN)
                time.sleep(0.025)
                self._send_mouse_event(MOUSEEVENTF_RIGHTUP)
            return True
        except Exception as e:
            logger.error(f"Win32 click failed: {e}")
            return False

    def move_to(self, x: int, y: int) -> bool:
        try:
            self._send_mouse_move(x, y)
            return True
        except Exception as e:
            logger.error(f"Win32 move_to failed: {e}")
            return False

    # -- Keyboard -------------------------------------------------------------

    def press_key(self, key: str) -> bool:
        """Press and release a key (batched keydown+keyup in one SendInput)."""
        try:
            vk = VK_CODES.get(key.lower())
            if vk is None:
                logger.warning(f"Win32: unknown key '{key}'")
                return False

            scan = self._get_scan_code(vk)
            # Batch keydown + keyup in a single SendInput call (atomic)
            self._send_key_pair(scan, vk)
            return True
        except Exception as e:
            logger.error(f"Win32 press_key('{key}') failed: {e}")
            return False

    def key_down(self, key: str) -> bool:
        try:
            vk = VK_CODES.get(key.lower())
            if vk is None:
                return False

            scan = self._get_scan_code(vk)
            self._send_key_event(scan, vk, KEYEVENTF_SCANCODE)
            return True
        except Exception as e:
            logger.error(f"Win32 key_down('{key}') failed: {e}")
            return False

    def key_up(self, key: str) -> bool:
        try:
            vk = VK_CODES.get(key.lower())
            if vk is None:
                return False

            scan = self._get_scan_code(vk)
            self._send_key_event(scan, vk, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP)
            return True
        except Exception as e:
            logger.error(f"Win32 key_up('{key}') failed: {e}")
            return False

    # -- Internal -------------------------------------------------------------

    def _send_mouse_move(self, x: int, y: int) -> None:
        """Send absolute mouse move via SendInput."""
        abs_x = int(x * 65535 / self._screen_w)
        abs_y = int(y * 65535 / self._screen_h)

        inp = INPUT()
        inp.type = INPUT_MOUSE
        inp.union.mi.dx = abs_x
        inp.union.mi.dy = abs_y
        inp.union.mi.mouseData = 0
        inp.union.mi.dwFlags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE
        inp.union.mi.time = 0
        inp.union.mi.dwExtraInfo = SENDINPUT_EXTRA_INFO  # Direct value!

        ret = self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        if ret != 1:
            logger.debug(f"_send_mouse_move: SendInput returned {ret}")

    def _send_mouse_event(self, flags: int) -> None:
        """Send a mouse button event."""
        inp = INPUT()
        inp.type = INPUT_MOUSE
        inp.union.mi.dx = 0
        inp.union.mi.dy = 0
        inp.union.mi.mouseData = 0
        inp.union.mi.dwFlags = flags
        inp.union.mi.time = 0
        inp.union.mi.dwExtraInfo = SENDINPUT_EXTRA_INFO  # Direct value!

        ret = self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        if ret != 1:
            logger.debug(f"_send_mouse_event: SendInput returned {ret}")

    def _send_key_event(self, scan: int, vk: int, flags: int) -> None:
        """Send a single keyboard event via SendInput."""
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.union.ki.wVk = vk
        inp.union.ki.wScan = scan
        inp.union.ki.dwFlags = flags
        inp.union.ki.time = 0
        inp.union.ki.dwExtraInfo = SENDINPUT_EXTRA_INFO  # Direct value!

        ret = self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        if ret != 1:
            logger.debug(
                f"_send_key_event: SendInput returned {ret} "
                f"(vk=0x{vk:02X}, scan=0x{scan:02X}, flags=0x{flags:04X})"
            )

    def _send_key_pair(self, scan: int, vk: int) -> None:
        """Send keydown + keyup as a single batched SendInput call.

        Batching both events in one call is more atomic and looks more
        like real hardware input to anti-cheat systems.
        """
        inputs = (INPUT * 2)()

        # Keydown
        inputs[0].type = INPUT_KEYBOARD
        inputs[0].union.ki.wVk = vk
        inputs[0].union.ki.wScan = scan
        inputs[0].union.ki.dwFlags = KEYEVENTF_SCANCODE
        inputs[0].union.ki.time = 0
        inputs[0].union.ki.dwExtraInfo = SENDINPUT_EXTRA_INFO

        # Keyup
        inputs[1].type = INPUT_KEYBOARD
        inputs[1].union.ki.wVk = vk
        inputs[1].union.ki.wScan = scan
        inputs[1].union.ki.dwFlags = KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP
        inputs[1].union.ki.time = 0
        inputs[1].union.ki.dwExtraInfo = SENDINPUT_EXTRA_INFO

        ret = self._user32.SendInput(2, ctypes.byref(inputs), ctypes.sizeof(INPUT))
        if ret != 2:
            logger.debug(
                f"_send_key_pair: SendInput returned {ret} (expected 2) "
                f"vk=0x{vk:02X}, scan=0x{scan:02X}"
            )
