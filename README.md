# Inkbird INT-12-BW / INT-14-BW BLE — protocol spec, auth library, and ESPHome bridge

[![tests](https://github.com/paul43210/inkbird-bw-ble/actions/workflows/test.yml/badge.svg)](https://github.com/paul43210/inkbird-bw-ble/actions/workflows/test.yml)

This repo documents the BLE protocol of the Inkbird **INT-12-BW** and **INT-14-BW** dual-probe meat thermometers, including the auth handshake required to talk to them, and provides a fully working **ESPHome** bridge that exposes every probe, target, setting, and battery reading to Home Assistant — without going through the official Inkbird cloud.

The protocol was reverse-engineered from BLE captures plus decompilation of the official Inkbird Android app, so the same primitives almost certainly work for the broader **INT / IBT / Bbq** family that shares the `Idt34Helper` auth routine.

> **Status:** working in production. The ESPHome bridge has been running on a Seeed XIAO ESP32-C6 against an INT-12-BW V1.2.7 for weeks, surviving cooks, reboots, and BLE disconnects.

---

## What's in the box

| Path | What it is |
|---|---|
| [`docs/protocol.md`](docs/protocol.md) | The full FF00-service decode: frame format, every observed setting command, telemetry layout, dock-state semantics, sentinel values, edge cases. ~18 KB of close-to-final notes. |
| [`docs/journey.md`](docs/journey.md) | Short writeup of the reversing journey — wrong hypotheses, APK decompile, the algorithm. Optional reading. |
| [`auth/python/auth.py`](auth/python/auth.py) | Pure-Python reference implementation of the auth response builder. Includes 17 captured `(challenge, response)` vectors as inline tests — run the file directly to verify. |
| [`auth/cpp/inkbird_auth.h`](auth/cpp/inkbird_auth.h) | Header-only C++ implementation, drop-in for ESPHome lambdas (or any embedded project). |
| [`auth/cpp/test_auth.cpp`](auth/cpp/test_auth.cpp) | Standalone host-side tester that loops through the same 17 vectors. Compile with any modern g++. |
| [`esphome/ble-bridge.yaml`](esphome/ble-bridge.yaml) | Complete ESPHome config for an ESP32 BLE-to-MQTT/HA bridge. Auto-authenticates, parses telemetry, exposes settings as HA entities (number/select/text/button), survives reconnects. |
| [`esphome/inkbird_auth.h`](esphome/inkbird_auth.h) | Same header as `auth/cpp/inkbird_auth.h`, placed next to the YAML for the ESPHome `includes:` directive. |
| [`esphome/README.md`](esphome/README.md) | How to flash and provision the bridge. |
| [`esphome/secrets.yaml.example`](esphome/secrets.yaml.example) | Template for the secrets the YAML expects. |

---

## TL;DR — the protocol

The device speaks BLE GATT on a 16-bit vendor service `0xFF00`:

| Characteristic | Direction | Use |
|---|---|---|
| `FF01` | NOTIFY | 10-byte temperature telemetry (probe 1 tip + ambient, probe 2 meat, frame counter) |
| `FF02` | WRITE + NOTIFY | Everything else: auth handshake, setting reads/writes, setting reports back from device |
| `FF03` | NOTIFY | Dock state (which probe is on/off the base) |
| `FF04`–`FF06` | NOTIFY | Alarm channels (not yet decoded) |
| `0x2A19` | NOTIFY | Standard Battery Service — `[base%, probe1%, probe2%]` (0x7F = invalid) |

All FF02 frames are `<LEN><TYPE>[PAYLOAD]` where LEN counts TYPE+PAYLOAD. **Set commands report back via N+1**: `02 05 80` (set brightness to 128) is answered by `02 06 80` (brightness report).

**Auth** is a session-fresh challenge/response. The phone (or your bridge) requests a challenge with `01 fb`; the device returns `07 fb <6 random bytes>`; the phone replies `08 fc <7 bytes>` and the device ACKs with `02 fc 00`. Those 7 bytes are the phone's current wall-clock time (LE16 ms-of-second, LE32 unix epoch, in this order) plus one CRC-8 byte that **folds in the challenge through a two-stage CRC chain**: first a CRC-8 DVB-S2 over the 6 time bytes, then a CRC-8 CDMA2000 over the challenge, then a final DVB-S2 over all 8 of those. See [`docs/protocol.md`](docs/protocol.md) §Auth or just read [`auth/python/auth.py`](auth/python/auth.py) — it's 60 lines.

The auth function in the official Android app is `Idt34Helper.getBleGetVerifyCode()`, **byte-identical across versions 2.1.6 and 2.1.8**, and shared across the whole INT/IBT/Bbq product family — so this same library should unlock related thermometers too. Reports of it working on adjacent models are welcome via issues/PRs.

---

## Quick start — getting your INT-12-BW into Home Assistant

You'll need:

- One ESP32-class board with BLE 5.x — any of XIAO ESP32-C6, ESP32-C3, ESP32-S3, plain ESP32 will work
- An ESPHome installation (HA add-on or standalone)
- The BLE MAC address of your Inkbird base — find it in the official Inkbird app (Device → Info) or with any BLE scanner; the device advertises as `Int12bw` / `Int14bw`

Then:

1. Copy `esphome/ble-bridge.yaml`, `esphome/inkbird_auth.h`, and `esphome/secrets.yaml.example` into your ESPHome config directory.
2. Rename `secrets.yaml.example` to `secrets.yaml` and fill in the placeholders (Wi-Fi creds, generate fresh API/OTA keys with `esphome wizard`).
3. Open `ble-bridge.yaml` and edit the `substitutions:` block at the top — set `inkbird_mac` to your base's BLE MAC. Adjust `esp32.board` if you're not on a C6.
4. Compile and flash:
   ```
   esphome run esphome/ble-bridge.yaml
   ```
5. The bridge will appear in HA as a new ESPHome device. Inside it you'll find a sub-device called "Meat Thermometer" with temperature sensors, targets, brightness, volume, dock-state binary sensors, and Reconnect/Restart diagnostic buttons.

First-time BLE connect typically takes 30–45 seconds (the ESP32-vs-commercial-peripheral handshake is finicky; we tightened scan parameters to bring this down from ~3 minutes). Once connected, telemetry is real-time.

See [`esphome/README.md`](esphome/README.md) for more detail and troubleshooting.

---

## Reusing just the auth library

The auth handshake is the only non-trivial piece. If you want to write your own client in some other language:

- The full algorithm is in [`auth/python/auth.py`](auth/python/auth.py). It's 60 lines of dependency-free Python. Reading it is faster than reading prose about it.
- For C / C++ / Arduino-style targets: [`auth/cpp/inkbird_auth.h`](auth/cpp/inkbird_auth.h) is header-only and drops into any project.
- Verify your port by running it against the 17 `(challenge, response)` vectors at the bottom of `auth.py`. If you don't get 17/17, the CRC chain or byte order is wrong.

---

## Limitations / known gaps

- **Alarm channels FF04–FF06 are subscribed but not parsed.** The bridge logs raw bytes; we never traced the framing format.
- **Setting reports for types 0x0A, 0x11, 0x15, 0x24, 0x26, 0x37, 0x41, 0x42 are received but ignored.** They show up in logs (the device dumps them all during init) — they include things like calibration, alarm config, device info / Wi-Fi MAC, pre-alarm, cook timers, names, and auto-sleep. Adding parsers is straightforward; nobody's needed them yet.
- **No Wi-Fi path.** The base has Wi-Fi capability (we can enable/disable it via BLE) but whether it speaks any local protocol — vs. pure cloud relay — is unproven. If you've sniffed Wi-Fi traffic from one of these, get in touch.
- **Only one BLE central can connect at a time.** While the bridge is talking to the base, the official phone app can't. (This is a BLE constraint, not specific to Inkbird.)

---

## Related work

If you know of other repos doing similar work on Inkbird / IBBQ / IBT devices, open an issue and we'll link them here. We've intentionally NOT redistributed the decompiled APK or BLE captures — those are personal-use only.

---

## Acknowledgements

Reverse-engineered by **Paul Faure** with significant collaboration from **Claude** (Anthropic). The hard parts were the two-stage CRC chain (cracked after lots of brute-force dead ends finally pointed us at the APK decompile) and the discovery that the auth ACK arrives on FF02 — not FF03 byte 40, despite what the in-app handler suggested.

---

## License

MIT — see [LICENSE](LICENSE).
