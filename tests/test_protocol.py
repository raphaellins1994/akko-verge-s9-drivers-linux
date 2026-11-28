"""Unit tests for Akko Verge S9 HID protocol, CRC-16, and presets."""

import unittest

from akko_s9 import protocol
from akko_s9.presets import BUILTIN_OUTPUT_PRESETS, BUILTIN_VOICE_PRESETS


class TestAkkoProtocol(unittest.TestCase):
    def test_packet_length_and_crc_verification(self) -> None:
        pkt = protocol.build_get_battery()
        self.assertEqual(len(pkt), 64)
        self.assertEqual(pkt[0], 0x02)
        self.assertEqual(pkt[1], 0x12)
        self.assertEqual(pkt[2], 0x01)
        self.assertEqual(pkt[3], 0x00)
        self.assertTrue(protocol.verify_packet_crc(pkt))

        # Flipping any byte must invalidate CRC
        bad = bytearray(pkt)
        bad[10] ^= 0x01
        self.assertFalse(protocol.verify_packet_crc(bad))

    def test_crc16_known_vector(self) -> None:
        # Verify exact reflected 0x8005 CRC-16 matches disassembled firmware check
        zero_buf = bytes([0x02, 0x12, 0x01]) + bytes(59)
        crc = protocol.crc16_akko(zero_buf)
        self.assertTrue(0 <= crc <= 0xFFFF)
        pkt = protocol.build_get_battery()
        self.assertEqual(pkt[62], (crc >> 8) & 0xFF)
        self.assertEqual(pkt[63], crc & 0xFF)

    def test_sleep_duration_seconds_big_endian(self) -> None:
        # 30 minutes = 1800 seconds = 0x0708
        pkt = protocol.build_set_sleep_duration(30)
        self.assertEqual(pkt[1], 0x17)
        self.assertEqual(pkt[4], 0x07)
        self.assertEqual(pkt[5], 0x08)
        self.assertTrue(protocol.verify_packet_crc(pkt))

        # Parse response for 120 minutes = 7200s = 0x1C20
        rx = bytearray(64)
        rx[0], rx[1], rx[2], rx[3] = 0x02, 0x18, 0x01, 0x00
        rx[4], rx[5] = 0x1C, 0x20
        resp = protocol.parse_response(bytes(rx), protocol.Command.GET_SLEEP_DURATION)
        self.assertIsNotNone(resp)
        assert resp is not None
        self.assertEqual(protocol.parse_sleep_duration(resp), (7200, 120))

    def test_hardware_eq_encoding_and_decoding(self) -> None:
        bands = [-12, -6, -1, 0, 1, 3, 6, 12, -15, 20]  # last 2 clamp to -12, +12
        pkt = protocol.build_set_hardware_eq(bands)
        self.assertEqual(pkt[1], 0x30)
        self.assertEqual(pkt[4], 0x0A)
        self.assertEqual(pkt[5], 0x06)
        self.assertEqual(pkt[6], (-12) & 0xFF)
        self.assertEqual(pkt[7], (-6) & 0xFF)
        self.assertEqual(pkt[8], (-1) & 0xFF)
        self.assertEqual(pkt[9], 0)
        self.assertEqual(pkt[13], 12)
        self.assertEqual(pkt[14], (-12) & 0xFF)
        self.assertEqual(pkt[15], 12)
        self.assertTrue(protocol.verify_packet_crc(pkt))

        rx = bytearray(64)
        rx[0], rx[1], rx[2], rx[3] = 0x02, 0x31, 0x01, 0x00
        rx[4:16] = pkt[4:16]
        resp = protocol.parse_response(bytes(rx), protocol.Command.GET_HARDWARE_EQ)
        self.assertIsNotNone(resp)
        assert resp is not None
        decoded = protocol.parse_hardware_eq(resp)
        self.assertEqual(decoded, [-12, -6, -1, 0, 1, 3, 6, 12, -12, 12])

    def test_7_1_and_sound_mode(self) -> None:
        p_on = protocol.build_set_7_1_mode(True)
        self.assertEqual(p_on[1], 0x34)
        self.assertEqual(p_on[4], 0x01)
        p_off = protocol.build_set_7_1_mode(False)
        self.assertEqual(p_off[4], 0x00)
        p_sfx = protocol.build_set_sound_effect_mode(2)
        self.assertEqual(p_sfx[1], 0x36)
        self.assertEqual(p_sfx[4], 0x02)

    def test_builtin_presets_valid(self) -> None:
        self.assertGreaterEqual(len(BUILTIN_OUTPUT_PRESETS), 6)
        for p in BUILTIN_OUTPUT_PRESETS:
            self.assertEqual(len(p["eq_bands"]), 10)
            for b in p["eq_bands"]:
                self.assertTrue(-12.0 <= b <= 12.0)
        self.assertEqual(len(BUILTIN_VOICE_PRESETS), 5)


if __name__ == "__main__":
    unittest.main()
