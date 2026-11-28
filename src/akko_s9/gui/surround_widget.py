"""
Interactive 7.1 Virtual Surround Soundstage visualizer & speaker positioning widget.

Features:
- Animated concentric acoustic pulse rings when 7.1 Surround is active
- Central listener/headset marker
- 8 draggable virtual speaker nodes (C, FR, SR, RR, LFE, RL, SL, FL)
- Visualizes angle & distance around the listener
"""

from __future__ import annotations

import copy
import math
from typing import Any, Callable, Optional

import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

from ..presets import DEFAULT_SURROUND_SPEAKERS


class SurroundStageWidget(Gtk.DrawingArea):
    """Interactive 360-degree 7.1 surround soundstage canvas."""

    def __init__(
        self,
        on_speakers_changed: Optional[Callable[[list[dict[str, Any]]], None]] = None,
    ) -> None:
        super().__init__()
        self._on_change = on_speakers_changed
        self._speakers: list[dict[str, Any]] = copy.deepcopy(DEFAULT_SURROUND_SPEAKERS)
        self._active: bool = False
        self._pulse: float = 0.0
        self._drag_idx: int = -1
        self._hover_idx: int = -1
        self._drag_start_x = 0.0
        self._drag_start_y = 0.0

        self.set_size_request(340, 310)
        self.set_hexpand(True)
        self.set_vexpand(False)
        self.set_draw_func(self._on_draw)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.add_controller(motion)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

        self._timer_id = GLib.timeout_add(45, self._tick_animation)

    def _tick_animation(self) -> bool:
        if self._active and self.get_mapped():
            self._pulse = (self._pulse + 0.028) % 1.0
            self.queue_draw()
        return True

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self.queue_draw()

    def set_speakers(self, speakers: list[dict[str, Any]]) -> None:
        if speakers and len(speakers) == 8:
            self._speakers = copy.deepcopy(speakers)
            self.queue_draw()

    def get_speakers(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._speakers)

    def _center_and_radius(self) -> tuple[float, float, float]:
        w = float(self.get_width())
        h = float(self.get_height())
        return w / 2.0, h / 2.0, max(40.0, min(w, h) * 0.38)

    def _speaker_xy(self, spk: dict[str, Any]) -> tuple[float, float]:
        cx, cy, base_r = self._center_and_radius()
        rad = math.radians(float(spk.get("angle", 0.0)) - 90.0)
        r = base_r * max(0.32, min(1.05, float(spk.get("radius", 0.8))))
        return cx + r * math.cos(rad), cy + r * math.sin(rad)

    def _hit_speaker(self, x: float, y: float) -> int:
        for i, spk in enumerate(self._speakers):
            sx, sy = self._speaker_xy(spk)
            if math.hypot(x - sx, y - sy) <= 20.0:
                return i
        return -1

    def _on_motion(self, _ctrl: Gtk.EventControllerMotion, x: float, y: float) -> None:
        if self._drag_idx >= 0:
            return
        idx = self._hit_speaker(x, y)
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.queue_draw()

    def _on_leave(self, _ctrl: Gtk.EventControllerMotion) -> None:
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.queue_draw()

    def _on_drag_begin(self, _gest: Gtk.GestureDrag, x: float, y: float) -> None:
        self._drag_start_x = x
        self._drag_start_y = y
        self._drag_idx = self._hit_speaker(x, y)

    def _on_drag_update(self, _gest: Gtk.GestureDrag, dx: float, dy: float) -> None:
        if self._drag_idx < 0:
            return
        cx, cy, base_r = self._center_and_radius()
        nx = self._drag_start_x + dx
        ny = self._drag_start_y + dy
        vx, vy = nx - cx, ny - cy
        dist = math.hypot(vx, vy)
        norm_r = max(0.35, min(1.0, dist / max(1.0, base_r)))
        angle_deg = (math.degrees(math.atan2(vy, vx)) + 90.0) % 360.0
        self._speakers[self._drag_idx]["radius"] = round(norm_r, 3)
        self._speakers[self._drag_idx]["angle"] = round(angle_deg, 1)
        self.queue_draw()
        if self._on_change:
            self._on_change(self.get_speakers())

    def _on_drag_end(self, _gest: Gtk.GestureDrag, _dx: float, _dy: float) -> None:
        self._drag_idx = -1
        self.queue_draw()

    def _on_draw(self, _area: Gtk.DrawingArea, cr: cairo.Context, w: int, h: int) -> None:
        cx, cy, base_r = self._center_and_radius()

        # Background card
        r = 12.0
        cr.new_sub_path()
        cr.arc(w - r, r, r, -math.pi / 2, 0)
        cr.arc(w - r, h - r, r, 0, math.pi / 2)
        cr.arc(r, h - r, r, math.pi / 2, math.pi)
        cr.arc(r, r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()
        cr.set_source_rgba(0.11, 0.11, 0.14, 0.85)
        cr.fill_preserve()
        cr.set_source_rgba(0.45, 0.35, 0.75, 0.25)
        cr.set_line_width(1.0)
        cr.stroke()

        ar, ag, ab = (0.54, 0.36, 0.96) if self._active else (0.48, 0.48, 0.56)

        # Animated pulse rings when active
        if self._active:
            for k in range(3):
                phase = (self._pulse + k / 3.0) % 1.0
                pr = base_r * (0.25 + phase * 0.95)
                alpha = (1.0 - phase) * 0.38
                cr.arc(cx, cy, pr, 0, 2 * math.pi)
                cr.set_source_rgba(ar, ag, ab, alpha)
                cr.set_line_width(2.0)
                cr.stroke()

        # Reference rings
        for mult in (0.45, 0.75, 1.0):
            cr.arc(cx, cy, base_r * mult, 0, 2 * math.pi)
            cr.set_source_rgba(0.65, 0.65, 0.75, 0.15 if mult < 1.0 else 0.28)
            cr.set_line_width(1.0)
            cr.stroke()

        # Crosshair lines
        cr.set_source_rgba(0.65, 0.65, 0.75, 0.10)
        cr.move_to(cx - base_r, cy)
        cr.line_to(cx + base_r, cy)
        cr.move_to(cx, cy - base_r)
        cr.line_to(cx, cy + base_r)
        cr.stroke()

        # Central listener / headset badge
        cr.arc(cx, cy, 24.0, 0, 2 * math.pi)
        cr.set_source_rgba(ar, ag, ab, 0.22 if self._active else 0.12)
        cr.fill_preserve()
        cr.set_source_rgba(ar, ag, ab, 0.9)
        cr.set_line_width(2.0)
        cr.stroke()

        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(11.0)
        txt = "7.1" if self._active else "2.0"
        ext = cr.text_extents(txt)
        cr.set_source_rgba(0.95, 0.95, 1.0, 1.0)
        cr.move_to(cx - ext.width / 2, cy + ext.height / 2)
        cr.show_text(txt)

        # Draw 8 virtual speaker nodes
        for i, spk in enumerate(self._speakers):
            sx, sy = self._speaker_xy(spk)
            is_sel = i == self._drag_idx or i == self._hover_idx

            # Connecting spoke
            cr.move_to(cx, cy)
            cr.line_to(sx, sy)
            cr.set_source_rgba(ar, ag, ab, 0.30 if is_sel else 0.14)
            cr.set_line_width(1.4 if is_sel else 1.0)
            cr.stroke()

            node_r = 16.0 if is_sel else 13.5
            if self._active or is_sel:
                cr.arc(sx, sy, node_r + 4.0, 0, 2 * math.pi)
                cr.set_source_rgba(ar, ag, ab, 0.20)
                cr.fill()

            cr.arc(sx, sy, node_r, 0, 2 * math.pi)
            cr.set_source_rgba(ar, ag, ab, 0.92 if self._active else 0.45)
            cr.fill_preserve()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.7 if is_sel else 0.25)
            cr.set_line_width(1.5)
            cr.stroke()

            label = str(spk.get("label", ""))
            cr.set_font_size(9.5)
            ext = cr.text_extents(label)
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.96)
            cr.move_to(sx - ext.width / 2, sy + ext.height / 2)
            cr.show_text(label)

        # Bottom status pill
        status = "7.1 Spatial Active — Drag speakers to customize" if self._active else "Stereo Mode — Enable 7.1 Surround above"
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(10.5)
        ext = cr.text_extents(status)
        cr.set_source_rgba(0.75, 0.75, 0.85, 0.8)
        cr.move_to(cx - ext.width / 2, h - 10)
        cr.show_text(status)
