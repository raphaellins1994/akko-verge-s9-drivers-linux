"""
PipeWire + GStreamer real-time audio DSP engine for Akko Verge S9 / S9 Ultra.

Replaces the Windows Equalizer APO (GTAIAPO.dll) with native Linux PipeWire
virtual audio devices + real-time GStreamer/LADSPA DSP pipelines:
- Output pipeline: Virtual Sink "Akko Verge S9 (DSP Audio)" -> akko_output_dsp
  (PreAmp, 10-band Graphic EQ, 8 Parametric Biquad Filters, 7.1 Virtual Surround
  Spatializer & Channel Balance) -> Akko S9 Hardware Sink.
- Input pipeline: Akko S9 Hardware Mic -> WebRTC AI Noise Reduction (webrtcdsp)
  -> akko_mic_dsp (Mic PreAmp, Noise Gate, 4 Parametric Filters, Voice Modulation)
  -> Virtual Source "Akko Verge S9 (DSP Mic)" + optional low-latency Microphone
  Monitoring (Sidetone) to Akko S9 Hardware Sink.
"""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path
from typing import Any, Optional

from .presets import FILTER_TYPES

VIRTUAL_SINK_NAME = "akko_verge_s9_dsp_sink"
VIRTUAL_MIC_SINK_NAME = "akko_verge_s9_dsp_mic_sink"
VIRTUAL_MIC_SOURCE_NAME = "akko_verge_s9_dsp_mic"

EQ_PROP_NAMES = [
    "eq-31", "eq-63", "eq-125", "eq-250", "eq-500",
    "eq-1000", "eq-2000", "eq-4000", "eq-8000", "eq-16000",
]


def _ensure_ladspa_path() -> Optional[Path]:
    """Locate akko_s9_dsp.so and add its directory to LADSPA_PATH before Gst.init()."""
    candidates = [
        Path("/app/lib/ladspa"),
        Path(__file__).resolve().parent.parent.parent / "dsp",
        Path(__file__).resolve().parent / "ladspa",
        Path("/usr/local/lib/ladspa"),
        Path("/usr/lib/ladspa"),
        Path("/usr/lib64/ladspa"),
    ]
    found_dir: Optional[Path] = None
    for d in candidates:
        if (d / "akko_s9_dsp.so").exists():
            found_dir = d
            break
    if found_dir is not None:
        cur = os.environ.get("LADSPA_PATH", "")
        parts = [p for p in cur.split(":") if p]
        if str(found_dir) not in parts:
            parts.insert(0, str(found_dir))
            os.environ["LADSPA_PATH"] = ":".join(parts)
    return found_dir


def _run_pactl(*args: str) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            ["pactl", *args],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        return proc.returncode == 0, proc.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


def find_akko_audio_nodes() -> tuple[Optional[str], Optional[str]]:
    """Find Akko Verge S9 PipeWire/PulseAudio hardware sink & source names."""
    sink_name: Optional[str] = None
    source_name: Optional[str] = None

    ok, out = _run_pactl("list", "short", "sinks")
    if ok:
        for line in out.splitlines():
            cols = line.split("\t")
            if len(cols) >= 2:
                name = cols[1]
                if "Akko" in name or "GTAI" in name or "36eb" in name.lower():
                    if VIRTUAL_SINK_NAME not in name and VIRTUAL_MIC_SINK_NAME not in name:
                        sink_name = name
                        break

    ok, out = _run_pactl("list", "short", "sources")
    if ok:
        for line in out.splitlines():
            cols = line.split("\t")
            if len(cols) >= 2:
                name = cols[1]
                if ".monitor" in name:
                    continue
                if "Akko" in name or "GTAI" in name or "36eb" in name.lower():
                    if VIRTUAL_MIC_SOURCE_NAME not in name:
                        source_name = name
                        break

    return sink_name, source_name


def get_default_audio_nodes() -> tuple[Optional[str], Optional[str]]:
    """Fallback to system default sink and source if Akko audio node is absent."""
    ok1, sink = _run_pactl("get-default-sink")
    ok2, src = _run_pactl("get-default-source")
    return (sink if ok1 and sink else None, src if ok2 and src else None)


