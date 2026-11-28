"""
Linux hidraw driver for Akko Verge S9 / S9 Ultra wireless dongle & wired headset.

Enumerates /sys/class/hidraw/* with zero external native library requirements,
communicates directly over /dev/hidrawX with the GTAI 64-byte CRC-16 protocol,
and gracefully reports udev permission issues when /dev/hidrawX is root-only.
"""

from __future__ import annotations

import errno
import os
import select
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import protocol


@dataclass
class DiscoveredDevice:
    hidraw_path: str
    sysfs_path: str
    vid: int
    pid: int
    name: str
    connection_mode: str  # "dongle" or "wired"
    serial: str = ""
    phys: str = ""
    accessible: bool = False
    access_error: str = ""

    @property
    def device_id(self) -> str:
        return f"{self.vid:04X}_{self.pid:04X}"

    @property
    def vid_hex(self) -> str:
        return f"0x{self.vid:04X}"

    @property
    def pid_hex(self) -> str:
        return f"0x{self.pid:04X}"


@dataclass
class HeadsetStatus:
    detected: bool = False
    accessible: bool = False
    access_error: str = ""
    hidraw_path: str = ""
    device_name: str = "Akko Verge S9"
    connection_mode: str = "none"  # "dongle", "wired", "none"
    headset_linked: bool = False
    connection_status: str = "Disconnected"
    vid: str = "0x36EB"
    pid: str = "0x1087"
    serial: str = ""
    rf_address: str = "--:--:--:--:--:--"
    rf_qos: str = "--"
    firmware_version: str = "Unknown"
    battery_percentage: int = 0
    battery_status: str = "Unknown"
    sleep_minutes: int = 30
    sleep_seconds: int = 1800
    mode_7_1: bool = False
    sound_effect_mode: int = 0
    hardware_eq: list[int] = field(default_factory=lambda: [0] * 10)
    last_updated: float = 0.0


