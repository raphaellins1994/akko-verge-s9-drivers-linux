"""Reusable Parametric Biquad Filter List GTK4 component."""

from __future__ import annotations

import copy
from typing import Any, Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from ..presets import FILTER_TYPES, FILTER_TYPE_LABELS


class FilterListWidget(Gtk.Box):
    """Editable list of parametric biquad filters (LS, PK, HS, LP, HP, BP, NO)."""

    def __init__(
        self,
        max_filters: int = 8,
        on_change: Optional[Callable[[list[dict[str, Any]]], None]] = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._max_filters = max_filters
        self._on_change = on_change
        self._filters: list[dict[str, Any]] = []
        self._rebuilding = False

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = Gtk.Label(label="Parametric Filters", xalign=0.0)
        title.add_css_class("heading")
        title.set_hexpand(True)
        header.append(title)

        self._count_lbl = Gtk.Label(label=f"0 / {max_filters}")
        self._count_lbl.add_css_class("dim-label")
        header.append(self._count_lbl)

        self._add_btn = Gtk.Button(label="+ Add Filter")
        self._add_btn.add_css_class("suggested-action")
        self._add_btn.connect("clicked", self._on_add_clicked)
        header.append(self._add_btn)
        self.append(header)

        self._list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.append(self._list_box)

        self._empty_lbl = Gtk.Label(
            label='No custom filters configured. Click "+ Add Filter" to add Low/High Shelf, Peaking, Pass, or Notch filters.'
        )
        self._empty_lbl.add_css_class("dim-label")
        self._empty_lbl.set_wrap(True)
        self._empty_lbl.set_margin_top(6)
        self._empty_lbl.set_margin_bottom(6)
        self.append(self._empty_lbl)

    def set_filters(self, filters: list[dict[str, Any]]) -> None:
        self._filters = copy.deepcopy(filters[: self._max_filters])
        self._rebuild_rows()

    def get_filters(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._filters)

    def _emit_change(self) -> None:
        if not self._rebuilding and self._on_change:
            self._on_change(self.get_filters())

    def _on_add_clicked(self, _btn: Gtk.Button) -> None:
        if len(self._filters) >= self._max_filters:
            return
        self._filters.append(
            {
                "enabled": True,
                "filterType": "PK",
                "frequency": 1000.0,
                "gain": 0.0,
                "qValue": 1.0,
            }
        )
        self._rebuild_rows()
        self._emit_change()

    def _rebuild_rows(self) -> None:
        self._rebuilding = True
        try:
            child = self._list_box.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self._list_box.remove(child)
                child = nxt

            count = len(self._filters)
            self._count_lbl.set_text(f"{count} / {self._max_filters}")
            self._add_btn.set_sensitive(count < self._max_filters)
            self._empty_lbl.set_visible(count == 0)

            for idx, flt in enumerate(self._filters):
                self._list_box.append(self._build_filter_card(idx, flt))
        finally:
            self._rebuilding = False

    def _build_filter_card(self, idx: int, flt: dict[str, Any]) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("akko-filter-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

        sw = Gtk.Switch(active=bool(flt.get("enabled", True)))
        sw.set_valign(Gtk.Align.CENTER)

        def on_toggle(s: Gtk.Switch, _pspec: Any) -> None:
            self._filters[idx]["enabled"] = s.get_active()
            self._emit_change()

        sw.connect("notify::active", on_toggle)
        top.append(sw)

        labels = [FILTER_TYPE_LABELS[ft] for ft in FILTER_TYPES]
        dd = Gtk.DropDown.new_from_strings(labels)
        cur_type = flt.get("filterType", "PK")
        dd.set_selected(FILTER_TYPES.index(cur_type) if cur_type in FILTER_TYPES else 1)

        def on_type(d: Gtk.DropDown, _pspec: Any) -> None:
            sel = d.get_selected()
            if 0 <= sel < len(FILTER_TYPES):
                self._filters[idx]["filterType"] = FILTER_TYPES[sel]
                self._emit_change()

        dd.connect("notify::selected", on_type)
        dd.set_hexpand(True)
        top.append(dd)

        del_btn = Gtk.Button(icon_name="user-trash-symbolic")
        del_btn.add_css_class("destructive-action")
        del_btn.add_css_class("flat")
        del_btn.set_tooltip_text("Remove filter")

        def on_del(_b: Gtk.Button) -> None:
            if 0 <= idx < len(self._filters):
                self._filters.pop(idx)
                self._rebuild_rows()
                self._emit_change()

        del_btn.connect("clicked", on_del)
        top.append(del_btn)
        card.append(top)

        # Frequency, Gain, Q sliders in a compact 3-column grid
        grid = Gtk.Grid(column_spacing=12, row_spacing=4)
        grid.set_column_homogeneous(True)

        def make_slider_col(
            col: int,
            title_txt: str,
            lo: float,
            hi: float,
            step: float,
            val: float,
            fmt: str,
            key: str,
        ) -> None:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            lbl = Gtk.Label(label=title_txt, xalign=0.0)
            lbl.add_css_class("caption")
            lbl.add_css_class("dim-label")
            lbl.set_hexpand(True)
            val_lbl = Gtk.Label(label=fmt.format(val), xalign=1.0)
            val_lbl.add_css_class("caption")
            row.append(lbl)
            row.append(val_lbl)
            box.append(row)

            sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
            sc.set_value(val)
            sc.set_draw_value(False)

            def on_val(s: Gtk.Scale) -> None:
                v = round(s.get_value(), 2)
                val_lbl.set_text(fmt.format(v))
                self._filters[idx][key] = v
                self._emit_change()

            sc.connect("value-changed", on_val)
            box.append(sc)
            grid.attach(box, col, 0, 1, 1)

        make_slider_col(0, "Frequency", 20.0, 20000.0, 10.0, float(flt.get("frequency", 1000.0)), "{:.0f} Hz", "frequency")
        make_slider_col(1, "Gain", -20.0, 20.0, 0.5, float(flt.get("gain", 0.0)), "{:+.1f} dB", "gain")
        make_slider_col(2, "Q Value", 0.1, 10.0, 0.1, float(flt.get("qValue", 1.0)), "{:.1f}", "qValue")

        card.append(grid)
        return card
