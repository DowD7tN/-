"""Configuration management for the auto-fishing bot.

Handles loading, saving, validating, and accessing settings.json.
Thread-safe via threading.Lock.
"""
import json
import os
import threading
from copy import deepcopy
from typing import Any, Dict, Optional


class ConfigManager:
    """Singleton configuration manager with validation and thread-safe access."""

    _instance: Optional["ConfigManager"] = None
    _lock: threading.Lock = threading.Lock()

    def __new__(cls) -> "ConfigManager":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        self._data: Dict[str, Any] = {}
        self._config_path: str = ""
        self._template_dir: str = ""
        self._access_lock = threading.Lock()

    def load(self, config_path: str) -> bool:
        """Load configuration from a JSON file.

        Args:
            config_path: Absolute or relative path to settings.json.

        Returns:
            True if loaded successfully, False otherwise.
        """
        self._config_path = os.path.abspath(config_path)
        base_dir = os.path.dirname(self._config_path)
        self._template_dir = os.path.join(base_dir, "templates")

        try:
            with open(self._config_path, "r", encoding="utf-8") as f:
                content = f.read()
            # Strip JSON comments (// and /* */ style)
            content = self._strip_comments(content)
            self._data = json.loads(content)
            self._validate()
            return True
        except FileNotFoundError:
            print(f"[ConfigManager] Config file not found: {self._config_path}")
            return False
        except json.JSONDecodeError as e:
            print(f"[ConfigManager] Invalid JSON in config: {e}")
            return False
        except Exception as e:
            print(f"[ConfigManager] Failed to load config: {e}")
            return False

    def save(self) -> bool:
        """Save current configuration back to the original file.

        Returns:
            True if saved successfully.
        """
        if not self._config_path:
            print("[ConfigManager] No config path set; cannot save.")
            return False
        try:
            with self._access_lock:
                data = deepcopy(self._data)
            with open(self._config_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4, ensure_ascii=False)
            return True
        except Exception as e:
            print(f"[ConfigManager] Failed to save config: {e}")
            return False

    def get(self, key_path: str, default: Any = None) -> Any:
        """Get a config value by dot-separated key path.

        Example: config.get("detection.qte_confidence", 0.80)
        """
        with self._access_lock:
            keys = key_path.split(".")
            value = self._data
            for k in keys:
                if isinstance(value, dict) and k in value:
                    value = value[k]
                else:
                    return default
            return value

    def set(self, key_path: str, value: Any) -> None:
        """Set a config value by dot-separated key path."""
        with self._access_lock:
            keys = key_path.split(".")
            target = self._data
            for k in keys[:-1]:
                if k not in target:
                    target[k] = {}
                target = target[k]
            target[keys[-1]] = value

    def get_roi(self, roi_name: str) -> Dict[str, int]:
        """Get a named ROI as a dict with x, y, width, height."""
        return self.get(f"rois.{roi_name}", {"x": 0, "y": 0, "width": 100, "height": 100})

    def get_template_path(self, template_name: str) -> str:
        """Get the absolute path to a template image file."""
        return os.path.join(self._template_dir, template_name)

    def get_all_data(self) -> Dict[str, Any]:
        """Return a deep copy of all configuration data (thread-safe)."""
        with self._access_lock:
            return deepcopy(self._data)

    # ---- Private helpers ---------------------------------------------------

    @staticmethod
    def _strip_comments(content: str) -> str:
        """Naively strip // and /* */ style comments from JSON content."""
        lines = []
        in_block = False
        for line in content.split("\n"):
            if in_block:
                end = line.find("*/")
                if end != -1:
                    line = line[end + 2:]
                    in_block = False
                else:
                    continue
            # Remove /* ... */ on the same line
            start = line.find("/*")
            while start != -1:
                end = line.find("*/", start + 2)
                if end != -1:
                    line = line[:start] + line[end + 2:]
                    start = line.find("/*")
                else:
                    line = line[:start]
                    in_block = True
                    break
            # Remove // comments
            comment = line.find("//")
            if comment != -1:
                line = line[:comment]
            if line.strip():
                lines.append(line)
        return "\n".join(lines)

    def _validate(self) -> None:
        """Validate required fields and set defaults for missing optional fields."""
        # Ensure top-level sections exist
        defaults = {
            "game_window": {"title_keyword": "", "use_window_capture": False},
            "rois": {
                "fishing_button_area": {"x": 1116, "y": 600, "width": 133, "height": 97},
                "slider_area": {"x": 401, "y": 39, "width": 481, "height": 24},
                "settlement_area": {"x": 566, "y": 642, "width": 150, "height": 23},
                "escape_area": {"x": 590, "y": 349, "width": 99, "height": 22},
            },
            "timing": {
                "cast_delay": 0.5,
                "blue_wait_timeout": 30.0,
                "afk_wait_delay": 15.0,
                "cooldown_delay": 2.0,
                "detection_interval": 0.05,
                "retry_delay": 3.0,
                "button_click_delay": 0.3,
                "slider_timeout": 30.0,
                "slider_start_grace_period": 5.0,
                "slider_game_end_confirm_frames": 5,
                "slider_result_dismiss_delay": 0.8,
                "settlement_wait_timeout": 15.0,
                "settlement_dismiss_retries": 5,
                "ensure_fish_game_retries": 10,
            },
            "keys": {},
            "detection": {
                "button_blue_bgr_low": [100, 215, 250],
                "button_blue_bgr_high": [115, 230, 255],
                "button_blue_min_pixels": 40,
                "button_blue_confirm_frames": 3,
                "slider_dead_zone": 10,
                "slider_periodic_f_key": True,
                "slider_periodic_f_interval": 10,
            },
            "template": {
                "enabled": True,
                "template_dir": "./config/templates",
                "slider_threshold": 0.65,
            },
            "input": {
                "method": "auto",
                "methods": ["postmessage", "win32api", "legacy", "pydirectinput", "pyautogui"],
            },
            "bot": {
                "max_consecutive_failures": 5,
                "max_retries_per_state": 3,
                "auto_start_on_launch": False,
                "slider_mode": "active",
                "bite_detect_mode": "timer",
                "bite_timer_seconds": 10.0,
            },
            "debug": {
                "enabled": False,
                "overlay_enabled": False,
                "save_screenshots": False,
                "screenshot_dir": "./debug_screenshots",
                "log_level": "INFO",
                "log_to_file": True,
                "log_dir": "./logs",
            },
        }

        for section, section_defaults in defaults.items():
            if section not in self._data:
                self._data[section] = {}
            if isinstance(section_defaults, dict):
                for key, value in section_defaults.items():
                    if key not in self._data[section]:
                        self._data[section][key] = value
