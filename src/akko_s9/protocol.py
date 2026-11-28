"""
USB HID binary protocol implementation for Akko Verge S9 / S9 Ultra headsets.

Reverse-engineered from Akko Sound Studio (GTAI controller_id=2):
- Vendor ID:  0x36EB (GTAI)
- Product ID: 0x1087 (Akko S9 Ultra 2.4GHz Wireless Dongle, device_type=11)
- Product ID: 0x0087 (Akko S9 Ultra Wired USB Headset, device_type=7)
- HID Report: Report ID 0x02, 64 bytes total (1 byte Report ID + 63 bytes payload)
- Checksum:   CRC-16 over bytes 0..61 with init=0xFFFF, right-shift poly=0x8005,
              stored big-endian in bytes 62..63.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Sequence

VENDOR_ID = 0x36EB
PID_WIRED = 0x0087
PID_DONGLE = 0x1087
SUPPORTED_PIDS = {
    PID_DONGLE: ("Akko Verge S9 (2.4GHz Dongle)", "dongle"),
    PID_WIRED: ("Akko Verge S9 (Wired USB)", "wired"),
}

REPORT_ID = 0x02
PACKET_SIZE = 64

EQ_FREQUENCIES = [31, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
SLEEP_OPTIONS_MINUTES = [30, 60, 120, 180]


class Command(IntEnum):
    """HID command IDs for the GTAI Akko S9 controller."""
    INIT_HANDSHAKE = 0x01
    ENTER_DFU = 0x02
    AUTH_CHALLENGE = 0x03
    SET_PAIR_ADDR = 0x04
    GET_CONNECTION_STATE = 0x10
    INIT_COMMIT = 0x11
    GET_BATTERY = 0x12
    GET_RF_QOS = 0x13
    SET_RF_QOS = 0x14
    GET_RF_ADDRESS = 0x15
    GET_FIRMWARE = 0x16
    SET_SLEEP_DURATION = 0x17
    GET_SLEEP_DURATION = 0x18
    SET_HARDWARE_EQ = 0x30
    GET_HARDWARE_EQ = 0x31
    SET_7_1_MODE = 0x34
    GET_7_1_MODE = 0x35
    SET_SOUND_EFFECT_MODE = 0x36
    GET_SOUND_EFFECT_MODE = 0x37


class ResponseStatus(IntEnum):
    OK = 0x00
    ERROR = 0x01
    DISCONNECTED = 0x02


def crc16_akko(data: bytes | bytearray) -> int:
    """Compute Akko GTAI CRC-16 (init=0xFFFF, LSB-first shift, poly=0x8005)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x8005
            else:
                crc >>= 1
    return crc & 0xFFFF


def build_packet(
    cmd: int,
    sub: int = 0x01,
    payload: bytes | Sequence[int] = b"",
    report_id: int = REPORT_ID,
) -> bytes:
    """Build a 64-byte HID output packet with big-endian CRC-16 at bytes 62..63."""
    buf = bytearray(PACKET_SIZE)
    buf[0] = report_id & 0xFF
    buf[1] = cmd & 0xFF
    buf[2] = sub & 0xFF
    buf[3] = 0x00
    if payload:
        end = min(4 + len(payload), PACKET_SIZE - 2)
        buf[4:end] = bytes(payload[: end - 4])
    crc = crc16_akko(buf[: PACKET_SIZE - 2])
    buf[PACKET_SIZE - 2] = (crc >> 8) & 0xFF
    buf[PACKET_SIZE - 1] = crc & 0xFF
    return bytes(buf)


def verify_packet_crc(pkt: bytes | bytearray) -> bool:
    """Verify the big-endian CRC-16 in bytes 62..63 of a 64-byte packet."""
    if len(pkt) < PACKET_SIZE:
        return False
    expected = crc16_akko(pkt[: PACKET_SIZE - 2])
    actual = (pkt[PACKET_SIZE - 2] << 8) | pkt[PACKET_SIZE - 1]
    return expected == actual


def build_init_packets() -> tuple[bytes, bytes]:
    """Build the two-stage handshake packets (cmd 0x01, then cmd 0x11)."""
    return (
        build_packet(Command.INIT_HANDSHAKE, sub=0x00),
        build_packet(Command.INIT_COMMIT, sub=0x00),
    )


def build_get_connection_state() -> bytes:
    return build_packet(Command.GET_CONNECTION_STATE, sub=0x01)


def build_get_battery() -> bytes:
    return build_packet(Command.GET_BATTERY, sub=0x01)


def build_get_firmware() -> bytes:
    return build_packet(Command.GET_FIRMWARE, sub=0x01)


def build_get_rf_address() -> bytes:
    return build_packet(Command.GET_RF_ADDRESS, sub=0x01)


def build_get_rf_qos() -> bytes:
    return build_packet(Command.GET_RF_QOS, sub=0x01)


