# Akko Verge S9 Drivers for Linux

Native open-source Linux companion driver, **GTK4 / Libadwaita GUI**, **PipeWire real-time Audio DSP suite**, **CLI tool**, and **Flatpak** package for the **Akko Verge S9 / S9 Ultra** gaming headset.

Built from a clean-room reverse-engineering of the Akko Sound Studio Windows USB HID protocol and Equalizer APO audio processing chain so Linux users get **100% of the headset's hardware and audio features natively** — including on immutable/atomic distros like **Bazzite, Fedora Silverblue, SteamOS**, Ubuntu, Arch, and openSUSE.

---

## Supported Hardware

| Device | USB VID | USB PID | Connection |
| :--- | :--- | :--- | :--- |
| **Akko Verge S9 / S9 Ultra Dongle** | `0x36EB` | `0x1087` | 2.4 GHz Wireless |
| **Akko Verge S9 / S9 Ultra Headset** | `0x36EB` | `0x0087` | Wired USB |

---

## Features

### 1. Direct USB HID Hardware Control (`hidraw`)
- **Live Battery Telemetry** — Real-time percentage, status (`Good` / `Low` / `Disconnected`), and sidebar level indicator
- **Device Information** — Firmware version (`V:X.Y`), RF/MAC address, RF Signal Quality (QoS), VID/PID, Serial Number, and PipeWire audio endpoints
- **Auto-Shutdown / Power Saving Timer** — Sync `30 min`, `1 hour`, `2 hours`, or `3 hours` directly to headset flash memory (HID `0x17` / `0x18`)
- **Hardware 7.1 Surround Toggle** — Switch the headset's onboard 7.1 surround mode directly (HID `0x34` / `0x35`)
- **Hardware Sound Effect Modes** — Switch onboard chipset sound profiles (HID `0x36` / `0x37`)
- **Onboard 10-Band Hardware EQ Sync** — Write your 10-band EQ curve directly to the headset hardware (HID `0x30` / `0x31`)

### 2. Headphones & Real-Time PipeWire Audio DSP
Replaces Windows Equalizer APO (`GTAIAPO.dll`) with a custom, zero-dependency real-time **C LADSPA DSP plugin** (`dsp/akko_dsp.c`) running inside PipeWire/GStreamer:
- **Pre-amplifier** (`-10.0 dB` to `+20.0 dB`) with transparent soft limiter
- **Interactive 10-Band Graphic Equalizer** (`31, 63, 125, 250, 500, 1k, 2k, 4k, 8k, 16k Hz`, `-12..+12 dB`) with smooth spline curve & drag-to-tune points
- **Parametric Biquad Filter Bank** — Add up to 8 custom filters: Low Shelf (`LS`), Peaking (`PK`), High Shelf (`HS`), Low Pass (`LP`), High Pass (`HP`), Band Pass (`BP`), and Notch (`NO`) with Frequency (`20–20000 Hz`), Gain (`-20..+20 dB`), and Q (`0.1–10.0`)
- **Official Akko Gaming & Media Presets** — Music, Cinema / Movie, Delta Force, CS:GO / CS2, PUBG, Valorant + Save/Delete unlimited custom presets

### 3. 7.1 Virtual Surround Sound
- **Hardware 7.1 Mode** + **PipeWire Virtual Spatializer** (Mid/Side stereo widening + Schroeder room reflections)
- **Interactive 360° Soundstage Canvas** with 8 draggable virtual speaker positions (`C, FR, SR, RR, LFE, RL, SL, FL`)
- **Acoustic Environments** — Studio, Cinema, Concert Hall, Arena
- **Surround Intensity** (`0–100%`) & **L/R Channel Balance** (`-100..+100`)

### 4. Microphone Studio & Voice Modulation
- **Microphone Pre-amplifier** (`-10.0 dB` to `+20.0 dB`)
- **AI Noise Reduction (Denoise)** — WebRTC real-time noise suppression (`webrtcdsp`)
- **Noise Gate** (`-60 dB` to `-10 dB`) with hysteresis and a **live real-time RMS level meter**
- **Real-Time Voice Modulation** — Official presets (**Original, Female, Male, Cartoon, Robot**) + manual **Pitch (`0.4x–3.0x`)**, **Formant (`0.25x–2.0x`)**, **Formant Preserve**, and **Robot Vocoder** controls + custom preset saving
- **Mic Parametric Filter Bank** — Up to 4 custom biquad filters for vocal shaping
- **Microphone Monitoring (Sidetone)** — Live low-latency sidetone loopback with adjustable monitoring volume (`0–150%`)

---

## Installation

### Option 1: Install the Flatpak Bundle (Recommended)

