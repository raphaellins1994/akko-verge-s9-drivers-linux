"""Command-line interface for Akko Verge S9 / S9 Ultra Linux Driver."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from . import __version__
from .hid_driver import AkkoHeadsetDriver, discover_devices
from .protocol import EQ_FREQUENCIES


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="akko-s9-cli",
        description="Akko Verge S9 / S9 Ultra Linux HID Driver CLI",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--json", action="store_true", help="Output JSON")

    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("detect", help="Detect connected Akko Verge S9 USB devices")
    sub.add_parser("status", help="Query full headset status (battery, firmware, 7.1, sleep, EQ)")
    sub.add_parser("battery", help="Read headset battery percentage")

    p71 = sub.add_parser("7.1", help="Enable or disable hardware 7.1 surround mode")
    p71.add_argument("state", choices=["on", "off"])

    psleep = sub.add_parser("sleep", help="Set auto-shutdown sleep duration in minutes")
    psleep.add_argument("minutes", type=int, help="Duration in minutes (e.g. 30, 60, 120, 180)")

    psfx = sub.add_parser("sound-mode", help="Set hardware sound effect mode (integer ID)")
    psfx.add_argument("mode", type=int)

    peq = sub.add_parser("eq", help="Set hardware 10-band EQ (-12..+12 dB)")
    peq.add_argument("bands", nargs=10, type=int, metavar="DB", help="10 integer dB gains (31..16k Hz)")

    args = parser.parse_args(argv)

    if args.cmd == "detect":
        devs = discover_devices()
        if args.json:
            print(json.dumps([asdict(d) for d in devs], indent=2))
        elif not devs:
            print("No Akko Verge S9 / S9 Ultra devices detected.")
        else:
            for d in devs:
                perm = "OK" if d.accessible else f"DENIED ({d.access_error})"
                print(f"{d.name} [{d.vid_hex}:{d.pid_hex}] @ {d.hidraw_path} — {perm}")
        return 0 if devs else 1

    driver = AkkoHeadsetDriver()
    try:
        if args.cmd == "status":
            st = driver.poll_status()
            if args.json:
                print(json.dumps(asdict(st), indent=2))
            else:
                print(f"Device:      {st.device_name} ({st.vid}:{st.pid})")
                print(f"HID Node:    {st.hidraw_path or 'None'}")
                print(f"Status:      {st.connection_status}")
                if not st.accessible and st.detected:
                    print(f"Error:       {st.access_error}")
                else:
                    print(f"Battery:     {st.battery_percentage}% ({st.battery_status})")
                    print(f"Firmware:    {st.firmware_version}")
                    print(f"RF MAC:      {st.rf_address}")
                    print(f"RF QoS:      {st.rf_qos}")
                    print(f"Sleep Timer: {st.sleep_minutes} minutes")
                    print(f"7.1 Mode:    {'ON' if st.mode_7_1 else 'OFF'}")
                    print(f"Sound Mode:  {st.sound_effect_mode}")
                    eq_str = " ".join(f"{f}Hz:{g:+d}" for f, g in zip(EQ_FREQUENCIES, st.hardware_eq))
                    print(f"HW EQ:       {eq_str}")
            return 0 if (st.detected and st.accessible) else 1

        ok, msg = driver.open()
        if not ok:
            print(f"Error: {msg}", file=sys.stderr)
            return 1

        if args.cmd == "battery":
            batt = driver.get_battery()
            if batt is None:
                print("Failed to read battery.", file=sys.stderr)
                return 1
            if args.json:
                print(json.dumps({"percentage": batt[0], "status": batt[1]}))
            else:
                print(f"{batt[0]}% ({batt[1]})")
            return 0

        if args.cmd == "7.1":
            en = args.state == "on"
            if driver.set_7_1_mode(en):
                print(f"Hardware 7.1 Surround set to {'ON' if en else 'OFF'}")
                return 0
            print("Failed to set 7.1 mode.", file=sys.stderr)
            return 1

        if args.cmd == "sleep":
            if driver.set_sleep_duration(args.minutes):
                print(f"Auto-shutdown sleep duration set to {args.minutes} minutes")
                return 0
            print("Failed to set sleep duration.", file=sys.stderr)
            return 1

        if args.cmd == "sound-mode":
            if driver.set_sound_effect_mode(args.mode):
                print(f"Sound effect mode set to {args.mode}")
                return 0
            print("Failed to set sound effect mode.", file=sys.stderr)
            return 1

        if args.cmd == "eq":
            if driver.set_hardware_eq(args.bands):
                print("Hardware 10-band EQ updated.")
                return 0
            print("Failed to set hardware EQ.", file=sys.stderr)
            return 1
    finally:
        driver.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