def build_get_sleep_duration() -> bytes:
    return build_packet(Command.GET_SLEEP_DURATION, sub=0x01)


def build_set_sleep_duration(minutes: int) -> bytes:
    """Encode sleep duration in seconds as uint16 big-endian at bytes 4..5."""
    seconds = max(0, min(65535, int(minutes) * 60))
    payload = bytes([(seconds >> 8) & 0xFF, seconds & 0xFF])
    return build_packet(Command.SET_SLEEP_DURATION, sub=0x01, payload=payload)


def build_get_7_1_mode() -> bytes:
    return build_packet(Command.GET_7_1_MODE, sub=0x01)


def build_set_7_1_mode(enabled: bool) -> bytes:
    return build_packet(Command.SET_7_1_MODE, sub=0x01, payload=bytes([1 if enabled else 0]))


def build_get_sound_effect_mode() -> bytes:
    return build_packet(Command.GET_SOUND_EFFECT_MODE, sub=0x01)


def build_set_sound_effect_mode(mode: int) -> bytes:
    return build_packet(Command.SET_SOUND_EFFECT_MODE, sub=0x01, payload=bytes([mode & 0xFF]))


def build_get_hardware_eq() -> bytes:
    return build_packet(Command.GET_HARDWARE_EQ, sub=0x01, payload=bytes([0x00, 0x00]))


def build_set_hardware_eq(gains_db: Sequence[int | float]) -> bytes:
    """
    Build SetHardwareEQ packet (cmd 0x30).

    Takes 10 band gains in dB (-12 .. +12), rounded to signed int8:
      byte 4 = 0x0A (10 bands)
      byte 5 = 0x06 (band layout id)
      bytes 6..15 = signed int8 gain values (-12..+12)
    """
    if len(gains_db) != 10:
        raise ValueError(f"Expected 10 EQ bands, got {len(gains_db)}")
    encoded = bytearray([0x0A, 0x06])
    for g in gains_db:
        val = max(-12, min(12, int(round(g))))
        encoded.append(val & 0xFF)
    return build_packet(Command.SET_HARDWARE_EQ, sub=0x01, payload=encoded)


@dataclass
class ParsedResponse:
    report_id: int
    cmd: int
    sub: int
    status: int
    payload: bytes

    @property
    def ok(self) -> bool:
        return self.status == ResponseStatus.OK

    @property
    def disconnected(self) -> bool:
        return self.status == ResponseStatus.DISCONNECTED


def parse_response(data: bytes, expected_cmd: int | None = None, expected_sub: int = 0x01) -> ParsedResponse | None:
    """Parse a 64-byte HID input report."""
    if not data or len(data) < 6:
        return None
    report_id = data[0]
    cmd = data[1]
    sub = data[2]
    status = data[3]
    if report_id != REPORT_ID:
        return None
    if expected_cmd is not None and cmd != expected_cmd:
        return None
    if expected_sub is not None and sub != expected_sub:
        return None
    return ParsedResponse(
        report_id=report_id,
        cmd=cmd,
        sub=sub,
        status=status,
        payload=bytes(data[4:62]),
    )


def parse_battery(resp: ParsedResponse) -> tuple[int, str]:
    """Return (percentage 0..100, status_label)."""
    if resp.disconnected:
        return (0, "Disconnected")
    if not resp.ok:
        return (0, "Unknown")
    pct = max(0, min(100, int(resp.payload[0])))
    status = "Low" if pct <= 20 else "Good"
    return (pct, status)


def parse_firmware(resp: ParsedResponse) -> tuple[int, int, str]:
    """Return (major, minor, formatted_string)."""
    if not resp.ok:
        return (0, 0, "Unknown")
    major = int(resp.payload[0])
    minor = int(resp.payload[1])
    return (major, minor, f"V:{major}.{minor}")


def parse_rf_address(resp: ParsedResponse) -> str:
    """Return formatted 6-byte RF MAC address."""
    if not resp.ok or len(resp.payload) < 6:
        return "--:--:--:--:--:--"
    return ":".join(f"{b:02X}" for b in resp.payload[:6])


def parse_sleep_duration(resp: ParsedResponse) -> tuple[int, int]:
    """Return (seconds, minutes)."""
    if not resp.ok or len(resp.payload) < 2:
        return (0, 0)
    seconds = (resp.payload[0] << 8) | resp.payload[1]
    return (seconds, seconds // 60)


def parse_hardware_eq(resp: ParsedResponse) -> list[int] | None:
    """Return 10 signed int8 dB values (-12..+12) from GetHardwareEQ response."""
    if not resp.ok or len(resp.payload) < 12:
        return None
    if resp.payload[0] != 0x0A or resp.payload[1] != 0x06:
        return None
    bands: list[int] = []
    for b in resp.payload[2:12]:
        val = b - 256 if b >= 128 else b
        bands.append(max(-12, min(12, val)))
    return bands