class AudioDSPEngine:
    """Manages PipeWire virtual devices and live GStreamer DSP pipelines."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._gst_ready = False
        self._Gst: Any = None
        self._ladspa_dir = _ensure_ladspa_path()

        self._out_module_id: Optional[str] = None
        self._mic_sink_module_id: Optional[str] = None
        self._mic_remap_module_id: Optional[str] = None

        self._out_pipeline: Any = None
        self._out_dsp_elem: Any = None

        self._mic_pipeline: Any = None
        self._mic_dsp_elem: Any = None
        self._mic_denoise_elem: Any = None
        self._monitor_vol_elem: Any = None
        self._monitor_pipeline: Any = None

        self._hw_sink: Optional[str] = None
        self._hw_source: Optional[str] = None
        self._last_error: str = ""
        self._output_running: bool = False
        self._input_running: bool = False
        self._monitor_running: bool = False

    def _init_gst(self) -> bool:
        if self._gst_ready:
            return True
        _ensure_ladspa_path()
        try:
            import gi
            gi.require_version("Gst", "1.0")
            from gi.repository import Gst
            Gst.init(None)
            self._Gst = Gst
            self._gst_ready = True
            return True
        except Exception as exc:
            self._last_error = f"GStreamer init failed: {exc}"
            return False

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def output_running(self) -> bool:
        return self._output_running

    @property
    def input_running(self) -> bool:
        return self._input_running

    @property
    def monitor_running(self) -> bool:
        return self._monitor_running

    @property
    def hw_sink(self) -> Optional[str]:
        return self._hw_sink

    @property
    def hw_source(self) -> Optional[str]:
        return self._hw_source

    def refresh_audio_nodes(self) -> tuple[Optional[str], Optional[str]]:
        sink, src = find_akko_audio_nodes()
        self._hw_sink = sink
        self._hw_source = src
        return sink, src

    def _cleanup_stale_modules(self, target_name: str) -> None:
        ok, out = _run_pactl("list", "short", "modules")
        if not ok:
            return
        for line in out.splitlines():
            cols = line.split("\t")
            if len(cols) >= 3 and target_name in cols[2]:
                _run_pactl("unload-module", cols[0])

    # -------------------- OUTPUT DSP PIPELINE --------------------

    def start_output_dsp(self, cfg: dict[str, Any], set_as_default: bool = True) -> tuple[bool, str]:
        with self._lock:
            self.stop_output_dsp()
            if not self._init_gst():
                return False, self._last_error

            sink, _ = self.refresh_audio_nodes()
            if not sink:
                # Fallback to default sink so DSP works even in test/offline mode
                sink, _ = get_default_audio_nodes()
                if sink == VIRTUAL_SINK_NAME:
                    sink = None
            if not sink:
                return False, "No audio output sink found."
            self._hw_sink = sink

            self._cleanup_stale_modules(VIRTUAL_SINK_NAME)
            ok, mod_id = _run_pactl(
                "load-module",
                "module-null-sink",
                f"sink_name={VIRTUAL_SINK_NAME}",
                'sink_properties=device.description="Akko Verge S9 (DSP Audio)"',
                "rate=48000",
                "channels=2",
            )
            if not ok or not mod_id.isdigit():
                self._last_error = f"Failed to create PipeWire virtual sink: {mod_id}"
                return False, self._last_error
            self._out_module_id = mod_id

            Gst = self._Gst
            dsp_factory = "ladspa-akko-s9-dsp-so-akko-output-dsp"
            has_custom = Gst.ElementFactory.find(dsp_factory) is not None

            if has_custom:
                pipe_desc = (
                    f'pulsesrc device="{VIRTUAL_SINK_NAME}.monitor" latency-time=10000 buffer-time=40000 ! '
                    f'audioconvert ! audioresample ! '
                    f'audio/x-raw,format=F32LE,rate=48000,channels=2,layout=interleaved ! '
                    f'{dsp_factory} name=out_dsp ! '
                    f'audioconvert ! '
                    f'pulsesink device="{sink}" latency-time=10000 buffer-time=40000 sync=false'
                )
            else:
                pipe_desc = (
                    f'pulsesrc device="{VIRTUAL_SINK_NAME}.monitor" latency-time=10000 buffer-time=40000 ! '
                    f'audio/x-raw,format=F32LE,rate=48000,channels=2 ! '
                    f'equalizer-10bands name=out_eq ! '
                    f'audioconvert ! '
                    f'pulsesink device="{sink}" latency-time=10000 buffer-time=40000 sync=false'
                )

            try:
                pipeline = Gst.parse_launch(pipe_desc)
            except Exception as exc:
                self.stop_output_dsp()
                self._last_error = f"Output DSP pipeline error: {exc}"
                return False, self._last_error

            self._out_pipeline = pipeline
            self._out_dsp_elem = pipeline.get_by_name("out_dsp") or pipeline.get_by_name("out_eq")
            self.apply_output_config(cfg)

            ret = pipeline.set_state(Gst.State.PLAYING)
            if ret == Gst.StateChangeReturn.FAILURE:
                self.stop_output_dsp()
                self._last_error = "Failed to start Output DSP pipeline."
                return False, self._last_error

            self._output_running = True
            if set_as_default:
                _run_pactl("set-default-sink", VIRTUAL_SINK_NAME)
            return True, f"Output DSP active → {sink}"

    def stop_output_dsp(self) -> None:
        with self._lock:
            if self._out_pipeline is not None:
                try:
                    self._out_pipeline.set_state(self._Gst.State.NULL)
                except Exception:
                    pass
                self._out_pipeline = None
                self._out_dsp_elem = None
            if self._out_module_id:
                if self._hw_sink:
                    _run_pactl("set-default-sink", self._hw_sink)
                _run_pactl("unload-module", self._out_module_id)
                self._out_module_id = None
            self._output_running = False

    def apply_output_config(self, cfg: dict[str, Any]) -> None:
        """Apply PreAmp, 10-band EQ, parametric filters, and surround settings live."""
        with self._lock:
            elem = self._out_dsp_elem
            if elem is None:
                return
            out_cfg = cfg.get("output", {})
            sur_cfg = cfg.get("surround", {})

            if elem.get_name() == "out_dsp":
                elem.set_property("preamp-en", bool(out_cfg.get("preamp_enabled", False)))
                elem.set_property("preamp-db", float(out_cfg.get("preamp_db", 0.0)))
                elem.set_property("eq-en", bool(out_cfg.get("eq_enabled", True)))
                bands = out_cfg.get("eq_bands", [0.0] * 10)
                for idx, prop in enumerate(EQ_PROP_NAMES):
                    val = float(bands[idx]) if idx < len(bands) else 0.0
                    elem.set_property(prop, max(-12.0, min(12.0, val)))

                # Surround & Channel Balance
                elem.set_property("surround-en", bool(sur_cfg.get("virtual_enabled", False)))
                elem.set_property("surround-env", int(sur_cfg.get("environment", 1)))
                elem.set_property("surround-int", float(sur_cfg.get("intensity", 70.0)))
                elem.set_property("balance", float(sur_cfg.get("balance", 0.0)))

                # Up to 8 parametric filters
                filters = out_cfg.get("filters", [])
                for i in range(8):
                    if i < len(filters):
                        f = filters[i]
                        ftype = f.get("filterType", "PK")
                        type_idx = FILTER_TYPES.index(ftype) if ftype in FILTER_TYPES else 1
                        elem.set_property(f"f{i}-en", bool(f.get("enabled", True)))
                        elem.set_property(f"f{i}-type", type_idx)
                        elem.set_property(f"f{i}-freq", float(max(20.0, min(20000.0, f.get("frequency", 1000.0)))))
                        elem.set_property(f"f{i}-gain", float(max(-20.0, min(20.0, f.get("gain", 0.0)))))
                        elem.set_property(f"f{i}-q", float(max(0.1, min(10.0, f.get("qValue", 1.0)))))
                    else:
                        elem.set_property(f"f{i}-en", False)
            else:
                # Fallback GStreamer equalizer-10bands
                bands = out_cfg.get("eq_bands", [0.0] * 10)
                en = bool(out_cfg.get("eq_enabled", True))
                for i in range(10):
                    val = float(bands[i]) if (en and i < len(bands)) else 0.0
                    elem.set_property(f"band{i}", max(-12.0, min(12.0, val)))

    # -------------------- INPUT (MIC) DSP PIPELINE --------------------

    def start_input_dsp(self, cfg: dict[str, Any]) -> tuple[bool, str]:
        with self._lock:
            self.stop_input_dsp()
            if not self._init_gst():
                return False, self._last_error

            _, src = self.refresh_audio_nodes()
            if not src:
                _, src = get_default_audio_nodes()
                if src and VIRTUAL_MIC_SOURCE_NAME in src:
                    src = None
            if not src:
                return False, "No microphone source found."
            self._hw_source = src

            self._cleanup_stale_modules(VIRTUAL_MIC_SINK_NAME)
            self._cleanup_stale_modules(VIRTUAL_MIC_SOURCE_NAME)

            ok1, mod1 = _run_pactl(
                "load-module",
                "module-null-sink",
                f"sink_name={VIRTUAL_MIC_SINK_NAME}",
                'sink_properties=device.description="Akko Verge S9 Mic Bus"',
                "rate=48000",
                "channels=1",
            )
            if not ok1 or not mod1.isdigit():
                self._last_error = f"Failed to create mic bus: {mod1}"
                return False, self._last_error
            self._mic_sink_module_id = mod1

            ok2, mod2 = _run_pactl(
                "load-module",
                "module-remap-source",
                f"master={VIRTUAL_MIC_SINK_NAME}.monitor",
                f"source_name={VIRTUAL_MIC_SOURCE_NAME}",
                'source_properties=device.description="Akko Verge S9 (DSP Microphone)"',
            )
            if ok2 and mod2.isdigit():
                self._mic_remap_module_id = mod2

            Gst = self._Gst
            mic_factory = "ladspa-akko-s9-dsp-so-akko-mic-dsp"
            has_custom = Gst.ElementFactory.find(mic_factory) is not None
            has_webrtc = Gst.ElementFactory.find("webrtcdsp") is not None

            chain = [
                f'pulsesrc device="{src}" latency-time=10000 buffer-time=40000',
                "audioconvert",
                "audioresample",
                "audio/x-raw,rate=48000,channels=1",
            ]
            if has_webrtc:
                chain.append("audio/x-raw,format=F32LE,rate=48000,channels=1,layout=non-interleaved")
                chain.append("webrtcdsp name=mic_denoise echo-cancel=false gain-control=false noise-suppression=false noise-suppression-level=high")
                chain.append("audioconvert")
            if has_custom:
                chain.append("audio/x-raw,format=F32LE,rate=48000,channels=1,layout=interleaved")
                chain.append(f"{mic_factory} name=mic_dsp")
            chain.append("audioconvert")
            chain.append(f'pulsesink device="{VIRTUAL_MIC_SINK_NAME}" latency-time=10000 buffer-time=40000 sync=false')

            try:
                pipeline = Gst.parse_launch(" ! ".join(chain))
            except Exception as exc:
                self.stop_input_dsp()
                self._last_error = f"Mic DSP pipeline error: {exc}"
                return False, self._last_error

            self._mic_pipeline = pipeline
            self._mic_dsp_elem = pipeline.get_by_name("mic_dsp")
            self._mic_denoise_elem = pipeline.get_by_name("mic_denoise")
            self.apply_input_config(cfg)

            ret = pipeline.set_state(Gst.State.PLAYING)
            if ret == Gst.StateChangeReturn.FAILURE:
                self.stop_input_dsp()
                self._last_error = "Failed to start Mic DSP pipeline."
                return False, self._last_error

            self._input_running = True
            return True, f"Mic DSP active ← {src}"

    def stop_input_dsp(self) -> None:
        with self._lock:
            if self._mic_pipeline is not None:
                try:
                    self._mic_pipeline.set_state(self._Gst.State.NULL)
                except Exception:
                    pass
                self._mic_pipeline = None
                self._mic_dsp_elem = None
                self._mic_denoise_elem = None
            if self._mic_remap_module_id:
                _run_pactl("unload-module", self._mic_remap_module_id)
                self._mic_remap_module_id = None
            if self._mic_sink_module_id:
                _run_pactl("unload-module", self._mic_sink_module_id)
                self._mic_sink_module_id = None
            self._input_running = False

    def apply_input_config(self, cfg: dict[str, Any]) -> None:
        with self._lock:
            in_cfg = cfg.get("input", {})
            if self._mic_denoise_elem is not None:
                self._mic_denoise_elem.set_property(
                    "noise-suppression", bool(in_cfg.get("denoise_enabled", False))
                )
            elem = self._mic_dsp_elem
            if elem is not None:
                elem.set_property("preamp-en", bool(in_cfg.get("preamp_enabled", False)))
                elem.set_property("preamp-db", float(in_cfg.get("preamp_db", 0.0)))
                elem.set_property("gate-en", bool(in_cfg.get("noise_gate_enabled", False)))
                elem.set_property("gate-thresh-db", float(in_cfg.get("noise_gate_threshold_db", -40.0)))

                vmod = in_cfg.get("voice_mod", {})
                elem.set_property("vmod-en", bool(vmod.get("enabled", False)))
                elem.set_property("vmod-pitch", float(max(0.4, min(3.0, vmod.get("pitch", 1.0)))))
                elem.set_property("vmod-formant", float(max(0.25, min(2.0, vmod.get("formant", 1.0)))))
                elem.set_property("vmod-preserve", bool(vmod.get("formant_preserve", True)))
                elem.set_property("vmod-robot", bool(vmod.get("robot_mode", False)))

                filters = in_cfg.get("filters", [])
                for i in range(4):
                    if i < len(filters):
                        f = filters[i]
                        ftype = f.get("filterType", "PK")
                        type_idx = FILTER_TYPES.index(ftype) if ftype in FILTER_TYPES else 1
                        elem.set_property(f"f{i}-en", bool(f.get("enabled", True)))
                        elem.set_property(f"f{i}-type", type_idx)
                        elem.set_property(f"f{i}-freq", float(max(20.0, min(20000.0, f.get("frequency", 1000.0)))))
                        elem.set_property(f"f{i}-gain", float(max(-20.0, min(20.0, f.get("gain", 0.0)))))
                        elem.set_property(f"f{i}-q", float(max(0.1, min(10.0, f.get("qValue", 1.0)))))
                    else:
                        elem.set_property(f"f{i}-en", False)

            if self._monitor_vol_elem is not None:
                vol = float(max(0.0, min(1.5, in_cfg.get("monitor_volume", 0.65))))
                self._monitor_vol_elem.set_property("volume", vol)

    def get_mic_level_db(self) -> float:
        """Read current microphone RMS level in dB (-80..0) from live DSP."""
        with self._lock:
            if self._mic_dsp_elem is not None:
                try:
                    return float(self._mic_dsp_elem.get_property("level-out-db"))
                except Exception:
                    pass
            return -80.0

    # -------------------- MICROPHONE MONITORING (SIDETONE) --------------------

    def start_monitoring(self, volume: float = 0.65) -> tuple[bool, str]:
        with self._lock:
            self.stop_monitoring()
            if not self._init_gst():
                return False, self._last_error

            sink, src = self.refresh_audio_nodes()
            if not sink:
                sink, _ = get_default_audio_nodes()
            if not src:
                _, src = get_default_audio_nodes()
            if not sink or not src:
                return False, "Missing audio sink or microphone source for monitoring."

            # Monitor processed mic if input DSP is running, otherwise raw Akko mic
            mon_src = f"{VIRTUAL_MIC_SINK_NAME}.monitor" if self._input_running else src

            pipe_desc = (
                f'pulsesrc device="{mon_src}" latency-time=8000 buffer-time=24000 ! '
                f'audioconvert ! volume name=mon_vol volume={max(0.0, min(1.5, volume)):.2f} ! '
                f'pulsesink device="{sink}" latency-time=8000 buffer-time=24000 sync=false'
            )
            try:
                pipeline = self._Gst.parse_launch(pipe_desc)
            except Exception as exc:
                return False, f"Monitoring pipeline error: {exc}"

            self._monitor_pipeline = pipeline
            self._monitor_vol_elem = pipeline.get_by_name("mon_vol")
            ret = pipeline.set_state(self._Gst.State.PLAYING)
            if ret == self._Gst.StateChangeReturn.FAILURE:
                self.stop_monitoring()
                return False, "Failed to start microphone monitoring."
            self._monitor_running = True
            return True, "Microphone monitoring active"

    def stop_monitoring(self) -> None:
        with self._lock:
            if self._monitor_pipeline is not None:
                try:
                    self._monitor_pipeline.set_state(self._Gst.State.NULL)
                except Exception:
                    pass
                self._monitor_pipeline = None
                self._monitor_vol_elem = None
            self._monitor_running = False

    def shutdown(self) -> None:
        self.stop_monitoring()
        self.stop_input_dsp()
        self.stop_output_dsp()
