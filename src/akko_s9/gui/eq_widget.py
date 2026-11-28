"""
Interactive 10-band Graphic Equalizer Cairo widget (GTK4).

Matches the Akko Sound Studio interactive curve UX:
- Logarithmic frequency axis (31 Hz .. 16 kHz)
- Gain range -12 dB .. +12 dB with 3 dB gridlines
- Smooth Catmull-Rom / cubic spline curve with purple gradient fill
- Click & drag any control point (or click anywhere along the curve)
- Double-click a point to reset that band to 0.0 dB
"""

from __future__ import annotations

import math
from typing import Callable, Optional

import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from ..protocol import EQ_FREQUENCIES


class GraphicEQWidget(Gtk.DrawingArea):
    """Interactive 10-band Graphic Equalizer curve widget."""

    MIN_GAIN = -12.0
    MAX_GAIN = 12.0

    def __init__(self, on_change: Optional[Callable[[list[float]], None]] = None) -> None:
        super().__init__()
        self._on_change = on_change
        self._bands: list[float] = [0.0] * 10
        self._enabled: bool = True
        self._hover_idx: int = -1
        self._drag_idx: int = -1

        self.set_size_request(520, 240)
        self.set_hexpand(True)
        self.set_vexpand(False)
        self.set_draw_func(self._on_draw)

        # Pointer motion for hover highlight
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.add_controller(motion)

        # Drag gesture for smooth band adjustment
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

        # Double-click resets a band to 0 dB
        click = Gtk.GestureClick()
        click.connect("pressed", self._on_pressed)
        self.add_controller(click)

        self._drag_start_x = 0.0
        self._drag_start_y = 0.0

    def set_bands(self, bands: list[float], notify: bool = False) -> None:
        self._bands = [
            round(max(self.MIN_GAIN, min(self.MAX_GAIN, float(bands[i]))), 1)
            if i < len(bands)
            else 0.0
            for i in range(10)
        ]
        self.queue_draw()
        if notify and self._on_change:
            self._on_change(list(self._bands))

    def get_bands(self) -> list[float]:
        return list(self._bands)

    def set_eq_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.queue_draw()

    def _plot_rect(self) -> tuple[float, float, float, float]:
        w = float(self.get_width())
        h = float(self.get_height())
        pad_l, pad_r, pad_t, pad_b = 48.0, 22.0, 26.0, 34.0
        return pad_l, pad_t, max(10.0, w - pad_l - pad_r), max(10.0, h - pad_t - pad_b)

    def _freq_to_x(self, freq: float) -> float:
        x0, _, pw, _ = self._plot_rect()
        lmin = math.log10(EQ_FREQUENCIES[0])
        lmax = math.log10(EQ_FREQUENCIES[-1])
        t = (math.log10(freq) - lmin) / (lmax - lmin)
        return x0 + t * pw

    def _gain_to_y(self, gain: float) -> float:
        _, y0, _, ph = self._plot_rect()
        t = (self.MAX_GAIN - gain) / (self.MAX_GAIN - self.MIN_GAIN)
        return y0 + t * ph

    def _y_to_gain(self, y: float) -> float:
        _, y0, _, ph = self._plot_rect()
        t = max(0.0, min(1.0, (y - y0) / ph))
        val = self.MAX_GAIN - t * (self.MAX_GAIN - self.MIN_GAIN)
        return round(val * 2.0) / 2.0  # 0.5 dB steps

    def _nearest_band(self, x: float, y: float) -> int:
        best_i = -1
        best_d = 1e9
        for i, f in enumerate(EQ_FREQUENCIES):
            px = self._freq_to_x(f)
            py = self._gain_to_y(self._bands[i])
            d = math.hypot(x - px, y - py)
            if d < best_d:
                best_d = d
                best_i = i
        if best_d <= 32.0:
            return best_i
        # Fallback: nearest by X coordinate inside plot area
        best_i = min(range(len(EQ_FREQUENCIES)), key=lambda i: abs(x - self._freq_to_x(EQ_FREQUENCIES[i])))
        return best_i

    def _on_motion(self, _ctrl: Gtk.EventControllerMotion, x: float, y: float) -> None:
        if self._drag_idx >= 0:
            return
        idx = -1
        for i, f in enumerate(EQ_FREQUENCIES):
            if math.hypot(x - self._freq_to_x(f), y - self._gain_to_y(self._bands[i])) <= 20.0:
                idx = i
                break
        if idx != self._hover_idx:
            self._hover_idx = idx
            self.queue_draw()

    def _on_leave(self, _ctrl: Gtk.EventControllerMotion) -> None:
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.queue_draw()

    def _on_pressed(self, _gest: Gtk.GestureClick, n_press: int, x: float, y: float) -> None:
        if n_press == 2 and self._enabled:
            idx = self._nearest_band(x, y)
            if 0 <= idx < 10:
                self._bands[idx] = 0.0
                self.queue_draw()
                if self._on_change:
                    self._on_change(list(self._bands))

    def _on_drag_begin(self, _gest: Gtk.GestureDrag, x: float, y: float) -> None:
        if not self._enabled:
            return
        self._drag_start_x = x
        self._drag_start_y = y
        self._drag_idx = self._nearest_band(x, y)
        if 0 <= self._drag_idx < 10:
            self._bands[self._drag_idx] = self._y_to_gain(y)
            self.queue_draw()
            if self._on_change:
                self._on_change(list(self._bands))

    def _on_drag_update(self, _gest: Gtk.GestureDrag, dx: float, dy: float) -> None:
        if not self._enabled or self._drag_idx < 0:
            return
        y = self._drag_start_y + dy
        new_val = self._y_to_gain(y)
        if abs(new_val - self._bands[self._drag_idx]) >= 0.1:
            self._bands[self._drag_idx] = new_val
            self.queue_draw()
            if self._on_change:
                self._on_change(list(self._bands))

    def _on_drag_end(self, _gest: Gtk.GestureDrag, _dx: float, _dy: float) -> None:
        self._drag_idx = -1
        self.queue_draw()

    def _on_draw(self, _area: Gtk.DrawingArea, cr: cairo.Context, w: int, h: int) -> None:
        x0, y0, pw, ph = self._plot_rect()

        # Rounded card background
        r = 10.0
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

        # Horizontal dB gridlines
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(10.5)
        for g in (-12, -6, 0, 6, 12):
            gy = self._gain_to_y(g)
            if g == 0:
                cr.set_source_rgba(0.75, 0.75, 0.85, 0.35)
                cr.set_line_width(1.2)
            else:
                cr.set_source_rgba(0.6, 0.6, 0.7, 0.14)
                cr.set_line_width(1.0)
            cr.move_to(x0, gy)
            cr.line_to(x0 + pw, gy)
            cr.stroke()

            label = f"{g:+d}dB" if g != 0 else "0dB"
            cr.set_source_rgba(0.72, 0.72, 0.80, 0.85)
            ext = cr.text_extents(label)
            cr.move_to(x0 - ext.width - 8, gy + ext.height / 2)
            cr.show_text(label)

        # Vertical frequency lines + labels
        pts = []
        for i, freq in enumerate(EQ_FREQUENCIES):
            fx = self._freq_to_x(freq)
            fy = self._gain_to_y(self._bands[i])
            pts.append((fx, fy))
            cr.set_source_rgba(0.6, 0.6, 0.7, 0.10)
            cr.set_line_width(1.0)
            cr.move_to(fx, y0)
            cr.line_to(fx, y0 + ph)
            cr.stroke()

            flabel = f"{freq // 1000}k" if freq >= 1000 else str(freq)
            cr.set_source_rgba(0.72, 0.72, 0.80, 0.85)
            ext = cr.text_extents(flabel)
            cr.move_to(fx - ext.width / 2, y0 + ph + 18)
            cr.show_text(flabel)

        # Accent color (Akko Purple or muted grey when disabled)
        if self._enabled:
            ar, ag, ab = 0.54, 0.36, 0.96  # Vibrant Akko Purple
        else:
            ar, ag, ab = 0.48, 0.48, 0.54

        # Build smooth cubic spline path through all 10 bands
        zero_y = self._gain_to_y(0.0)

        def trace_curve() -> None:
            cr.move_to(pts[0][0], pts[0][1])
            for i in range(len(pts) - 1):
                p0 = pts[max(0, i - 1)]
                p1 = pts[i]
                p2 = pts[i + 1]
                p3 = pts[min(len(pts) - 1, i + 2)]
                c1x = p1[0] + (p2[0] - p0[0]) / 6.0
                c1y = max(y0, min(y0 + ph, p1[1] + (p2[1] - p0[1]) / 6.0))
                c2x = p2[0] - (p3[0] - p1[0]) / 6.0
                c2y = max(y0, min(y0 + ph, p2[1] - (p3[1] - p1[1]) / 6.0))
                cr.curve_to(c1x, c1y, c2x, c2y, p2[0], p2[1])

        # Gradient fill to 0 dB line
        trace_curve()
        cr.line_to(pts[-1][0], zero_y)
        cr.line_to(pts[0][0], zero_y)
        cr.close_path()
        grad = cairo.LinearGradient(0, y0, 0, y0 + ph)
        grad.add_color_stop_rgba(0.0, ar, ag, ab, 0.32 if self._enabled else 0.12)
        grad.add_color_stop_rgba(0.5, ar, ag, ab, 0.10 if self._enabled else 0.04)
        grad.add_color_stop_rgba(1.0, ar, ag, ab, 0.28 if self._enabled else 0.10)
        cr.set_source(grad)
        cr.fill()

        # Glowing main stroke
        trace_curve()
        cr.set_source_rgba(ar, ag, ab, 0.95)
        cr.set_line_width(2.6)
        cr.stroke()

        # Draw control points & active gain tooltip
        for i, (px, py) in enumerate(pts):
            is_drag = i == self._drag_idx
            is_hover = i == self._hover_idx
            radius = 8.0 if is_drag else (7.0 if is_hover else 5.5)

            if is_drag or is_hover:
                cr.arc(px, py, radius + 5.0, 0, 2 * math.pi)
                cr.set_source_rgba(ar, ag, ab, 0.25)
                cr.fill()

            cr.arc(px, py, radius, 0, 2 * math.pi)
            cr.set_source_rgba(ar, ag, ab, 1.0)
            cr.fill()

            cr.arc(px, py, 2.4, 0, 2 * math.pi)
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.95)
            cr.fill()

            # Show gain pill on hover, drag, or non-zero band
            gain = self._bands[i]
            if is_drag or is_hover:
                badge = f"{gain:+.1f} dB"
                cr.set_font_size(10.5)
                ext = cr.text_extents(badge)
                bw = ext.width + 10
                bh = 18
                bx = max(x0, min(x0 + pw - bw, px - bw / 2))
                by = max(4.0, py - radius - bh - 6)
                cr.rectangle(bx, by, bw, bh)
                cr.set_source_rgba(0.16, 0.14, 0.24, 0.95)
                cr.fill_preserve()
                cr.set_source_rgba(ar, ag, ab, 0.85)
                cr.set_line_width(1.0)
                cr.stroke()
                cr.set_source_rgba(0.96, 0.96, 1.0, 1.0)
                cr.move_to(bx + 5, by + 13)
                cr.show_text(badge)