def _parse_uevent(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                result[k.strip()] = v.strip()
    except OSError:
        pass
    return result


def discover_devices() -> list[DiscoveredDevice]:
    """Scan /sys/class/hidraw/* for Akko Verge S9 / S9 Ultra HID interfaces."""
    devices: list[DiscoveredDevice] = []
    sys_hidraw = Path("/sys/class/hidraw")
    if not sys_hidraw.exists():
        return devices

    for entry in sorted(sys_hidraw.iterdir()):
        uevent = _parse_uevent(entry / "device" / "uevent")
        hid_id = uevent.get("HID_ID", "")
        # Format: BBBB:VVVVVVVV:PPPPPPPP
        parts = hid_id.split(":")
        if len(parts) != 3:
            continue
        try:
            vid = int(parts[1], 16)
            pid = int(parts[2], 16)
        except ValueError:
            continue

        if vid != protocol.VENDOR_ID or pid not in protocol.SUPPORTED_PIDS:
            continue

        dev_path = f"/dev/{entry.name}"
        friendly_name, mode = protocol.SUPPORTED_PIDS[pid]
        hw_name = uevent.get("HID_NAME", "").strip()
        if hw_name:
            friendly_name = f"{friendly_name}"

        accessible = False
        access_error = ""
        if os.path.exists(dev_path):
            try:
                fd = os.open(dev_path, os.O_RDWR | os.O_NONBLOCK)
                os.close(fd)
                accessible = True
            except OSError as exc:
                if exc.errno == errno.EACCES:
                    access_error = f"Permission denied opening {dev_path}. Install the udev rule to enable direct hardware control."
                else:
                    access_error = str(exc)
        else:
            access_error = f"Device node {dev_path} not present inside sandbox."

        devices.append(
            DiscoveredDevice(
                hidraw_path=dev_path,
                sysfs_path=str(entry),
                vid=vid,
                pid=pid,
                name=friendly_name,
                connection_mode=mode,
                serial=uevent.get("HID_UNIQ", ""),
                phys=uevent.get("HID_PHYS", ""),
                accessible=accessible,
                access_error=access_error,
            )
        )
    return devices


class AkkoHeadsetDriver:
    """Thread-safe USB HID controller for Akko Verge S9 / S9 Ultra."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._fd: Optional[int] = None
        self._device: Optional[DiscoveredDevice] = None
        self._initialized: bool = False

    @property
    def device(self) -> Optional[DiscoveredDevice]:
        return self._device

    @property
    def is_open(self) -> bool:
        return self._fd is not None

    def open(self, device: Optional[DiscoveredDevice] = None) -> tuple[bool, str]:
        with self._lock:
            self.close()
            if device is None:
                found = discover_devices()
                if not found:
                    return False, "No Akko Verge S9 headset or dongle found."
                device = found[0]

            self._device = device
            if not device.accessible:
                return False, device.access_error or f"Cannot access {device.hidraw_path}"

            try:
                self._fd = os.open(device.hidraw_path, os.O_RDWR | os.O_NONBLOCK)
            except OSError as exc:
                self._fd = None
                return False, f"Failed to open {device.hidraw_path}: {exc}"

            self._initialized = True
            return True, "Connected"

    def close(self) -> None:
        with self._lock:
            if self._fd is not None:
                try:
                    os.close(self._fd)
                except OSError:
                    pass
                self._fd = None
            self._initialized = False

    def _drain_input(self) -> None:
        if self._fd is None:
            return
        while True:
            r, _, _ = select.select([self._fd], [], [], 0.0)
            if not r:
                break
            try:
                os.read(self._fd, 128)
            except OSError:
                break

    def _transfer(
        self,
        packet: bytes,
        expected_cmd: int,
        expected_sub: int = 0x01,
        retries: int = 5,
        timeout_s: float = 0.15,
        write_once: bool = False,
        pre_delay_s: float = 0.01,
    ) -> Optional[protocol.ParsedResponse]:
        with self._lock:
            if self._fd is None:
                ok, _ = self.open()
                if not ok or self._fd is None:
                    return None

            if write_once:
                # Matches AKKO-Audio Set7_1Mode/SetSoundEffectMode: write once, then poll read up to N times
                self._drain_input()
                if pre_delay_s > 0:
                    time.sleep(pre_delay_s)
                try:
                    written = os.write(self._fd, packet)
                    if written <= 0:
                        return None
                except OSError:
                    self.close()
                    return None

                for _ in range(max(1, retries)):
                    deadline = time.monotonic() + timeout_s
                    while time.monotonic() < deadline:
                        rem = max(0.01, deadline - time.monotonic())
                        r, _, _ = select.select([self._fd], [], [], rem)
                        if not r:
                            break
                        try:
                            raw = os.read(self._fd, protocol.PACKET_SIZE)
                        except OSError:
                            self.close()
                            return None
                        parsed = protocol.parse_response(raw, expected_cmd=expected_cmd, expected_sub=expected_sub)
                        if parsed is not None:
                            return parsed
                    time.sleep(0.01)
                return None

            for _ in range(retries):
                self._drain_input()
                if pre_delay_s > 0:
                    time.sleep(pre_delay_s)
                try:
                    written = os.write(self._fd, packet)
                    if written <= 0:
                        continue
                except OSError:
                    self.close()
                    return None

                deadline = time.monotonic() + timeout_s
                while time.monotonic() < deadline:
                    rem = max(0.01, deadline - time.monotonic())
                    r, _, _ = select.select([self._fd], [], [], rem)
                    if not r:
                        break
                    try:
                        raw = os.read(self._fd, protocol.PACKET_SIZE)
                    except OSError:
                        self.close()
                        return None
                    parsed = protocol.parse_response(raw, expected_cmd=expected_cmd, expected_sub=expected_sub)
                    if parsed is not None:
                        return parsed
                time.sleep(0.01)
            return None

    def get_connection_state(self) -> Optional[bool]:
        resp = self._transfer(protocol.build_get_connection_state(), protocol.Command.GET_CONNECTION_STATE)
        if resp is None:
            return None
        if resp.disconnected:
            return False
        if resp.ok:
            return resp.payload[0] != 0
        return None

    def get_battery(self) -> Optional[tuple[int, str]]:
        resp = self._transfer(protocol.build_get_battery(), protocol.Command.GET_BATTERY)
        if resp is None:
            return None
        return protocol.parse_battery(resp)

    def get_firmware(self) -> Optional[tuple[int, int, str]]:
        resp = self._transfer(protocol.build_get_firmware(), protocol.Command.GET_FIRMWARE)
        if resp is None:
            return None
        return protocol.parse_firmware(resp)

    def get_rf_address(self) -> Optional[str]:
        resp = self._transfer(protocol.build_get_rf_address(), protocol.Command.GET_RF_ADDRESS)
        if resp is None:
            return None
        return protocol.parse_rf_address(resp)

    def get_rf_qos(self) -> Optional[str]:
        resp = self._transfer(protocol.build_get_rf_qos(), protocol.Command.GET_RF_QOS, retries=2)
        if resp is None or not resp.ok:
            return None
        # Format non-zero telemetry bytes cleanly
        raw = resp.payload[:12]
        if any(raw):
            rssi = raw[0] if raw[0] < 128 else raw[0] - 256
            return f"{rssi} dBm" if raw[0] != 0 else "Good"
        return "Good"

    def get_sleep_duration(self) -> Optional[tuple[int, int]]:
        resp = self._transfer(protocol.build_get_sleep_duration(), protocol.Command.GET_SLEEP_DURATION)
        if resp is None:
            return None
        return protocol.parse_sleep_duration(resp)

    def set_sleep_duration(self, minutes: int) -> bool:
        resp = self._transfer(
            protocol.build_set_sleep_duration(minutes),
            protocol.Command.SET_SLEEP_DURATION,
            retries=10,
            timeout_s=0.20,
            write_once=True,
        )
        return resp is not None and resp.ok

    def get_7_1_mode(self) -> Optional[bool]:
        resp = self._transfer(protocol.build_get_7_1_mode(), protocol.Command.GET_7_1_MODE)
        if resp is None or not resp.ok:
            return None
        return resp.payload[0] == 1

    def set_7_1_mode(self, enabled: bool) -> bool:
        resp = self._transfer(
            protocol.build_set_7_1_mode(enabled),
            protocol.Command.SET_7_1_MODE,
            retries=10,
            timeout_s=0.20,
            write_once=True,
            pre_delay_s=0.05,
        )
        return resp is not None and resp.ok

    def get_sound_effect_mode(self) -> Optional[int]:
        resp = self._transfer(protocol.build_get_sound_effect_mode(), protocol.Command.GET_SOUND_EFFECT_MODE)
        if resp is None or not resp.ok:
            return None
        return int(resp.payload[0])

    def set_sound_effect_mode(self, mode: int) -> bool:
        resp = self._transfer(
            protocol.build_set_sound_effect_mode(mode),
            protocol.Command.SET_SOUND_EFFECT_MODE,
            retries=10,
            timeout_s=0.20,
            write_once=True,
            pre_delay_s=0.05,
        )
        return resp is not None and resp.ok

    def get_hardware_eq(self) -> Optional[list[int]]:
        resp = self._transfer(protocol.build_get_hardware_eq(), protocol.Command.GET_HARDWARE_EQ)
        if resp is None:
            return None
        return protocol.parse_hardware_eq(resp)

    def set_hardware_eq(self, gains_db: list[int | float]) -> bool:
        pkt = protocol.build_set_hardware_eq(gains_db)
        resp = self._transfer(
            pkt,
            protocol.Command.SET_HARDWARE_EQ,
            retries=10,
            timeout_s=0.20,
            write_once=True,
        )
        return resp is not None and resp.ok

    def poll_status(self) -> HeadsetStatus:
        """Discover and query all hardware status fields safely."""
        with self._lock:
            devices = discover_devices()
            if not devices:
                self.close()
                return HeadsetStatus(detected=False, connection_status="Not Connected")

            dev = devices[0]
            status = HeadsetStatus(
                detected=True,
                accessible=dev.accessible,
                access_error=dev.access_error,
                hidraw_path=dev.hidraw_path,
                device_name=dev.name,
                connection_mode=dev.connection_mode,
                vid=dev.vid_hex,
                pid=dev.pid_hex,
                serial=dev.serial or "N/A",
                last_updated=time.time(),
            )

            if not dev.accessible:
                status.connection_status = "Permission Required (udev)"
                return status

            if self._fd is None or self._device is None or self._device.hidraw_path != dev.hidraw_path:
                ok, err = self.open(dev)
                if not ok:
                    status.accessible = False
                    status.access_error = err
                    status.connection_status = "Error"
                    return status

            # Query connection state
            conn = self.get_connection_state()
            if conn is True:
                status.headset_linked = True
                status.connection_status = "Connected"
            elif conn is False:
                status.headset_linked = False
                status.connection_status = "Dongle Ready (Headset Off)"
            else:
                # Some firmware revisions answer battery directly even if 0x10 isn't supported
                status.headset_linked = True
                status.connection_status = "Connected"

            fw = self.get_firmware()
            if fw is not None:
                status.firmware_version = fw[2]

            mac = self.get_rf_address()
            if mac is not None:
                status.rf_address = mac

            qos = self.get_rf_qos()
            if qos is not None:
                status.rf_qos = qos

            batt = self.get_battery()
            if batt is not None:
                status.battery_percentage, status.battery_status = batt
                if status.battery_status == "Disconnected":
                    status.headset_linked = False
                    status.connection_status = "Dongle Ready (Headset Off)"
                elif status.battery_percentage > 0:
                    status.headset_linked = True
                    status.connection_status = "Connected"

            sleep = self.get_sleep_duration()
            if sleep is not None:
                status.sleep_seconds, status.sleep_minutes = sleep

            m71 = self.get_7_1_mode()
            if m71 is not None:
                status.mode_7_1 = m71

            sfx = self.get_sound_effect_mode()
            if sfx is not None:
                status.sound_effect_mode = sfx

            hweq = self.get_hardware_eq()
            if hweq is not None:
                status.hardware_eq = hweq

            return status
