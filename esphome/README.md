## ESPHome bridge — setup notes

### Prerequisites

- An ESP32 board with BLE 5.x. Default config targets **Seeed XIAO ESP32-C6** but the YAML works on `esp32`, `esp32-c3`, `esp32-s3` too — edit the `esp32.board:` line.
- ESPHome installed (Home Assistant add-on, Docker, or pip).
- The BLE MAC of your Inkbird base. Open the official Inkbird app, go to Device → Info, and copy the MAC. It looks like `A4:C1:38:xx:xx:xx`. (Or use any BLE scanner — the device advertises as `Int12bw` / `Int14bw`.)

### Provisioning

1. Copy these three files into your ESPHome config directory:
   - `ble-bridge.yaml`
   - `inkbird_auth.h`
   - `secrets.yaml.example` → rename to `secrets.yaml`

2. Edit `secrets.yaml`:
   - `wifi_ssid` / `wifi_password`: your Wi-Fi network
   - `api_encryption_key`: generate a fresh one with `esphome wizard`, or copy a base64 32-byte key from another ESPHome device
   - `ota_password`: any password you like (used by ESPHome to push OTA updates to this device)
   - `fallback_ap_password`: password for the device's fallback AP if Wi-Fi fails (≥8 chars)

3. Edit `ble-bridge.yaml`, top section:
   ```yaml
   substitutions:
     inkbird_mac: "AA:BB:CC:DD:EE:FF"     # <-- your base's MAC here
     device_name: "ble-bridge"            # optional rename
     friendly_name: "BLE Bridge"          # optional rename
   ```
   Change `time.timezone` (line ~74) and `esp32.board` (line ~38) if needed.

4. Compile and flash:
   ```bash
   esphome run ble-bridge.yaml
   ```
   First flash needs USB. After that, OTA over Wi-Fi works.

5. In Home Assistant: **Settings → Devices & Services → ESPHome** should pick the device up automatically once it's online. You may need to confirm the encryption key. The bridge will appear with a sub-device named "Meat Thermometer".

### What entities you'll see

Under the **Meat Thermometer** sub-device:

| Entity | What it shows |
|---|---|
| `Black Tip`, `Black Ambient`, `White Meat` (sensors) | Live probe temperatures in °F (HA may auto-convert based on locale) |
| `Black In Use`, `White In Use` (binary sensors) | ON when the probe is **out of the dock** (cooking) |
| `Base Battery` (sensor) | Base station battery % |
| `Black Target`, `White Target` (numbers) | Set the alarm/done targets per probe |
| `Brightness` (number) | Base display brightness 0–100 % |
| `Volume` (select) | Mute / Low / Medium / High |
| `Auth Accepted` (diagnostic binary sensor) | ON when the bridge has a verified session |
| `Frame Counter` (diagnostic sensor) | Increments with every telemetry frame — handy for confirming things are flowing |
| `Reconnect` (diagnostic button) | Soft BLE kick — clears auth state and reconnects |
| `Restart Bridge` (diagnostic button) | Full ESP32 reboot |
| `Write FF02 (hex)` (diagnostic text) | Send raw bytes to FF02 — useful for probing un-parsed commands |

### Timing notes

- **First BLE connect after the base wakes from sleep**: typically 30–45 seconds with our scan parameters (interval 320 ms / window 300 ms, ~94 % duty cycle). The Inkbird advertises infrequently and the ESP32-vs-commercial-peripheral negotiation needs a few tries.
- **Reconnect after a known-good prior connection**: 5–15 seconds usually.
- **Auth handshake** once connected: <1 second end-to-end.

If reconnect is consistently slow, hit the **Reconnect** button — it clears stale state and forces a fresh scan window. If WiFi performance on this device gets weird, dial scan parameters back to `interval: 500ms / window: 400ms` (80 % duty cycle).

### Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Bridge connects but `Auth Accepted` stays OFF | Wrong system time. The auth response embeds wall-clock time; SNTP must complete before the first connection. Check ESPHome logs for `inkbird: AUTH REJECTED, status=0x..` — non-zero status means CRC failed. |
| `Auth Accepted` ON but no temperatures | Probes are docked. `*_In_Use` will be OFF and temps publish NaN. Pull a probe to test. |
| Bridge reconnects every ~30 seconds | Auth not completing in time — older versions of this YAML had this bug. Make sure you're using the current `inkbird_auth.h` (CRC chain order: DVB-S2 over body, then CDMA2000 over challenge, then final DVB-S2 over the 8-byte buffer). |
| `status=133` in BLE logs during first connect | Normal. ESP32-vs-Inkbird handshake retries up to ~5 times before succeeding. With current scan params this resolves in 30–45 seconds. |
| `inkbird_proto` namespace collision in compile errors | Don't rename `ble_client.id` to `inkbird_proto` — the include uses that namespace. The BLE client should be `id: inkbird` (without the `_proto`). |

### Customizing

- Want °C instead of °F? Edit the three `lambda:` blocks under the `black_tip_raw`, `black_ambient_raw`, `white_meat_raw` sensors and remove the `* 9.0f / 5.0f + 32.0f` conversion. Also change the `unit_of_measurement:` on the template sensors below.
- Want more probes? The INT-12-BW is a 2-probe device. The protocol supports more on related models (the INT-14-BW is 4-probe — the framing is the same but FF01 layout extends).
- Want to add a parser for an un-handled setting type (0x0A, 0x11, 0x15, etc.)? Add a `case` to the `switch (type)` block in the `ff02_handler` sensor's lambda. The log dump shows you the raw payload — figure out the bytes and `publish_state` accordingly.
