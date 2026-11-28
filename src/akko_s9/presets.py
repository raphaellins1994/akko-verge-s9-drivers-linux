"""
Official Akko Verge S9 / Akko Sound Studio presets & user preset manager.

All built-in EQ curves and VoiceMod parameters match the official Akko Sound Studio
Windows presets (Music, Cinema, Delta Force, CS:GO, PUBG, Valorant; Original, Female,
Male, Cartoon, Robot) and Surround Room environments (Cinema, Concert Hall, Arena, Studio).
"""

from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from .protocol import EQ_FREQUENCIES


def _interpolate_to_10_bands(points: list[tuple[float, float]]) -> list[float]:
    """Log-frequency interpolate multi-point GraphicEQ curves onto the 10 standard bands."""
    pts = sorted(points, key=lambda x: x[0])
    out: list[float] = []
    for freq in EQ_FREQUENCIES:
        if freq <= pts[0][0]:
            out.append(round(max(-12.0, min(12.0, pts[0][1])), 1))
            continue
        if freq >= pts[-1][0]:
            out.append(round(max(-12.0, min(12.0, pts[-1][1])), 1))
            continue
        lf = math.log10(freq)
        for i in range(len(pts) - 1):
            f0, g0 = pts[i]
            f1, g1 = pts[i + 1]
            if f0 <= freq <= f1:
                t = (lf - math.log10(f0)) / max(1e-9, math.log10(f1) - math.log10(f0))
                val = g0 + t * (g1 - g0)
                out.append(round(max(-12.0, min(12.0, val)), 1))
                break
    return out


# Exact curves from official Akko Sound Studio preset definitions
_CSGO_RAW = [
    (25, -15.0), (40, -15.0), (63, -14.5), (100, -14.0), (160, -8.0),
    (250, 2.5), (400, 3.5), (630, 5.2), (1000, 6.8), (1600, 7.5),
    (2500, 7.8), (4000, 5.5), (6300, 3.5), (10000, -2.5), (16000, -3.0),
]
_PUBG_RAW = [
    (25, -10.0), (40, -11.5), (63, -12.5), (100, -13.0), (160, -8.5),
    (250, 1.8), (400, 1.2), (630, 4.2), (1000, 3.5), (1600, 6.3),
    (2500, 6.8), (4000, 5.8), (6300, 3.2), (10000, -1.8), (16000, -0.8),
]
_VALORANT_RAW = [
    (25, -5.0), (40, -6.0), (63, -7.5), (100, -9.5), (160, -6.0),
    (250, 1.8), (400, 1.5), (630, 3.2), (1000, 2.8), (1600, 5.8),
    (2500, 5.0), (4000, 4.3), (6300, 2.5), (10000, -1.3), (16000, -0.5),
]


