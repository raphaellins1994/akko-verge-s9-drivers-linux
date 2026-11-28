"""Main GTK4 + Libadwaita window for Akko Verge S9 Studio."""

from __future__ import annotations

import copy
import threading
from typing import Any, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import APP_ID, APP_NAME, __version__
from ..audio_dsp import AudioDSPEngine
from ..config import ConfigManager, set_autostart
from ..hid_driver import AkkoHeadsetDriver, HeadsetStatus
from ..presets import (
    DEFAULT_SURROUND_SPEAKERS,
    SURROUND_ENVIRONMENTS,
    PresetStore,
)
from ..protocol import SLEEP_OPTIONS_MINUTES
from .eq_widget import GraphicEQWidget
from .filter_list import FilterListWidget
from .style import APP_CSS
from .surround_widget import SurroundStageWidget

UDEV_ONE_LINER = (
    'printf \'KERNEL=="hidraw*", ATTRS{idVendor}=="36eb", ATTRS{idProduct}=="1087", MODE="0666", TAG+="uaccess"\\n'
    'KERNEL=="hidraw*", ATTRS{idVendor}=="36eb", ATTRS{idProduct}=="0087", MODE="0666", TAG+="uaccess"\\n\' '
    "| sudo tee /etc/udev/rules.d/60-akko-verge-s9.rules && sudo rm -f /etc/udev/rules.d/99-akko-verge-s9.rules && sudo udevadm control --reload-rules && sudo udevadm trigger"
)


