"""Input provider using an Arduino Leonardo/Micro as a USB HID device.

The Arduino acts as a real physical keyboard/mouse at the hardware level.
No software anti-cheat can detect or block it because the OS sees it as
genuine hardware input.

Requires:
    - Arduino Leonardo or Micro (ATmega32U4, supports USB HID)
    - Firmware uploaded to the Arduino (see config/arduino_firmware.ino)
    - pyserial: pip install pyserial

Protocol (text-based over serial, 115200 baud):
    M <x> <y>           - Move mouse to absolute screen coords
    CLICK <button>      - Click left/right mouse button
    KD <key>            - Key down (hold)
    KU <key>            - Key up (release)
    KP <key>            - Press and release key
    PING                - Check connection (responds "PONG")
"""
import time
from typing import Optional

from src.input.input_provider import InputProvider
from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)
config = ConfigManager()


class ArduinoInputProvider(InputProvider):
    """Input via Arduino Leonardo USB HID emulation."""

    def __init__(self) -> None:
        self._serial = None
        self._port: str = ""
        self._screen_w: int = 1920
        self._screen_h: int = 1080

    def name(self) -> str:
        return "Arduino USB HID"

    def is_available(self) -> bool:
        """Find and connect to the Arduino on a serial port."""
        try:
            import serial
            import serial.tools.list_ports

            self._port = config.get("input.arduino_port", "auto")

            if self._port == "auto":
                # Auto-detect: look for Arduino Leonardo/Micro
                ports = serial.tools.list_ports.comports()
                for port in ports:
                    # Arduino Leonardo/Micro VID:PID = 2341:8036 or 2341:0036
                    # or 2A03:8036, or description contains "Arduino"
                    desc = (port.description or "").lower()
                    hwid = (port.hwid or "").lower()
                    if ("arduino" in desc or "arduino" in hwid
                            or "2341" in hwid or "2a03" in hwid):
                        self._port = port.device
                        logger.info(f"Auto-detected Arduino at {self._port}")
                        break
                else:
                    # Fallback: check common port names
                    for port in ports:
                        if "com" in port.device.lower():
                            # Try to ping
                            pass

            if self._port == "auto":
                logger.debug("No Arduino found (auto-detect)")
                return False

            self._serial = serial.Serial(self._port, 115200, timeout=0.5)
            time.sleep(1.5)  # Arduino resets on serial connect

            # Ping test
            self._serial.write(b"PING\n")
            self._serial.flush()
            time.sleep(0.1)
            if self._serial.in_waiting:
                resp = self._serial.readline().decode().strip()
                if resp == "PONG":
                    logger.info(f"Arduino connected at {self._port}")
                    return True

            logger.warning(f"Arduino at {self._port} not responding to PING")
            self._serial.close()
            self._serial = None
            return False

        except ImportError:
            logger.debug("pyserial not installed. Run: pip install pyserial")
            return False
        except Exception as e:
            logger.debug(f"Arduino not available: {e}")
            self._serial = None
            return False

    def _send(self, cmd: str) -> None:
        """Send a command to the Arduino."""
        if self._serial is None:
            return
        try:
            self._serial.write((cmd + "\n").encode())
            self._serial.flush()
        except Exception as e:
            logger.error(f"Arduino send failed: {e}")

    # -- Mouse --------------------------------------------------------------

    def click(self, x: Optional[int] = None, y: Optional[int] = None,
              button: str = "left") -> bool:
        if self._serial is None:
            return False
        try:
            if x is not None and y is not None:
                self._send(f"M {x} {y}")
                time.sleep(0.02)
                self._send(f"CLICK {button}")
            else:
                self._send(f"MCLICK {button}")
            time.sleep(0.05)
            return True
        except Exception as e:
            logger.error(f"Arduino click failed: {e}")
            return False

    def move_to(self, x: int, y: int) -> bool:
        if self._serial is None:
            return False
        try:
            self._send(f"M {x} {y}")
            return True
        except Exception as e:
            logger.error(f"Arduino move_to failed: {e}")
            return False

    # -- Keyboard -----------------------------------------------------------

    def press_key(self, key: str) -> bool:
        if self._serial is None:
            return False
        try:
            self._send(f"KP {key}")
            time.sleep(0.05)
            return True
        except Exception as e:
            logger.error(f"Arduino press_key failed: {e}")
            return False

    def key_down(self, key: str) -> bool:
        if self._serial is None:
            return False
        try:
            self._send(f"KD {key}")
            return True
        except Exception as e:
            logger.error(f"Arduino key_down failed: {e}")
            return False

    def key_up(self, key: str) -> bool:
        if self._serial is None:
            return False
        try:
            self._send(f"KU {key}")
            return True
        except Exception as e:
            logger.error(f"Arduino key_up failed: {e}")
            return False