BUILTIN_OUTPUT_PRESETS: list[dict[str, Any]] = [
    {
        "id": "builtin_music",
        "name": "Music",
        "system": True,
        "description": "Balanced flat reference response for music listening",
        "preamp_enabled": False,
        "preamp_db": 0.0,
        "eq_enabled": True,
        "eq_bands": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "filters": [],
    },
    {
        "id": "builtin_cinema",
        "name": "Cinema / Movie",
        "system": True,
        "description": "Enhanced midrange vocals and cinematic atmosphere",
        "preamp_enabled": False,
        "preamp_db": 0.0,
        "eq_enabled": True,
        "eq_bands": [-1.5, -1.0, 1.0, 2.0, 4.0, 2.0, 0.0, -1.0, -1.5, 0.0],
        "filters": [],
    },
    {
        "id": "builtin_delta_force",
        "name": "Delta Force",
        "system": True,
        "description": "Reduced low-end rumble for clear tactical footsteps",
        "preamp_enabled": False,
        "preamp_db": 0.0,
        "eq_enabled": True,
        "eq_bands": [-12.0, -4.0, -12.0, -12.0, -6.0, -1.5, 0.0, -0.5, -0.5, 0.0],
        "filters": [],
    },
    {
        "id": "builtin_csgo",
        "name": "CS:GO / CS2",
        "system": True,
        "description": "Aggressive bass cut with crisp 1k–4k Hz footstep focus",
        "preamp_enabled": False,
        "preamp_db": 0.0,
        "eq_enabled": True,
        "eq_bands": _interpolate_to_10_bands(_CSGO_RAW),
        "filters": [],
    },
    {
        "id": "builtin_pubg",
        "name": "PUBG",
        "system": True,
        "description": "High-presence upper mids for distant footsteps and shots",
        "preamp_enabled": False,
        "preamp_db": 0.0,
        "eq_enabled": True,
        "eq_bands": _interpolate_to_10_bands(_PUBG_RAW),
        "filters": [],
    },
    {
        "id": "builtin_valorant",
        "name": "Valorant",
        "system": True,
        "description": "Clean mid-high boost for directional tactical cues",
        "preamp_enabled": False,
        "preamp_db": 0.0,
        "eq_enabled": True,
        "eq_bands": _interpolate_to_10_bands(_VALORANT_RAW),
        "filters": [],
    },
]


BUILTIN_VOICE_PRESETS: list[dict[str, Any]] = [
    {
        "id": "voice_original",
        "name": "Original",
        "system": True,
        "icon": "audio-input-microphone-symbolic",
        "enabled": False,
        "pitch": 1.0,
        "formant": 1.0,
        "time_scale": 1.0,
        "detector": 1,
        "formant_preserve": True,
        "robot_mode": False,
    },
    {
        "id": "voice_female",
        "name": "Female",
        "system": True,
        "icon": "avatar-default-symbolic",
        "enabled": True,
        "pitch": 1.85,
        "formant": 1.25,
        "time_scale": 1.0,
        "detector": 1,
        "formant_preserve": True,
        "robot_mode": False,
    },
    {
        "id": "voice_male",
        "name": "Male",
        "system": True,
        "icon": "avatar-default-symbolic",
        "enabled": True,
        "pitch": 0.55,
        "formant": 0.75,
        "time_scale": 1.0,
        "detector": 1,
        "formant_preserve": True,
        "robot_mode": False,
    },
    {
        "id": "voice_cartoon",
        "name": "Cartoon",
        "system": True,
        "icon": "face-smile-symbolic",
        "enabled": True,
        "pitch": 2.6,
        "formant": 1.65,
        "time_scale": 1.0,
        "detector": 0,
        "formant_preserve": False,
        "robot_mode": False,
    },
    {
        "id": "voice_robot",
        "name": "Robot",
        "system": True,
        "icon": "computer-symbolic",
        "enabled": True,
        "pitch": 0.7,
        "formant": 0.25,
        "time_scale": 1.0,
        "detector": 0,
        "formant_preserve": False,
        "robot_mode": True,
    },
]


SURROUND_ENVIRONMENTS: list[dict[str, Any]] = [
    {"id": 0, "name": "Studio", "room_size": 0.18, "damping": 0.75, "wet": 0.08, "width": 1.15},
    {"id": 1, "name": "Cinema", "room_size": 0.52, "damping": 0.50, "wet": 0.22, "width": 1.45},
    {"id": 2, "name": "Concert Hall", "room_size": 0.78, "damping": 0.35, "wet": 0.34, "width": 1.65},
    {"id": 3, "name": "Arena", "room_size": 0.92, "damping": 0.22, "wet": 0.42, "width": 1.85},
]


