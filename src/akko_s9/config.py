"""Persistent XDG configuration and Linux autostart management."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

from . import APP_ID, APP_NAME
from .presets import DEFAULT_SURROUND_SPEAKERS


def get_config_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    cfg = base / "akko-verge-s9"
    cfg.mkdir(parents=True, exist_ok=True)
    return cfg


def default_config() -> dict[str, Any]:
    return {
        "output": {
            "dsp_enabled": True,
            "sync_hardware_eq": True,
            "preamp_enabled": False,
            "preamp_db": 0.0,
            "eq_enabled": True,
            "eq_bands": [0.0] * 10,
            "filters": [],
            "active_preset": "builtin_music",
        },
        "surround": {
            "virtual_enabled": False,
            "environment": 1,  # Cinema
            "intensity": 70.0,
            "balance": 0.0,  # -100..+100
            "speakers": copy.deepcopy(DEFAULT_SURROUND_SPEAKERS),
        },
        "input": {
            "dsp_enabled": False,
            "preamp_enabled": False,
            "preamp_db": 0.0,
            "denoise_enabled": False,
            "noise_gate_enabled": False,
            "noise_gate_threshold_db": -40.0,
            "filters": [],
            "voice_mod": {
                "enabled": False,
                "active_preset": "voice_original",
                "pitch": 1.0,
                "formant": 1.0,
                "time_scale": 1.0,
                "detector": 1,
                "formant_preserve": True,
                "robot_mode": False,
            },
            "monitor_enabled": False,
            "monitor_volume": 0.65,
        },
        "hardware": {
            "sleep_minutes": 30,
            "mode_7_1": False,
            "sound_effect_mode": 0,
            "color_variant": "purple",  # black, purple, red
        },
        "app": {
            "start_with_system": False,
            "minimize_to_tray": True,
            "disable_eq_on_exit": False,
            "auto_route_default_sink": True,
            "theme": "dark",  # dark, light, system
        },
    }


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = copy.deepcopy(v)
    return merged


class ConfigManager:
    def __init__(self) -> None:
        self.config_dir = get_config_dir()
        self.config_file = self.config_dir / "config.json"
        self.data: dict[str, Any] = default_config()
        self.load()

    def load(self) -> None:
        if not self.config_file.exists():
            self.save()
            return
        try:
            loaded = json.loads(self.config_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.data = _deep_merge(default_config(), loaded)
        except (OSError, json.JSONDecodeError):
            self.data = default_config()

    def save(self) -> None:
        try:
            self.config_file.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        except OSError:
            pass

    def reset_output(self) -> None:
        self.data["output"] = default_config()["output"]
        self.save()

    def reset_input(self) -> None:
        self.data["input"] = default_config()["input"]
        self.save()

    def reset_surround(self) -> None:
        self.data["surround"] = default_config()["surround"]
        self.save()


def set_autostart(enabled: bool) -> bool:
    """Create or remove the XDG autostart .desktop entry."""
    autostart_dir = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart"
    entry = autostart_dir / f"{APP_ID}.desktop"
    try:
        if enabled:
            autostart_dir.mkdir(parents=True, exist_ok=True)
            in_flatpak = Path("/.flatpak-info").exists()
            exec_cmd = f"flatpak run {APP_ID} --minimized" if in_flatpak else "akko-verge-s9 --minimized"
            entry.write_text(
                f"[Desktop Entry]\n"
                f"Type=Application\n"
                f"Name={APP_NAME}\n"
                f"Comment=Akko Verge S9 Headset Control & Audio DSP\n"
                f"Exec={exec_cmd}\n"
                f"Icon={APP_ID}\n"
                f"Terminal=false\n"
                f"X-GNOME-Autostart-enabled=true\n",
                encoding="utf-8",
            )
        else:
            if entry.exists():
                entry.unlink()
        return True
    except OSError:
        return False