Download the latest `.flatpak` release from the [Releases](https://github.com/raphaellins1994/akko-verge-s9-drivers-linux/releases) page (or build it locally with `./scripts/build-flatpak.sh`):

```bash
flatpak install --user akko-verge-s9-studio-1.0.0-x86_64.flatpak
flatpak run io.github.raphaellins1994.AkkoVergeS9
```

### Step 2: Install USB HID udev Rules (Required Once for Direct Hardware Control)

PipeWire Audio DSP works immediately without root permissions. To enable direct USB HID access for live battery, firmware, auto-shutdown timer, hardware 7.1, and onboard EQ sync, install the udev rule once:

```bash
./scripts/install-udev.sh
```

Or run the one-liner directly:

```bash
printf 'KERNEL=="hidraw*", ATTRS{idVendor}=="36eb", ATTRS{idProduct}=="1087", MODE="0666", TAG+="uaccess"\nKERNEL=="hidraw*", ATTRS{idVendor}=="36eb", ATTRS{idProduct}=="0087", MODE="0666", TAG+="uaccess"\n' \
  | sudo tee /etc/udev/rules.d/60-akko-verge-s9.rules \
  && sudo rm -f /etc/udev/rules.d/99-akko-verge-s9.rules \
  && sudo udevadm control --reload-rules && sudo udevadm trigger
```

---

## Building from Source

### Build Flatpak Bundle Locally
Requires `flatpak`, `gcc`, and `org.gnome.Platform//50` from Flathub:

```bash
./scripts/build-flatpak.sh
flatpak install --user --reinstall build/akko-verge-s9-studio-1.0.0-x86_64.flatpak
```

Or using `flatpak-builder`:

```bash
flatpak-builder --user --install --force-clean build-dir flatpak/io.github.raphaellins1994.AkkoVergeS9.yml
```

### CLI Usage

The package also includes `akko-s9-cli` for terminal / scripting control:

```bash
# Inside Flatpak:
flatpak run --command=akko-s9-cli io.github.raphaellins1994.AkkoVergeS9 status
flatpak run --command=akko-s9-cli io.github.raphaellins1994.AkkoVergeS9 battery
flatpak run --command=akko-s9-cli io.github.raphaellins1994.AkkoVergeS9 7.1 on
flatpak run --command=akko-s9-cli io.github.raphaellins1994.AkkoVergeS9 sleep 60
flatpak run --command=akko-s9-cli io.github.raphaellins1994.AkkoVergeS9 eq 2 1 0 0 1 2 3 2 1 0
```

---

## USB HID Protocol Reference

All commands use **USB HID Interface 3**, **Report ID `0x02`**, **64-byte Interrupt OUT/IN packets** (`buf[0..63]`):

- `buf[0]`: Report ID (`0x02`)
- `buf[1]`: Command ID
- `buf[2]`: Subcommand (`0x01` for normal commands, `0x00` for init handshake)
- `buf[3]`: Request `0x00` / Response Status (`0x00` = OK, `0x01` = Error, `0x02` = Headset Disconnected)
- `buf[4..61]`: Payload
- `buf[62..63]`: **Big-endian CRC-16** over `buf[0..61]` (`init = 0xFFFF`, LSB-first right-shift with polynomial `0x8005`)

| Command | Sub | Direction | Payload Format |
| :--- | :--- | :--- | :--- |
| `0x01` / `0x11` | `0x00` | DFU | Firmware update / Mass-Storage bootloader mode *(do not send during normal operation)* |
| `0x10` | `0x01` | Get | Headset wireless connection state (`resp[4]`) |
| `0x12` | `0x01` | Get | Battery percentage `0..100` (`resp[4]`) |
| `0x13` | `0x01` | Get | RF QoS telemetry (`resp[4..15]`) |
| `0x15` | `0x01` | Get | 6-byte RF MAC address (`resp[4..9]`) |
| `0x16` | `0x01` | Get | Firmware version: `major=resp[4]`, `minor=resp[5]` |
| `0x17` / `0x18` | `0x01` | Set/Get | Auto-shutdown sleep duration in **seconds** (`uint16` big-endian at `bytes[4..5]`) |
| `0x30` / `0x31` | `0x01` | Set/Get | Hardware 10-band EQ (`byte[4]=0x0A`, `byte[5]=0x06`, `bytes[6..15]` = 10 × signed `int8` `-12..+12 dB`) |
| `0x34` / `0x35` | `0x01` | Set/Get | Hardware 7.1 Surround Mode (`byte[4]` = `0x01` ON / `0x00` OFF) |
| `0x36` / `0x37` | `0x01` | Set/Get | Hardware Sound Effect Mode (`byte[4]` = mode ID) |

---

## License

Licensed under the **GNU General Public License v3.0 or later** (`GPL-3.0-or-later`).
This is an independent community project and is not affiliated with or endorsed by Akko.