class AkkoMainWindow(Adw.ApplicationWindow):
    """Complete Linux control studio for Akko Verge S9 / S9 Ultra."""

    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title=APP_NAME)
        self.set_default_size(1120, 740)
        self.set_size_request(860, 600)

        self.config = ConfigManager()
        self.presets = PresetStore(self.config.config_dir / "presets")
        self.hid = AkkoHeadsetDriver()
        self.dsp = AudioDSPEngine()
        self._hw_status = HeadsetStatus()
        self._syncing_ui = False
        self._polling = False

        self._apply_css()
        self._apply_theme()

        # Root toast overlay -> NavigationSplitView
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        self._split = Adw.NavigationSplitView()
        self._toast_overlay.set_child(self._split)

        # Build sidebar & content stack
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(150)

        self._build_sidebar()
        self._build_content()
        self._nav_list.select_row(self._nav_list.get_row_at_index(0))

        # Connect window close lifecycle
        self.connect("close-request", self._on_close_request)

        # Initial UI sync from saved config
        self._load_ui_from_config()

        # Start PipeWire DSP automatically if enabled in config
        if self.config.data["output"].get("dsp_enabled", True):
            GLib.idle_add(self._auto_start_output_dsp)
        if self.config.data["input"].get("dsp_enabled", False):
            GLib.idle_add(self._auto_start_input_dsp)

        # Initial hardware poll + periodic polling every 5 seconds
        self._trigger_hw_poll()
        self._poll_timer = GLib.timeout_add_seconds(5, self._on_poll_timer)
        self._meter_timer = GLib.timeout_add(90, self._on_mic_meter_tick)

    # -------------------- THEME & CSS --------------------

    def _apply_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_string(APP_CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def _apply_theme(self) -> None:
        mgr = Adw.StyleManager.get_default()
        mode = self.config.data["app"].get("theme", "dark")
        if mode == "dark":
            mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        elif mode == "light":
            mgr.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        else:
            mgr.set_color_scheme(Adw.ColorScheme.DEFAULT)

    def show_toast(self, message: str, timeout: int = 3) -> None:
        toast = Adw.Toast(title=message, timeout=timeout)
        self._toast_overlay.add_toast(toast)

    # -------------------- SIDEBAR --------------------

    def _build_sidebar(self) -> None:
        sidebar_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title="Akko Studio", subtitle="Verge S9 Linux"))
        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh Headset Hardware")
        refresh_btn.connect("clicked", lambda _b: self._trigger_hw_poll(show_feedback=True))
        header.pack_end(refresh_btn)
        sidebar_box.append(header)

        # Mini live status card in sidebar
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("akko-sidebar-header")

        row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        icon = Gtk.Image.new_from_icon_name("audio-headphones-symbolic")
        icon.set_pixel_size(24)
        row1.append(icon)

        name_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self._sb_dev_name = Gtk.Label(label="Akko Verge S9", xalign=0.0)
        self._sb_dev_name.add_css_class("heading")
        self._sb_status_lbl = Gtk.Label(label="Scanning...", xalign=0.0)
        self._sb_status_lbl.add_css_class("caption")
        self._sb_status_lbl.add_css_class("dim-label")
        name_box.append(self._sb_dev_name)
        name_box.append(self._sb_status_lbl)
        row1.append(name_box)
        card.append(row1)

        batt_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._sb_batt_bar = Gtk.LevelBar.new_for_interval(0.0, 100.0)
        self._sb_batt_bar.set_value(0.0)
        self._sb_batt_bar.set_hexpand(True)
        self._sb_batt_bar.add_css_class("akko-battery")
        self._sb_batt_lbl = Gtk.Label(label="--%")
        self._sb_batt_lbl.add_css_class("caption")
        batt_row.append(self._sb_batt_bar)
        batt_row.append(self._sb_batt_lbl)
        card.append(batt_row)
        sidebar_box.append(card)

        # Navigation list
        self._nav_list = Gtk.ListBox()
        self._nav_list.add_css_class("navigation-sidebar")
        self._nav_list.set_vexpand(True)

        pages = [
            ("device", "Device & Info", "audio-headphones-symbolic"),
            ("headphones", "Headphones & EQ", "multimedia-equalizer-symbolic"),
            ("surround", "7.1 Surround", "audio-speakers-symbolic"),
            ("microphone", "Microphone", "audio-input-microphone-symbolic"),
            ("settings", "Settings", "emblem-system-symbolic"),
        ]
        self._nav_ids: list[str] = []
        for pid, title, icon_name in pages:
            self._nav_ids.append(pid)
            row = Gtk.ListBoxRow()
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            box.set_margin_top(10)
            box.set_margin_bottom(10)
            box.set_margin_start(10)
            box.set_margin_end(10)
            img = Gtk.Image.new_from_icon_name(icon_name)
            lbl = Gtk.Label(label=title, xalign=0.0)
            box.append(img)
            box.append(lbl)
            row.set_child(box)
            self._nav_list.append(row)

        self._nav_list.connect("row-selected", self._on_nav_selected)
        sidebar_box.append(self._nav_list)

        # Bottom DSP status indicator
        self._sb_dsp_lbl = Gtk.Label(label="PipeWire DSP: Initializing...", xalign=0.0)
        self._sb_dsp_lbl.add_css_class("caption")
        self._sb_dsp_lbl.add_css_class("dim-label")
        self._sb_dsp_lbl.set_margin_start(14)
        self._sb_dsp_lbl.set_margin_bottom(10)
        sidebar_box.append(self._sb_dsp_lbl)

        self._split.set_sidebar(Adw.NavigationPage.new(sidebar_box, "Navigation"))

    def _on_nav_selected(self, _lb: Gtk.ListBox, row: Optional[Gtk.ListBoxRow]) -> None:
        if row is None:
            return
        idx = row.get_index()
        if 0 <= idx < len(self._nav_ids):
            pid = self._nav_ids[idx]
            self._stack.set_visible_child_name(pid)
            titles = {
                "device": "Device Information & Hardware",
                "headphones": "Headphones & Equalizer",
                "surround": "7.1 Virtual Surround Sound",
                "microphone": "Microphone & Voice Modulation",
                "settings": "Settings & Permissions",
            }
            self._content_title.set_title(titles.get(pid, APP_NAME))

    # -------------------- CONTENT CONTAINER --------------------

    def _build_content(self) -> None:
        content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        header = Adw.HeaderBar()
        self._content_title = Adw.WindowTitle(title="Device Information & Hardware", subtitle="Akko Verge S9 / S9 Ultra")
        header.set_title_widget(self._content_title)
        content_box.append(header)

        self._stack.add_named(self._wrap_scroll(self._build_device_page()), "device")
        self._stack.add_named(self._wrap_scroll(self._build_headphones_page()), "headphones")
        self._stack.add_named(self._wrap_scroll(self._build_surround_page()), "surround")
        self._stack.add_named(self._wrap_scroll(self._build_mic_page()), "microphone")
        self._stack.add_named(self._wrap_scroll(self._build_settings_page()), "settings")

        self._stack.set_vexpand(True)
        content_box.append(self._stack)
        self._split.set_content(Adw.NavigationPage.new(content_box, APP_NAME))

    @staticmethod
    def _wrap_scroll(child: Gtk.Widget) -> Gtk.ScrolledWindow:
        clamp = Adw.Clamp(maximum_size=920, tightening_threshold=700)
        clamp.set_margin_top(18)
        clamp.set_margin_bottom(24)
        clamp.set_margin_start(18)
        clamp.set_margin_end(18)
        clamp.set_child(child)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_child(clamp)
        return sw

    # ==================== PAGE 1: DEVICE & INFO ====================

    def _build_device_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

        # Udev permission alert banner (shown automatically when /dev/hidrawX is root-only)
        self._udev_banner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._udev_banner.add_css_class("akko-udev-banner")
        self._udev_banner.set_visible(False)

        b_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        b_icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        b_title = Gtk.Label(label="USB HID Permission Required for Direct Hardware Control", xalign=0.0)
        b_title.add_css_class("heading")
        b_title.set_hexpand(True)
        b_hdr.append(b_icon)
        b_hdr.append(b_title)
        self._udev_banner.append(b_hdr)

        b_desc = Gtk.Label(
            label="Your Akko Verge S9 was detected on USB, and PipeWire Audio DSP works right now! "
                  "To also read live battery, firmware, and toggle hardware 7.1 / sleep timer over HID, "
                  "install the Linux udev rule once by running this command in your terminal:",
            xalign=0.0,
        )
        b_desc.set_wrap(True)
        self._udev_banner.append(b_desc)

        cmd_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cmd_entry = Gtk.Entry(text=UDEV_ONE_LINER, editable=False)
        cmd_entry.add_css_class("akko-mono")
        cmd_entry.set_hexpand(True)
        copy_btn = Gtk.Button(label="Copy Command", icon_name="edit-copy-symbolic")
        copy_btn.add_css_class("suggested-action")
        copy_btn.connect("clicked", self._copy_udev_command)
        cmd_row.append(cmd_entry)
        cmd_row.append(copy_btn)
        self._udev_banner.append(cmd_row)
        page.append(self._udev_banner)

        # Hero Card
        hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        hero.add_css_class("akko-hero-card")

        icon_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        icon_box.set_valign(Gtk.Align.CENTER)
        self._hero_icon = Gtk.Image.new_from_icon_name("audio-headphones-symbolic")
        self._hero_icon.set_pixel_size(72)
        icon_box.append(self._hero_icon)

        # Color variant selector (Black / Purple / Red)
        color_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        color_row.set_halign(Gtk.Align.CENTER)
        self._variant_btns: dict[str, Gtk.ToggleButton] = {}
        for var_key, var_lbl in [("black", "Black"), ("purple", "Purple"), ("red", "Red")]:
            tb = Gtk.ToggleButton(label=var_lbl)
            tb.add_css_class("pill")
            tb.connect("toggled", self._on_variant_toggled, var_key)
            self._variant_btns[var_key] = tb
            color_row.append(tb)
        icon_box.append(color_row)
        hero.append(icon_box)

        info_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        info_col.set_hexpand(True)
        info_col.set_valign(Gtk.Align.CENTER)

        self._hero_title = Gtk.Label(label="Akko Verge S9 / S9 Ultra", xalign=0.0)
        self._hero_title.add_css_class("title-1")
        self._hero_sub = Gtk.Label(label="Scanning USB HID & PipeWire audio...", xalign=0.0)
        self._hero_sub.add_css_class("dim-label")
        info_col.append(self._hero_title)
        info_col.append(self._hero_sub)

        batt_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        batt_box.set_margin_top(6)
        self._hero_batt_bar = Gtk.LevelBar.new_for_interval(0.0, 100.0)
        self._hero_batt_bar.set_hexpand(True)
        self._hero_batt_bar.add_css_class("akko-battery")
        self._hero_batt_lbl = Gtk.Label(label="Battery: --%")
        self._hero_batt_lbl.add_css_class("heading")
        batt_box.append(self._hero_batt_bar)
        batt_box.append(self._hero_batt_lbl)
        info_col.append(batt_box)
        hero.append(info_col)
        page.append(hero)

        # Device Information Group
        info_grp = Adw.PreferencesGroup(title="Device Information", description="Live hardware telemetry from USB HID &amp; PipeWire")
        self._info_rows: dict[str, Adw.ActionRow] = {}
        for key, title in [
            ("status", "Connection Status"),
            ("vid_pid", "USB VID / PID"),
            ("hidraw", "HID Device Node"),
            ("firmware", "Firmware Version"),
            ("mac", "RF / MAC Address"),
            ("qos", "RF Signal Quality (QoS)"),
            ("serial", "Serial Number"),
            ("audio_out", "PipeWire Output Sink"),
            ("audio_in", "PipeWire Input Source"),
        ]:
            r = Adw.ActionRow(title=title)
            val = Gtk.Label(label="--")
            val.add_css_class("dim-label")
            val.set_selectable(True)
            r.add_suffix(val)
            r._val_lbl = val  # type: ignore[attr-defined]
            info_grp.add(r)
            self._info_rows[key] = r
        page.append(info_grp)

        # Hardware Settings Group
        hw_grp = Adw.PreferencesGroup(title="Onboard Headset Hardware Settings", description="Synced directly to headset flash memory over USB HID")

        self._hw_sleep_row = Adw.ComboRow(
            title="Auto-Shutdown Sleep Duration",
            subtitle="Power saving timer synced directly to the headset",
            model=Gtk.StringList.new(["30 minutes", "1 hour (60 min)", "2 hours (120 min)", "3 hours (180 min)"]),
        )
        self._hw_sleep_row.connect("notify::selected", self._on_sleep_changed)
        hw_grp.add(self._hw_sleep_row)

        self._hw_71_row = Adw.SwitchRow(
            title="Hardware 7.1 Surround Mode",
            subtitle="Toggle onboard headset DSP 7.1 mode (HID 0x34)",
        )
        self._hw_71_row.connect("notify::active", self._on_hw_71_toggled)
        hw_grp.add(self._hw_71_row)

        self._hw_sfx_row = Adw.ComboRow(
            title="Hardware Sound Effect Mode",
            subtitle="Onboard headset audio profile (HID 0x36)",
            model=Gtk.StringList.new(["Standard (0)", "Gaming (1)", "Music (2)", "Movie (3)"]),
        )
        self._hw_sfx_row.connect("notify::selected", self._on_hw_sfx_changed)
        hw_grp.add(self._hw_sfx_row)

        sync_eq_row = Adw.ActionRow(
            title="Sync Current 10-Band EQ to Headset Hardware",
            subtitle="Write the active Graphic EQ curve directly into headset onboard memory (HID 0x30)",
        )
        sync_btn = Gtk.Button(label="Write to Headset")
        sync_btn.set_valign(Gtk.Align.CENTER)
        sync_btn.connect("clicked", self._on_push_hw_eq)
        sync_eq_row.add_suffix(sync_btn)
        hw_grp.add(sync_eq_row)

        page.append(hw_grp)
        return page

    # ==================== PAGE 2: HEADPHONES & EQ ====================

    def _build_headphones_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

        # Master Output DSP Control
        dsp_grp = Adw.PreferencesGroup(
            title="PipeWire Real-Time Audio DSP",
            description="Processes all headphone audio through PreAmp, 10-Band EQ, Parametric Filters, and 7.1 Spatializer",
        )
        self._out_dsp_switch = Adw.SwitchRow(
            title="Enable Headphone Audio DSP",
            subtitle='Creates virtual sink "Akko Verge S9 (DSP Audio)" routed to your headset',
        )
        self._out_dsp_switch.connect("notify::active", self._on_out_dsp_toggled)
        dsp_grp.add(self._out_dsp_switch)

        self._sync_hweq_switch = Adw.SwitchRow(
            title="Sync Graphic EQ Changes to Headset Hardware",
            subtitle="Also sends 10-band EQ adjustments over USB HID when hardware is accessible",
        )
        self._sync_hweq_switch.connect("notify::active", self._on_sync_hweq_toggled)
        dsp_grp.add(self._sync_hweq_switch)
        page.append(dsp_grp)

        # Effects Presets Card
        preset_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        p_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        p_title = Gtk.Label(label="Effects Presets", xalign=0.0)
        p_title.add_css_class("title-4")
        p_title.set_hexpand(True)
        p_hdr.append(p_title)

        save_preset_btn = Gtk.Button(label="Save As Preset", icon_name="document-save-symbolic")
        save_preset_btn.connect("clicked", lambda _b: self._open_save_preset_dialog(is_input=False))
        p_hdr.append(save_preset_btn)

        reset_out_btn = Gtk.Button(label="Reset All")
        reset_out_btn.connect("clicked", self._on_reset_output)
        p_hdr.append(reset_out_btn)
        preset_box.append(p_hdr)

        self._out_preset_flow = Gtk.FlowBox()
        self._out_preset_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self._out_preset_flow.set_column_spacing(8)
        self._out_preset_flow.set_row_spacing(8)
        self._out_preset_flow.set_max_children_per_line(6)
        preset_box.append(self._out_preset_flow)
        page.append(preset_box)

        # Pre-amplifier
        pre_grp = Adw.PreferencesGroup(title="Pre-amplifier")
        self._out_pre_sw = Adw.SwitchRow(title="Enable Pre-amplifier", subtitle="Boost or attenuate overall headphone gain")
        self._out_pre_sw.connect("notify::active", self._on_out_param_changed)
        pre_grp.add(self._out_pre_sw)

        pre_row = Adw.ActionRow(title="PreAmp Volume")
        self._out_pre_lbl = Gtk.Label(label="0.0 dB")
        self._out_pre_lbl.set_width_chars(8)
        self._out_pre_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -10.0, 20.0, 0.5)
        self._out_pre_scale.set_size_request(260, -1)
        self._out_pre_scale.set_draw_value(False)
        self._out_pre_scale.add_mark(0.0, Gtk.PositionType.BOTTOM, None)
        self._out_pre_scale.connect("value-changed", self._on_out_preamp_slider)
        pre_row.add_suffix(self._out_pre_scale)
        pre_row.add_suffix(self._out_pre_lbl)
        pre_grp.add(pre_row)
        page.append(pre_grp)

        # 10-Band Graphic Equalizer Curve
        eq_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        eq_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        eq_t = Gtk.Label(label="10-Band Graphic Equalizer", xalign=0.0)
        eq_t.add_css_class("title-4")
        eq_t.set_hexpand(True)
        eq_hdr.append(eq_t)

        flat_btn = Gtk.Button(label="Flatten")
        flat_btn.connect("clicked", self._on_flatten_eq)
        eq_hdr.append(flat_btn)

        self._eq_enable_sw = Gtk.Switch()
        self._eq_enable_sw.set_valign(Gtk.Align.CENTER)
        self._eq_enable_sw.connect("notify::active", self._on_eq_enabled_toggled)
        eq_hdr.append(self._eq_enable_sw)
        eq_box.append(eq_hdr)

        eq_hint = Gtk.Label(label="Drag any frequency point vertically (-12 to +12 dB). Double-click a point to reset it to 0 dB.", xalign=0.0)
        eq_hint.add_css_class("caption")
        eq_hint.add_css_class("dim-label")
        eq_box.append(eq_hint)

        self._eq_widget = GraphicEQWidget(on_change=self._on_eq_bands_changed)
        eq_box.append(self._eq_widget)
        page.append(eq_box)

        # Parametric Filter List (up to 8)
        self._out_filter_list = FilterListWidget(max_filters=8, on_change=self._on_out_filters_changed)
        page.append(self._out_filter_list)

        return page

    # ==================== PAGE 3: 7.1 SURROUND ====================

    def _build_surround_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

        ctrl_grp = Adw.PreferencesGroup(
            title="7.1 Surround Sound",
            description="Combine onboard headset 7.1 hardware mode with PipeWire spatial room virtualization",
        )
        self._sur_hw_sw = Adw.SwitchRow(
            title="Hardware 7.1 Surround Mode",
            subtitle="Directly enables 7.1 mode on the Akko Verge S9 chipset (HID 0x34)",
        )
        self._sur_hw_sw.connect("notify::active", self._on_sur_hw_toggled)
        ctrl_grp.add(self._sur_hw_sw)

        self._sur_virt_sw = Adw.SwitchRow(
            title="Virtual Spatial Audio &amp; Room Acoustics",
            subtitle="Real-time stereo soundstage widening &amp; Schroeder acoustic environment in PipeWire DSP",
        )
        self._sur_virt_sw.connect("notify::active", self._on_surround_changed)
        ctrl_grp.add(self._sur_virt_sw)
        page.append(ctrl_grp)

        # Interactive 360 Soundstage Visualizer
        self._surround_stage = SurroundStageWidget(on_speakers_changed=self._on_speakers_moved)
        page.append(self._surround_stage)

        # Environment, Intensity, Channel Balance
        tune_grp = Adw.PreferencesGroup(title="Spatial Tuning &amp; Channel Balance")

        env_names = [e["name"] for e in SURROUND_ENVIRONMENTS]
        self._sur_env_row = Adw.ComboRow(
            title="Acoustic Environment",
            subtitle="Virtual room reflection profile (auto-enables Virtual Spatial Audio)",
            model=Gtk.StringList.new(env_names),
        )
        self._sur_env_row.connect("notify::selected", self._on_surround_env_changed)
        tune_grp.add(self._sur_env_row)

        int_row = Adw.ActionRow(title="Surround Intensity", subtitle="Strength of spatial width and room depth")
        self._sur_int_lbl = Gtk.Label(label="70%")
        self._sur_int_lbl.set_width_chars(6)
        self._sur_int_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 100.0, 1.0)
        self._sur_int_scale.set_size_request(240, -1)
        self._sur_int_scale.set_draw_value(False)
        self._sur_int_scale.connect("value-changed", self._on_surround_changed)
        int_row.add_suffix(self._sur_int_scale)
        int_row.add_suffix(self._sur_int_lbl)
        tune_grp.add(int_row)

        bal_row = Adw.ActionRow(title="Channel Balance", subtitle="Adjust Left / Right stereo balance")
        self._bal_lbl = Gtk.Label(label="L: 100%  R: 100%")
        self._bal_lbl.set_width_chars(16)
        self._bal_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -100.0, 100.0, 1.0)
        self._bal_scale.set_size_request(240, -1)
        self._bal_scale.set_draw_value(False)
        self._bal_scale.add_mark(0.0, Gtk.PositionType.BOTTOM, None)
        self._bal_scale.connect("value-changed", self._on_surround_changed)
        bal_row.add_suffix(self._bal_scale)
        bal_row.add_suffix(self._bal_lbl)
        tune_grp.add(bal_row)

        rst_row = Adw.ActionRow(title="Restore Surround Defaults", subtitle="Reset speaker positions, balance, and environment")
        rst_btn = Gtk.Button(label="Restore Defaults")
        rst_btn.set_valign(Gtk.Align.CENTER)
        rst_btn.connect("clicked", self._on_reset_surround)
        rst_row.add_suffix(rst_btn)
        tune_grp.add(rst_row)

        page.append(tune_grp)
        return page

    # ==================== PAGE 4: MICROPHONE ====================

    def _build_mic_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

        # Master Mic DSP & Sidetone
        top_grp = Adw.PreferencesGroup(
            title="Microphone Processing &amp; Monitoring",
            description='Creates virtual microphone "Akko Verge S9 (DSP Microphone)" with AI Denoise, Noise Gate, EQ &amp; Voice Mod',
        )
        self._in_dsp_switch = Adw.SwitchRow(
            title="Enable Microphone DSP Pipeline",
            subtitle="Select 'Akko Verge S9 (DSP Microphone)' in Discord, OBS, or GNOME Sound",
        )
        self._in_dsp_switch.connect("notify::active", self._on_in_dsp_toggled)
        top_grp.add(self._in_dsp_switch)

        self._mon_sw = Adw.SwitchRow(
            title="Microphone Monitoring (Sidetone)",
            subtitle="Hear your own microphone live through your Akko Verge S9 headphones",
        )
        self._mon_sw.connect("notify::active", self._on_monitor_toggled)
        top_grp.add(self._mon_sw)

        mon_vol_row = Adw.ActionRow(title="Monitoring Volume")
        self._mon_vol_lbl = Gtk.Label(label="65%")
        self._mon_vol_lbl.set_width_chars(6)
        self._mon_vol_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.5, 0.05)
        self._mon_vol_scale.set_size_request(240, -1)
        self._mon_vol_scale.set_draw_value(False)
        self._mon_vol_scale.connect("value-changed", self._on_in_param_changed)
        mon_vol_row.add_suffix(self._mon_vol_scale)
        mon_vol_row.add_suffix(self._mon_vol_lbl)
        top_grp.add(mon_vol_row)
        page.append(top_grp)

        # Mic PreAmp, Denoise, Noise Gate
        clean_grp = Adw.PreferencesGroup(title="Input Gain, Noise Reduction &amp; Noise Gate")

        self._in_pre_sw = Adw.SwitchRow(title="Microphone Pre-amplifier", subtitle="Boost or attenuate microphone level")
        self._in_pre_sw.connect("notify::active", self._on_in_param_changed)
        clean_grp.add(self._in_pre_sw)

        in_pre_row = Adw.ActionRow(title="Mic PreAmp Gain")
        self._in_pre_lbl = Gtk.Label(label="0.0 dB")
        self._in_pre_lbl.set_width_chars(8)
        self._in_pre_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -10.0, 20.0, 0.5)
        self._in_pre_scale.set_size_request(240, -1)
        self._in_pre_scale.set_draw_value(False)
        self._in_pre_scale.add_mark(0.0, Gtk.PositionType.BOTTOM, None)
        self._in_pre_scale.connect("value-changed", self._on_in_param_changed)
        in_pre_row.add_suffix(self._in_pre_scale)
        in_pre_row.add_suffix(self._in_pre_lbl)
        clean_grp.add(in_pre_row)

        self._denoise_sw = Adw.SwitchRow(
            title="AI Noise Reduction (Denoise)",
            subtitle="Suppresses fan, keyboard, and ambient background noise via WebRTC DSP",
        )
        self._denoise_sw.connect("notify::active", self._on_in_param_changed)
        clean_grp.add(self._denoise_sw)

        self._gate_sw = Adw.SwitchRow(
            title="Noise Gate",
            subtitle="Mute microphone automatically when input level drops below threshold",
        )
        self._gate_sw.connect("notify::active", self._on_in_param_changed)
        clean_grp.add(self._gate_sw)

        gate_row = Adw.ActionRow(title="Noise Gate Threshold", subtitle="Live microphone level meter shown below")
        self._gate_lbl = Gtk.Label(label="-40 dB")
        self._gate_lbl.set_width_chars(8)
        self._gate_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -60.0, -10.0, 1.0)
        self._gate_scale.set_size_request(240, -1)
        self._gate_scale.set_draw_value(False)
        self._gate_scale.connect("value-changed", self._on_in_param_changed)
        gate_row.add_suffix(self._gate_scale)
        gate_row.add_suffix(self._gate_lbl)
        clean_grp.add(gate_row)

        meter_row = Adw.ActionRow(title="Live Mic Input Level")
        self._mic_meter = Gtk.LevelBar.new_for_interval(0.0, 65.0)
        self._mic_meter.set_value(0.0)
        self._mic_meter.set_size_request(240, 10)
        self._mic_meter.set_valign(Gtk.Align.CENTER)
        self._mic_meter.add_css_class("akko-mic-meter")
        self._mic_db_lbl = Gtk.Label(label="-80 dB")
        self._mic_db_lbl.set_width_chars(8)
        meter_row.add_suffix(self._mic_meter)
        meter_row.add_suffix(self._mic_db_lbl)
        clean_grp.add(meter_row)

        page.append(clean_grp)

        # Voice Modulation Card
        vmod_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        vm_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        vm_title = Gtk.Label(label="Voice Modulation", xalign=0.0)
        vm_title.add_css_class("title-4")
        vm_title.set_hexpand(True)
        vm_hdr.append(vm_title)

        save_mic_btn = Gtk.Button(label="Save Mic Preset", icon_name="document-save-symbolic")
        save_mic_btn.connect("clicked", lambda _b: self._open_save_preset_dialog(is_input=True))
        vm_hdr.append(save_mic_btn)

        reset_in_btn = Gtk.Button(label="Reset All")
        reset_in_btn.connect("clicked", self._on_reset_input)
        vm_hdr.append(reset_in_btn)
        vmod_box.append(vm_hdr)

        self._in_preset_flow = Gtk.FlowBox()
        self._in_preset_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self._in_preset_flow.set_column_spacing(8)
        self._in_preset_flow.set_row_spacing(8)
        self._in_preset_flow.set_max_children_per_line(5)
        vmod_box.append(self._in_preset_flow)

        vm_grp = Adw.PreferencesGroup()
        self._vmod_sw = Adw.SwitchRow(title="Enable Voice Modulation", subtitle="Apply real-time pitch, formant, and vocoder effects")
        self._vmod_sw.connect("notify::active", self._on_in_param_changed)
        vm_grp.add(self._vmod_sw)

        pitch_row = Adw.ActionRow(title="Pitch Shift", subtitle="0.55x = deep male, 1.0x = original, 1.85x = female, 2.6x = cartoon")
        self._pitch_lbl = Gtk.Label(label="1.00x")
        self._pitch_lbl.set_width_chars(7)
        self._pitch_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.4, 3.0, 0.05)
        self._pitch_scale.set_size_request(240, -1)
        self._pitch_scale.set_draw_value(False)
        self._pitch_scale.add_mark(1.0, Gtk.PositionType.BOTTOM, None)
        self._pitch_scale.connect("value-changed", self._on_in_param_changed)
        pitch_row.add_suffix(self._pitch_scale)
        pitch_row.add_suffix(self._pitch_lbl)
        vm_grp.add(pitch_row)

        form_row = Adw.ActionRow(title="Formant Resonance", subtitle="Vocal tract timbre shaping")
        self._formant_lbl = Gtk.Label(label="1.00x")
        self._formant_lbl.set_width_chars(7)
        self._formant_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.25, 2.0, 0.05)
        self._formant_scale.set_size_request(240, -1)
        self._formant_scale.set_draw_value(False)
        self._formant_scale.add_mark(1.0, Gtk.PositionType.BOTTOM, None)
        self._formant_scale.connect("value-changed", self._on_in_param_changed)
        form_row.add_suffix(self._formant_scale)
        form_row.add_suffix(self._formant_lbl)
        vm_grp.add(form_row)

        self._formant_pres_sw = Adw.SwitchRow(title="Formant Preserve", subtitle="Keep natural vocal clarity while shifting pitch")
        self._formant_pres_sw.connect("notify::active", self._on_in_param_changed)
        vm_grp.add(self._formant_pres_sw)

        self._robot_sw = Adw.SwitchRow(title="Robot Vocoder Effect", subtitle="Metallic carrier ring modulation")
        self._robot_sw.connect("notify::active", self._on_in_param_changed)
        vm_grp.add(self._robot_sw)

        vmod_box.append(vm_grp)
        page.append(vmod_box)

        # Mic Parametric Filters (up to 4)
        self._in_filter_list = FilterListWidget(max_filters=4, on_change=self._on_in_filters_changed)
        page.append(self._in_filter_list)

        return page

    # ==================== PAGE 5: SETTINGS ====================

    def _build_settings_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

        # Power Saving Mode
        pwr_grp = Adw.PreferencesGroup(
            title="Power Saving Mode",
            description="Automatically power off the wireless headset after inactivity (synced over USB HID)",
        )
        self._set_sleep_row = Adw.ComboRow(
            title="Auto Shutdown Duration",
            model=Gtk.StringList.new(["30 minutes", "1 hour", "2 hours", "3 hours"]),
        )
        self._set_sleep_row.connect("notify::selected", self._on_sleep_changed_from_settings)
        pwr_grp.add(self._set_sleep_row)
        page.append(pwr_grp)

        # Application & Audio Behavior
        app_grp = Adw.PreferencesGroup(title="System &amp; Audio Integration")

        self._auto_route_sw = Adw.SwitchRow(
            title="Auto-Select DSP Sink as Default Output",
            subtitle='Automatically route desktop audio to "Akko Verge S9 (DSP Audio)" when DSP starts',
        )
        self._auto_route_sw.connect("notify::active", self._on_app_settings_changed)
        app_grp.add(self._auto_route_sw)

        self._autostart_sw = Adw.SwitchRow(
            title="Start with System",
            subtitle="Launch Akko Verge S9 Studio automatically on desktop login",
        )
        self._autostart_sw.connect("notify::active", self._on_autostart_toggled)
        app_grp.add(self._autostart_sw)

        self._disable_exit_sw = Adw.SwitchRow(
            title="Stop Audio DSP on Exit",
            subtitle="Cleanly remove virtual PipeWire DSP devices when closing the window",
        )
        self._disable_exit_sw.connect("notify::active", self._on_app_settings_changed)
        app_grp.add(self._disable_exit_sw)

        self._theme_row = Adw.ComboRow(
            title="Appearance Theme",
            model=Gtk.StringList.new(["Dark (Akko Default)", "Light", "Follow System"]),
        )
        self._theme_row.connect("notify::selected", self._on_theme_changed)
        app_grp.add(self._theme_row)
        page.append(app_grp)

        # Hardware udev rules helper
        udev_grp = Adw.PreferencesGroup(
            title="Linux USB HID Permissions (udev)",
            description="Grants your user account read/write access to /dev/hidraw* for VID 0x36EB (PID 0x1087 &amp; 0x0087)",
        )
        udev_row = Adw.ActionRow(title="Install udev Rule Command", subtitle="Run once in a terminal, then click Refresh")
        copy_btn = Gtk.Button(label="Copy Command", icon_name="edit-copy-symbolic")
        copy_btn.set_valign(Gtk.Align.CENTER)
        copy_btn.connect("clicked", self._copy_udev_command)
        udev_row.add_suffix(copy_btn)
        udev_grp.add(udev_row)
        page.append(udev_grp)

        # About
        about_grp = Adw.PreferencesGroup(title="About Akko Verge S9 Drivers for Linux")
        about_row = Adw.ActionRow(
            title=f"{APP_NAME} v{__version__}",
            subtitle="Open-source Linux HID driver + PipeWire real-time DSP suite for Akko Verge S9 / S9 Ultra (VID 0x36EB, PID 0x1087 / 0x0087).",
        )
        about_grp.add(about_row)
        page.append(about_grp)

        return page

    # ==================== CONFIG <-> UI SYNC ====================

    def _load_ui_from_config(self) -> None:
        self._syncing_ui = True
        try:
            out = self.config.data["output"]
            sur = self.config.data["surround"]
            inp = self.config.data["input"]
            hw = self.config.data["hardware"]
            app = self.config.data["app"]

            # Variant buttons
            var = hw.get("color_variant", "purple")
            for k, btn in self._variant_btns.items():
                btn.set_active(k == var)

            # Hardware controls
            sleep_min = int(hw.get("sleep_minutes", 30))
            sleep_idx = SLEEP_OPTIONS_MINUTES.index(sleep_min) if sleep_min in SLEEP_OPTIONS_MINUTES else 0
            self._hw_sleep_row.set_selected(sleep_idx)
            self._set_sleep_row.set_selected(sleep_idx)
            self._hw_71_row.set_active(bool(hw.get("mode_7_1", False)))
            self._sur_hw_sw.set_active(bool(hw.get("mode_7_1", False)))
            self._hw_sfx_row.set_selected(max(0, min(3, int(hw.get("sound_effect_mode", 0)))))

            # Output
            self._out_dsp_switch.set_active(bool(out.get("dsp_enabled", True)))
            self._sync_hweq_switch.set_active(bool(out.get("sync_hardware_eq", True)))
            self._out_pre_sw.set_active(bool(out.get("preamp_enabled", False)))
            self._out_pre_scale.set_value(float(out.get("preamp_db", 0.0)))
            self._out_pre_lbl.set_text(f"{float(out.get('preamp_db', 0.0)):+.1f} dB")
            self._eq_enable_sw.set_active(bool(out.get("eq_enabled", True)))
            self._eq_widget.set_eq_enabled(bool(out.get("eq_enabled", True)))
            self._eq_widget.set_bands(out.get("eq_bands", [0.0] * 10))
            self._out_filter_list.set_filters(out.get("filters", []))

            # Surround
            self._sur_virt_sw.set_active(bool(sur.get("virtual_enabled", False)))
            self._sur_env_row.set_selected(max(0, min(3, int(sur.get("environment", 1)))))
            self._sur_int_scale.set_value(float(sur.get("intensity", 70.0)))
            self._sur_int_lbl.set_text(f"{float(sur.get('intensity', 70.0)):.0f}%")
            bal = float(sur.get("balance", 0.0))
            self._bal_scale.set_value(bal)
            self._update_balance_label(bal)
            self._surround_stage.set_speakers(sur.get("speakers", DEFAULT_SURROUND_SPEAKERS))
            self._surround_stage.set_active(bool(sur.get("virtual_enabled", False)) or bool(hw.get("mode_7_1", False)))

            # Input / Mic
            self._in_dsp_switch.set_active(bool(inp.get("dsp_enabled", False)))
            self._mon_sw.set_active(bool(inp.get("monitor_enabled", False)))
            mvol = float(inp.get("monitor_volume", 0.65))
            self._mon_vol_scale.set_value(mvol)
            self._mon_vol_lbl.set_text(f"{int(round(mvol * 100))}%")
            self._in_pre_sw.set_active(bool(inp.get("preamp_enabled", False)))
            self._in_pre_scale.set_value(float(inp.get("preamp_db", 0.0)))
            self._in_pre_lbl.set_text(f"{float(inp.get('preamp_db', 0.0)):+.1f} dB")
            self._denoise_sw.set_active(bool(inp.get("denoise_enabled", False)))
            self._gate_sw.set_active(bool(inp.get("noise_gate_enabled", False)))
            gth = float(inp.get("noise_gate_threshold_db", -40.0))
            self._gate_scale.set_value(gth)
            self._gate_lbl.set_text(f"{gth:.0f} dB")
            self._in_filter_list.set_filters(inp.get("filters", []))

            vm = inp.get("voice_mod", {})
            self._vmod_sw.set_active(bool(vm.get("enabled", False)))
            self._pitch_scale.set_value(float(vm.get("pitch", 1.0)))
            self._pitch_lbl.set_text(f"{float(vm.get('pitch', 1.0)):.2f}x")
            self._formant_scale.set_value(float(vm.get("formant", 1.0)))
            self._formant_lbl.set_text(f"{float(vm.get('formant', 1.0)):.2f}x")
            self._formant_pres_sw.set_active(bool(vm.get("formant_preserve", True)))
            self._robot_sw.set_active(bool(vm.get("robot_mode", False)))

            # App settings
            self._auto_route_sw.set_active(bool(app.get("auto_route_default_sink", True)))
            self._autostart_sw.set_active(bool(app.get("start_with_system", False)))
            self._disable_exit_sw.set_active(bool(app.get("disable_eq_on_exit", False)))
            theme_map = {"dark": 0, "light": 1, "system": 2}
            self._theme_row.set_selected(theme_map.get(app.get("theme", "dark"), 0))

            self._rebuild_preset_buttons()
        finally:
            self._syncing_ui = False

    def _rebuild_preset_buttons(self) -> None:
        # Output presets
        while (c := self._out_preset_flow.get_first_child()) is not None:
            self._out_preset_flow.remove(c)
        active_out = self.config.data["output"].get("active_preset", "")
        for p in self.presets.all_output_presets():
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
            btn = Gtk.Button(label=p["name"])
            btn.add_css_class("akko-preset-pill")
            if p["id"] == active_out:
                btn.add_css_class("active-preset")
            if p.get("description"):
                btn.set_tooltip_text(p["description"])
            btn.connect("clicked", self._on_output_preset_clicked, p)
            box.append(btn)
            if not p.get("system", True):
                db = Gtk.Button(icon_name="window-close-symbolic")
                db.add_css_class("flat")
                db.set_tooltip_text(f'Delete preset "{p["name"]}"')
                db.connect("clicked", self._on_delete_preset_clicked, p["id"], p["name"], False)
                box.append(db)
            self._out_preset_flow.append(box)

        # Input voice presets
        while (c := self._in_preset_flow.get_first_child()) is not None:
            self._in_preset_flow.remove(c)
        active_in = self.config.data["input"]["voice_mod"].get("active_preset", "voice_original")
        for p in self.presets.all_input_presets():
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
            btn = Gtk.Button()
            btn.add_css_class("akko-voice-card")
            if p["id"] == active_in:
                btn.add_css_class("active-preset")
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            inner.set_halign(Gtk.Align.CENTER)
            ic = Gtk.Image.new_from_icon_name(p.get("icon", "audio-input-microphone-symbolic"))
            ic.set_pixel_size(20)
            lb = Gtk.Label(label=p["name"])
            inner.append(ic)
            inner.append(lb)
            btn.set_child(inner)
            btn.connect("clicked", self._on_input_preset_clicked, p)
            box.append(btn)
            if not p.get("system", True):
                db = Gtk.Button(icon_name="window-close-symbolic")
                db.add_css_class("flat")
                db.set_tooltip_text(f'Delete preset "{p["name"]}"')
                db.connect("clicked", self._on_delete_preset_clicked, p["id"], p["name"], True)
                box.append(db)
            self._in_preset_flow.append(box)

    # ==================== HARDWARE POLLING ====================

    def _on_poll_timer(self) -> bool:
        self._trigger_hw_poll(show_feedback=False)
        return True

    def _trigger_hw_poll(self, show_feedback: bool = False) -> None:
        if self._polling:
            return
        self._polling = True

        def worker() -> None:
            st = self.hid.poll_status()
            sink, src = self.dsp.refresh_audio_nodes()
            GLib.idle_add(self._on_hw_poll_done, st, sink, src, show_feedback)

        threading.Thread(target=worker, daemon=True).start()

    def _on_hw_poll_done(
        self, st: HeadsetStatus, sink: Optional[str], src: Optional[str], show_feedback: bool
    ) -> bool:
        self._polling = False
        self._hw_status = st

        self._sb_dev_name.set_text(st.device_name if st.detected else "Akko Verge S9")
        self._sb_status_lbl.set_text(st.connection_status)
        self._hero_title.set_text(st.device_name if st.detected else "Akko Verge S9 / S9 Ultra")

        # Permission banner visibility
        self._udev_banner.set_visible(st.detected and not st.accessible)

        if st.detected and st.accessible:
            self._hero_sub.set_text(f"{st.connection_status}  •  Firmware {st.firmware_version}  •  {st.hidraw_path}")
            self._sb_batt_bar.set_value(st.battery_percentage)
            self._sb_batt_lbl.set_text(f"{st.battery_percentage}%")
            self._hero_batt_bar.set_value(st.battery_percentage)
            self._hero_batt_lbl.set_text(f"Battery: {st.battery_percentage}% ({st.battery_status})")

            # Sync read-back hardware states without re-triggering writes
            self._syncing_ui = True
            try:
                if st.sleep_minutes in SLEEP_OPTIONS_MINUTES:
                    idx = SLEEP_OPTIONS_MINUTES.index(st.sleep_minutes)
                    self._hw_sleep_row.set_selected(idx)
                    self._set_sleep_row.set_selected(idx)
                self._hw_71_row.set_active(st.mode_7_1)
                self._sur_hw_sw.set_active(st.mode_7_1)
                self._hw_sfx_row.set_selected(max(0, min(3, st.sound_effect_mode)))
                self._surround_stage.set_active(
                    st.mode_7_1 or bool(self.config.data["surround"].get("virtual_enabled", False))
                )
            finally:
                self._syncing_ui = False
        elif st.detected and not st.accessible:
            self._hero_sub.set_text(f"USB Detected ({st.vid}:{st.pid})  •  PipeWire Audio Ready  •  Install udev rule for HID")
            self._sb_batt_lbl.set_text("udev")
            self._hero_batt_lbl.set_text("Battery: udev rule needed")
        else:
            self._hero_sub.set_text("Plug in your Akko Verge S9 USB dongle or cable to enable hardware control")
            self._sb_batt_bar.set_value(0)
            self._sb_batt_lbl.set_text("--%")
            self._hero_batt_bar.set_value(0)
            self._hero_batt_lbl.set_text("Battery: --%")

        self._info_rows["status"]._val_lbl.set_text(st.connection_status)
        self._info_rows["vid_pid"]._val_lbl.set_text(f"{st.vid} : {st.pid}" if st.detected else "--")
        self._info_rows["hidraw"]._val_lbl.set_text(st.hidraw_path or "Not found")
        self._info_rows["firmware"]._val_lbl.set_text(st.firmware_version)
        self._info_rows["mac"]._val_lbl.set_text(st.rf_address)
        self._info_rows["qos"]._val_lbl.set_text(st.rf_qos)
        self._info_rows["serial"]._val_lbl.set_text(st.serial or "--")
        self._info_rows["audio_out"]._val_lbl.set_text(sink or "Not detected (fallback ready)")
        self._info_rows["audio_in"]._val_lbl.set_text(src or "Not detected (fallback ready)")

        self._update_dsp_status_label()
        if show_feedback:
            self.show_toast(f"Hardware status: {st.connection_status}")
        return False

    def _update_dsp_status_label(self) -> None:
        parts = []
        if self.dsp.output_running:
            parts.append("Out ON")
        if self.dsp.input_running:
            parts.append("Mic ON")
        if self.dsp.monitor_running:
            parts.append("Sidetone ON")
        txt = "PipeWire DSP: " + (" • ".join(parts) if parts else "Standby")
        self._sb_dsp_lbl.set_text(txt)

    def _on_mic_meter_tick(self) -> bool:
        if self.dsp.input_running and self._stack.get_visible_child_name() == "microphone":
            db = self.dsp.get_mic_level_db()
            self._mic_meter.set_value(max(0.0, min(65.0, db + 65.0)))
            self._mic_db_lbl.set_text(f"{db:.0f} dB")
        return True

    # ==================== EVENT HANDLERS ====================

    def _copy_udev_command(self, _btn: Gtk.Button) -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(UDEV_ONE_LINER)
            self.show_toast("udev install command copied to clipboard!")

    def _on_variant_toggled(self, btn: Gtk.ToggleButton, var_key: str) -> None:
        if self._syncing_ui or not btn.get_active():
            return
        self._syncing_ui = True
        for k, b in self._variant_btns.items():
            if k != var_key:
                b.set_active(False)
        self._syncing_ui = False
        self.config.data["hardware"]["color_variant"] = var_key
        self.config.save()

    def _run_hid_async(self, fn: Any, ok_msg: str, fail_msg: str) -> None:
        if not self._hw_status.accessible:
            self.show_toast("Install the udev rule to send commands directly to headset hardware.")
            return

        def worker() -> None:
            ok = False
            try:
                ok = bool(fn())
            except Exception:
                ok = False
            GLib.idle_add(lambda: (self.show_toast(ok_msg if ok else fail_msg), False)[1])

        threading.Thread(target=worker, daemon=True).start()

    def _on_sleep_changed(self, row: Adw.ComboRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        idx = row.get_selected()
        if 0 <= idx < len(SLEEP_OPTIONS_MINUTES):
            mins = SLEEP_OPTIONS_MINUTES[idx]
            self._syncing_ui = True
            self._set_sleep_row.set_selected(idx)
            self._syncing_ui = False
            self.config.data["hardware"]["sleep_minutes"] = mins
            self.config.save()
            self._run_hid_async(
                lambda: self.hid.set_sleep_duration(mins),
                f"Auto-shutdown timer set to {mins} minutes",
                "Failed to write sleep duration to headset",
            )

    def _on_sleep_changed_from_settings(self, row: Adw.ComboRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        self._hw_sleep_row.set_selected(row.get_selected())

    def _on_hw_71_toggled(self, row: Adw.SwitchRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        en = row.get_active()
        self._syncing_ui = True
        self._sur_hw_sw.set_active(en)
        self._syncing_ui = False
        self.config.data["hardware"]["mode_7_1"] = en
        self.config.save()
        self._surround_stage.set_active(en or self._sur_virt_sw.get_active())
        self._run_hid_async(
            lambda: self.hid.set_7_1_mode(en),
            f"Hardware 7.1 Surround {'enabled' if en else 'disabled'}",
            "Failed to toggle hardware 7.1 mode",
        )

    def _on_sur_hw_toggled(self, row: Adw.SwitchRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        self._hw_71_row.set_active(row.get_active())

    def _on_hw_sfx_changed(self, row: Adw.ComboRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        mode = int(row.get_selected())
        self.config.data["hardware"]["sound_effect_mode"] = mode
        self.config.save()
        self._run_hid_async(
            lambda: self.hid.set_sound_effect_mode(mode),
            f"Hardware Sound Effect Mode set to {mode}",
            "Failed to set hardware sound mode",
        )

    def _on_push_hw_eq(self, _btn: Gtk.Button) -> None:
        bands = [int(round(v)) for v in self.config.data["output"]["eq_bands"]]
        self._run_hid_async(
            lambda: self.hid.set_hardware_eq(bands),
            "10-band EQ written to headset hardware!",
            "Failed to write hardware EQ",
        )

    # -------------------- OUTPUT DSP HANDLERS --------------------

    def _auto_start_output_dsp(self) -> bool:
        ok, msg = self.dsp.start_output_dsp(
            self.config.data,
            set_as_default=bool(self.config.data["app"].get("auto_route_default_sink", True)),
        )
        self._update_dsp_status_label()
        if not ok:
            self._syncing_ui = True
            self._out_dsp_switch.set_active(False)
            self._syncing_ui = False
        return False

    def _on_out_dsp_toggled(self, row: Adw.SwitchRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        en = row.get_active()
        self.config.data["output"]["dsp_enabled"] = en
        self.config.save()
        if en:
            ok, msg = self.dsp.start_output_dsp(
                self.config.data,
                set_as_default=bool(self.config.data["app"].get("auto_route_default_sink", True)),
            )
            self.show_toast(msg)
            if not ok:
                self._syncing_ui = True
                row.set_active(False)
                self._syncing_ui = False
        else:
            self.dsp.stop_output_dsp()
            self.show_toast("Headphone Audio DSP stopped")
        self._update_dsp_status_label()

    def _on_sync_hweq_toggled(self, row: Adw.SwitchRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        self.config.data["output"]["sync_hardware_eq"] = row.get_active()
        self.config.save()

    def _on_out_preamp_slider(self, scale: Gtk.Scale) -> None:
        val = round(scale.get_value(), 1)
        self._out_pre_lbl.set_text(f"{val:+.1f} dB")
        self._on_out_param_changed()

    def _on_out_param_changed(self, *_args: Any) -> None:
        if self._syncing_ui:
            return
        out = self.config.data["output"]
        out["preamp_enabled"] = self._out_pre_sw.get_active()
        out["preamp_db"] = round(self._out_pre_scale.get_value(), 1)
        self.config.save()
        self.dsp.apply_output_config(self.config.data)

    def _on_eq_enabled_toggled(self, sw: Gtk.Switch, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        en = sw.get_active()
        self._eq_widget.set_eq_enabled(en)
        self.config.data["output"]["eq_enabled"] = en
        self.config.save()
        self.dsp.apply_output_config(self.config.data)

    def _on_eq_bands_changed(self, bands: list[float]) -> None:
        if self._syncing_ui:
            return
        self.config.data["output"]["eq_bands"] = bands
        self.config.data["output"]["active_preset"] = ""
        self.config.save()
        self.dsp.apply_output_config(self.config.data)
        self._rebuild_preset_buttons()
        if self.config.data["output"].get("sync_hardware_eq", True) and self._hw_status.accessible:
            int_bands = [int(round(b)) for b in bands]
            threading.Thread(target=lambda: self.hid.set_hardware_eq(int_bands), daemon=True).start()

    def _on_flatten_eq(self, _btn: Gtk.Button) -> None:
        self._eq_widget.set_bands([0.0] * 10, notify=True)
        self.show_toast("Graphic EQ flattened to 0.0 dB")

    def _on_out_filters_changed(self, filters: list[dict[str, Any]]) -> None:
        if self._syncing_ui:
            return
        self.config.data["output"]["filters"] = filters
        self.config.save()
        self.dsp.apply_output_config(self.config.data)

    def _on_output_preset_clicked(self, _btn: Gtk.Button, preset: dict[str, Any]) -> None:
        out = self.config.data["output"]
        out["active_preset"] = preset["id"]
        out["preamp_enabled"] = bool(preset.get("preamp_enabled", False))
        out["preamp_db"] = float(preset.get("preamp_db", 0.0))
        out["eq_enabled"] = bool(preset.get("eq_enabled", True))
        out["eq_bands"] = list(preset.get("eq_bands", [0.0] * 10))
        out["filters"] = copy.deepcopy(preset.get("filters", []))
        self.config.save()
        self._load_ui_from_config()
        self.dsp.apply_output_config(self.config.data)
        if out.get("sync_hardware_eq", True) and self._hw_status.accessible:
            int_bands = [int(round(b)) for b in out["eq_bands"]]
            threading.Thread(target=lambda: self.hid.set_hardware_eq(int_bands), daemon=True).start()
        self.show_toast(f'Applied preset "{preset["name"]}"')

    def _on_reset_output(self, _btn: Gtk.Button) -> None:
        was_running = self.config.data["output"].get("dsp_enabled", True)
        self.config.reset_output()
        self.config.data["output"]["dsp_enabled"] = was_running
        self.config.save()
        self._load_ui_from_config()
        self.dsp.apply_output_config(self.config.data)
        self.show_toast("Headphone audio settings reset to default")

    # -------------------- SURROUND HANDLERS --------------------

    def _update_balance_label(self, bal: float) -> None:
        if bal >= 0:
            left = 100 - int(round(bal))
            right = 100
        else:
            left = 100
            right = 100 - int(round(abs(bal)))
        self._bal_lbl.set_text(f"L: {left}%  R: {right}%")

    def _on_surround_env_changed(self, row: Adw.ComboRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        # Automatically enable Virtual Spatial Audio & Output DSP when selecting a room profile
        if not self._sur_virt_sw.get_active():
            self._syncing_ui = True
            self._sur_virt_sw.set_active(True)
            self._syncing_ui = False
        if not self.dsp.output_running:
            self._out_dsp_switch.set_active(True)
        self._on_surround_changed()
        idx = int(row.get_selected())
        if 0 <= idx < len(SURROUND_ENVIRONMENTS):
            self.show_toast(f'Acoustic Environment: {SURROUND_ENVIRONMENTS[idx]["name"]}')

    def _on_surround_changed(self, *_args: Any) -> None:
        if self._syncing_ui:
            return
        sur = self.config.data["surround"]
        sur["virtual_enabled"] = self._sur_virt_sw.get_active()
        sur["environment"] = int(self._sur_env_row.get_selected())
        sur["intensity"] = round(self._sur_int_scale.get_value(), 0)
        sur["balance"] = round(self._bal_scale.get_value(), 0)
        self._sur_int_lbl.set_text(f"{sur['intensity']:.0f}%")
        self._update_balance_label(sur["balance"])
        self._surround_stage.set_active(sur["virtual_enabled"] or self._hw_71_row.get_active())
        self.config.save()
        self.dsp.apply_output_config(self.config.data)

    def _on_speakers_moved(self, speakers: list[dict[str, Any]]) -> None:
        self.config.data["surround"]["speakers"] = speakers
        self.config.save()

    def _on_reset_surround(self, _btn: Gtk.Button) -> None:
        self.config.reset_surround()
        self._load_ui_from_config()
        self.dsp.apply_output_config(self.config.data)
        self.show_toast("Surround settings restored to defaults")

    # -------------------- MICROPHONE HANDLERS --------------------

    def _auto_start_input_dsp(self) -> bool:
        ok, _msg = self.dsp.start_input_dsp(self.config.data)
        self._update_dsp_status_label()
        if not ok:
            self._syncing_ui = True
            self._in_dsp_switch.set_active(False)
            self._syncing_ui = False
        return False

    def _on_in_dsp_toggled(self, row: Adw.SwitchRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        en = row.get_active()
        self.config.data["input"]["dsp_enabled"] = en
        self.config.save()
        if en:
            ok, msg = self.dsp.start_input_dsp(self.config.data)
            self.show_toast(msg)
            if not ok:
                self._syncing_ui = True
                row.set_active(False)
                self._syncing_ui = False
        else:
            self.dsp.stop_input_dsp()
            self.show_toast("Microphone DSP stopped")
        if self.dsp.monitor_running:
            self.dsp.start_monitoring(float(self.config.data["input"].get("monitor_volume", 0.65)))
        self._update_dsp_status_label()

    def _on_monitor_toggled(self, row: Adw.SwitchRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        en = row.get_active()
        self.config.data["input"]["monitor_enabled"] = en
        self.config.save()
        if en:
            vol = float(self.config.data["input"].get("monitor_volume", 0.65))
            ok, msg = self.dsp.start_monitoring(vol)
            self.show_toast(msg)
            if not ok:
                self._syncing_ui = True
                row.set_active(False)
                self._syncing_ui = False
        else:
            self.dsp.stop_monitoring()
            self.show_toast("Microphone monitoring stopped")
        self._update_dsp_status_label()

    def _on_in_param_changed(self, *_args: Any) -> None:
        if self._syncing_ui:
            return
        inp = self.config.data["input"]
        inp["monitor_volume"] = round(self._mon_vol_scale.get_value(), 2)
        self._mon_vol_lbl.set_text(f"{int(round(inp['monitor_volume'] * 100))}%")

        inp["preamp_enabled"] = self._in_pre_sw.get_active()
        inp["preamp_db"] = round(self._in_pre_scale.get_value(), 1)
        self._in_pre_lbl.set_text(f"{inp['preamp_db']:+.1f} dB")

        inp["denoise_enabled"] = self._denoise_sw.get_active()
        inp["noise_gate_enabled"] = self._gate_sw.get_active()
        inp["noise_gate_threshold_db"] = round(self._gate_scale.get_value(), 0)
        self._gate_lbl.set_text(f"{inp['noise_gate_threshold_db']:.0f} dB")

        vm = inp["voice_mod"]
        vm["enabled"] = self._vmod_sw.get_active()
        vm["pitch"] = round(self._pitch_scale.get_value(), 2)
        vm["formant"] = round(self._formant_scale.get_value(), 2)
        vm["formant_preserve"] = self._formant_pres_sw.get_active()
        vm["robot_mode"] = self._robot_sw.get_active()
        self._pitch_lbl.set_text(f"{vm['pitch']:.2f}x")
        self._formant_lbl.set_text(f"{vm['formant']:.2f}x")

        self.config.save()
        self.dsp.apply_input_config(self.config.data)

    def _on_in_filters_changed(self, filters: list[dict[str, Any]]) -> None:
        if self._syncing_ui:
            return
        self.config.data["input"]["filters"] = filters
        self.config.save()
        self.dsp.apply_input_config(self.config.data)

    def _on_input_preset_clicked(self, _btn: Gtk.Button, preset: dict[str, Any]) -> None:
        vm = self.config.data["input"]["voice_mod"]
        vm["active_preset"] = preset["id"]
        vm["enabled"] = bool(preset.get("enabled", True))
        vm["pitch"] = float(preset.get("pitch", 1.0))
        vm["formant"] = float(preset.get("formant", 1.0))
        vm["time_scale"] = float(preset.get("time_scale", 1.0))
        vm["detector"] = int(preset.get("detector", 1))
        vm["formant_preserve"] = bool(preset.get("formant_preserve", True))
        vm["robot_mode"] = bool(preset.get("robot_mode", False))
        self.config.save()
        self._load_ui_from_config()
        self.dsp.apply_input_config(self.config.data)
        self.show_toast(f'Voice preset: "{preset["name"]}"')

    def _on_reset_input(self, _btn: Gtk.Button) -> None:
        was_dsp = self.config.data["input"].get("dsp_enabled", False)
        self.config.reset_input()
        self.config.data["input"]["dsp_enabled"] = was_dsp
        self.config.save()
        self._load_ui_from_config()
        self.dsp.apply_input_config(self.config.data)
        self.show_toast("Microphone settings reset to default")

    # -------------------- PRESET DIALOGS --------------------

    def _open_save_preset_dialog(self, is_input: bool) -> None:
        title = "Save Microphone Preset" if is_input else "Save Headphone Preset"
        dlg = Adw.AlertDialog(heading=title, body="Enter a name for your custom preset:")
        entry = Gtk.Entry(placeholder_text="My Custom Preset...")
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("save", "Save")
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")

        def on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp != "save":
                return
            name = entry.get_text().strip()
            if is_input:
                vm = copy.deepcopy(self.config.data["input"]["voice_mod"])
                ok, msg = self.presets.add_input_preset(name, vm)
            else:
                out = copy.deepcopy(self.config.data["output"])
                ok, msg = self.presets.add_output_preset(name, out)
            if ok:
                self._rebuild_preset_buttons()
                self.show_toast(f'Saved preset "{name}"')
            else:
                self.show_toast(msg)

        dlg.connect("response", on_resp)
        dlg.present(self)

    def _on_delete_preset_clicked(self, _btn: Gtk.Button, pid: str, name: str, is_input: bool) -> None:
        dlg = Adw.AlertDialog(
            heading="Delete Preset?",
            body=f'Are you sure you want to delete preset "{name}"? This cannot be undone.',
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("delete", "Delete")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_resp(_d: Adw.AlertDialog, resp: str) -> None:
            if resp == "delete":
                ok, msg = self.presets.delete_preset(pid, is_input=is_input)
                if ok:
                    self._rebuild_preset_buttons()
                    self.show_toast(f'Deleted preset "{name}"')
                else:
                    self.show_toast(msg)

        dlg.connect("response", on_resp)
        dlg.present(self)

    # -------------------- SETTINGS & LIFECYCLE --------------------

    def _on_app_settings_changed(self, *_args: Any) -> None:
        if self._syncing_ui:
            return
        app = self.config.data["app"]
        app["auto_route_default_sink"] = self._auto_route_sw.get_active()
        app["disable_eq_on_exit"] = self._disable_exit_sw.get_active()
        self.config.save()

    def _on_autostart_toggled(self, row: Adw.SwitchRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        en = row.get_active()
        self.config.data["app"]["start_with_system"] = en
        self.config.save()
        ok = set_autostart(en)
        self.show_toast(
            ("Autostart enabled" if en else "Autostart disabled") if ok else "Failed to update autostart entry"
        )

    def _on_theme_changed(self, row: Adw.ComboRow, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        modes = ["dark", "light", "system"]
        idx = row.get_selected()
        if 0 <= idx < len(modes):
            self.config.data["app"]["theme"] = modes[idx]
            self.config.save()
            self._apply_theme()

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        self.config.save()
        self.dsp.shutdown()
        self.hid.close()
        return False