DEFAULT_SURROUND_SPEAKERS: list[dict[str, Any]] = [
    {"id": "FC", "label": "C",  "angle": 0.0,   "radius": 0.80, "gain_db": 0.0},
    {"id": "FR", "label": "FR", "angle": 45.0,  "radius": 0.80, "gain_db": 0.0},
    {"id": "SR", "label": "SR", "angle": 90.0,  "radius": 0.80, "gain_db": 0.0},
    {"id": "RR", "label": "RR", "angle": 135.0, "radius": 0.80, "gain_db": 0.0},
    {"id": "SW", "label": "LFE","angle": 180.0, "radius": 0.80, "gain_db": 0.0},
    {"id": "RL", "label": "RL", "angle": 225.0, "radius": 0.80, "gain_db": 0.0},
    {"id": "SL", "label": "SL", "angle": 270.0, "radius": 0.80, "gain_db": 0.0},
    {"id": "FL", "label": "FL", "angle": 315.0, "radius": 0.80, "gain_db": 0.0},
]


FILTER_TYPES = ["LS", "PK", "HS", "LP", "HP", "BP", "NO"]
FILTER_TYPE_LABELS = {
    "LS": "Low Shelf (LS)",
    "PK": "Peaking EQ (PK)",
    "HS": "High Shelf (HS)",
    "LP": "Low Pass (LP)",
    "HP": "High Pass (HP)",
    "BP": "Band Pass (BP)",
    "NO": "Notch (NO)",
}


class PresetStore:
    """Manages built-in and user-created output and microphone presets."""

    def __init__(self, presets_dir: Path) -> None:
        self.presets_dir = presets_dir
        self.presets_dir.mkdir(parents=True, exist_ok=True)
        self._user_file = self.presets_dir / "user_presets.json"
        self.user_output: list[dict[str, Any]] = []
        self.user_input: list[dict[str, Any]] = []
        self.load()

    def load(self) -> None:
        if not self._user_file.exists():
            return
        try:
            data = json.loads(self._user_file.read_text(encoding="utf-8"))
            self.user_output = data.get("output", [])
            self.user_input = data.get("input", [])
        except (OSError, json.JSONDecodeError):
            self.user_output = []
            self.user_input = []

    def save(self) -> None:
        payload = {"output": self.user_output, "input": self.user_input}
        self._user_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def all_output_presets(self) -> list[dict[str, Any]]:
        return copy.deepcopy(BUILTIN_OUTPUT_PRESETS) + copy.deepcopy(self.user_output)

    def all_input_presets(self) -> list[dict[str, Any]]:
        return copy.deepcopy(BUILTIN_VOICE_PRESETS) + copy.deepcopy(self.user_input)

    def add_output_preset(self, name: str, preset_data: dict[str, Any]) -> tuple[bool, str]:
        name = name.strip()
        if not name:
            return False, "Preset name cannot be empty."
        for p in self.all_output_presets():
            if p["name"].lower() == name.lower():
                return False, f'Preset "{name}" already exists.'
        entry = copy.deepcopy(preset_data)
        entry["id"] = f"user_out_{int(len(self.user_output) + 1)}_{name.lower().replace(' ', '_')}"
        entry["name"] = name
        entry["system"] = False
        self.user_output.append(entry)
        self.save()
        return True, entry["id"]

    def add_input_preset(self, name: str, preset_data: dict[str, Any]) -> tuple[bool, str]:
        name = name.strip()
        if not name:
            return False, "Preset name cannot be empty."
        for p in self.all_input_presets():
            if p["name"].lower() == name.lower():
                return False, f'Preset "{name}" already exists.'
        entry = copy.deepcopy(preset_data)
        entry["id"] = f"user_in_{int(len(self.user_input) + 1)}_{name.lower().replace(' ', '_')}"
        entry["name"] = name
        entry["system"] = False
        self.user_input.append(entry)
        self.save()
        return True, entry["id"]

    def delete_preset(self, preset_id: str, is_input: bool) -> tuple[bool, str]:
        target = self.user_input if is_input else self.user_output
        for idx, p in enumerate(target):
            if p.get("id") == preset_id:
                target.pop(idx)
                self.save()
                return True, "Deleted"
        return False, "Cannot delete built-in system preset."
