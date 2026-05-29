# The reversing journey — Inkbird INT-12-BW BLE

A short writeup of how this protocol came together, mostly so others trying similar reverse-engineering have a worked example. The polished result is in [`protocol.md`](protocol.md); this is the messy version.

## The starting point

I bought an Inkbird INT-12-BW dual-probe BLE thermometer to monitor cooking from Home Assistant. The official Inkbird app works fine but routes through their cloud, which means notifications die if my internet does, and there's no way to feed the temperatures into the rest of my house automation. So: build a local BLE bridge.

I started with an ESPHome `ble_client` config and a BLE sniffer. The basic GATT layout — service `0xFF00` with characteristics `FF01`–`FF06` plus a standard battery service — fell out fast. Temperature on `FF01` was obvious: a 10-byte frame at a fixed cadence with three `int16_t` little-endian values per probe, in tenths of a degree Celsius. Within an evening I had probe temperatures showing up in Home Assistant. Good enough? Almost.

## The problem

The device kept disconnecting every 30 seconds.

It would accept the BLE connection, send a few frames of telemetry, then drop us. The pattern was: connect, subscribe to notifications, receive a `07 fb <6 random bytes>` frame on FF02 within the first second… and then the timer started.

That `07 fb` frame is an auth challenge. The phone app replies to it with `08 fc <7 bytes>` within ~100 ms, and from then on the device stays connected indefinitely. If you don't reply — or you reply with the wrong bytes — the device tolerates you for about 30 seconds and then disconnects. **No error code, no rejection message, just the silent disconnect.** This is a polite but annoying form of auth.

## The first wrong hypothesis: CRC-only

The 7-byte response *looked* like 6 bytes of payload plus one CRC byte. That seemed simple enough. Bytes 0–5 changed every session; byte 6 was clearly a checksum.

I figured: 6 bytes of pseudo-random session-fresh data plus a CRC of those bytes, possibly XOR'd with the challenge. Try every common CRC-8 with every reasonable byte-order combination, check against the captured `(challenge, response)` pairs. There can't be that many.

I ran `crack_checksum.py` over the standard CRC-8 catalog with various byte permutations and possible XOR-with-challenge schemes. **Nothing matched.** Not CRC-8/SMBus, not CRC-8/CCITT, not CRC-8/MAXIM, not DVB-S2 or CDMA2000 in any straightforward arrangement.

A whole afternoon went to brute force. Failure.

## The second wrong hypothesis: it's not a CRC, it's a hash

OK, maybe it's not a CRC. Maybe it's the low byte of some hash — MD5, SHA-1, a custom shift-register thing.

I checked low byte of MD5(challenge ‖ body), low byte of MD5(body ‖ challenge), same with SHA-1, same with FNV-1a, same with a handful of designs of my own. Nothing.

## What actually broke it: looking at the bytes that *weren't* random

Eventually I noticed that bytes 0–5 of the response weren't actually random. Across a session they changed, but in a structured way:

```
session 1, frame A: 1e 03 92 38 e6 67 ...
session 1, frame B: 51 03 a4 38 e6 67 ...
session 1, frame C: 88 03 b6 38 e6 67 ...
```

Bytes 4–5 stayed constant within a session and incremented across sessions. Bytes 2–3 incremented by ~250 between captures that were ~250 ms apart. Bytes 0–1 were noisier — but the maximum value I ever saw in byte 0 was 0xE7, and byte 1 was always 0x03 or less.

That looked like a **timestamp**. Specifically: bytes 0–1 = milliseconds within a second (0–999, max LE encoding 0x03E7), bytes 2–5 = unix epoch seconds, all little-endian. Plug `int.from_bytes(body[2:6], 'little')` into `datetime.utcfromtimestamp` and I got the actual UTC time of each capture. 

So the response is **the phone's current wall-clock time** plus one byte that depends on the challenge.

That made the auth scheme make sense as a design: it's not really cryptographic, it's just enough to ensure that any client implementing the protocol must (a) know the framing, (b) get a fresh challenge per session, (c) compute one specific CRC byte that ties them together. A protocol-conformance gate, not a security gate.

## The CRC was real after all — just nested

Now I had to find the last byte. The brute-force attempts had assumed CRC over `challenge + body` or `body + challenge`. But the device's auth function — which I hadn't seen yet — was actually doing two CRCs and then a third on the concatenation.

This is the kind of problem that calls for the actual source code. APK time.

## Decompiling the APK

I grabbed `com.inkbird.inkbirdapp` from APKMirror — both 2.1.6 and 2.1.8 so I could diff for stability — and ran jadx-cli to decompile. The Android side is Java, which is a luxury after some of the Tuya-stack stuff I've poked at in other projects.

```
find . -name "*.java" | xargs grep -l "0x[0-9a-fA-F]\{2\}.*[Cc]hallenge"
```

That found `Idt34Helper.java` quickly. The relevant method is `getBleGetVerifyCode`. About 40 lines. Decompiled it's a bit ugly but the algorithm is plain:

1. Build a 6-byte body: `[ms_lo, ms_hi, epoch_b0, epoch_b1, epoch_b2, epoch_b3]` from `System.currentTimeMillis()`.
2. Compute `c1 = CRC8-DVB-S2(body)`.
3. Compute `c2 = CRC8-CDMA2000(challenge)` over the 6 challenge bytes from `07 fb …`.
4. Build an 8-byte buffer: `[body[0..5], c1, c2]`.
5. Compute `body[6] = CRC8-DVB-S2(buffer)`.
6. Return `body[0..6]`.

The two CRC parameters:

- DVB-S2: poly 0xD5, init 0x00, no input/output reflection, no XorOut
- CDMA2000: poly 0x9B, init 0xFF, no reflection, no XorOut

I had tried both of these in the brute force, **but only as single-stage CRCs over various message arrangements**. I hadn't tried "CRC-A over X, append result, CRC-B over Y, append result, CRC-A again over the lot". Lesson learned: future brute-force runs should include nested CRC chains as a search dimension.

Coded it up in Python. Ran against the captured (challenge, response) pairs. **17 of 17 vectors pass.** Same byte-for-byte as the device expects. The device authenticated, stayed connected, and never disconnected on its own again.

## Other things the APK confirmed

While in there I also confirmed:

- **The auth function is byte-identical in 2.1.6 and 2.1.8**, and is reused across the `device/idt34/`, `device/int12bw/`, and `device/int14bw/` subtrees. So the same library should work for adjacent models.
- **The auth ACK arrives on FF02 as `02 fc 00`** — status 0x00 = accepted. The Java code branches on this status before continuing. (Earlier I'd been waiting for FF03 byte 40 to flip, based on guessing from the `Int12bwItem` handler — turns out that path doesn't trigger on the INT-12-BW V1.2.7, whose FF03 frames are only 7 bytes long. I'd been watching the wrong characteristic for the success signal.)
- The full `<LEN><TYPE>` frame format with the N → N+1 set-report convention, which let me decode every other setting (target temp, brightness, volume, dock state) in one afternoon once I knew where to look.

## What's left

The protocol decode is comprehensive enough for "I want my meat temperature in Home Assistant". The bridge has been running for weeks. But:

- Alarm channels FF04–FF06 are subscribed but not parsed.
- Several setting-report types (calibration, device info, pre-alarm, cook timer, names, auto-sleep, Wi-Fi mode) are received in the init blob but ignored.
- The device has Wi-Fi capability — whether it speaks a local protocol or pure cloud relay is unknown.

Pull requests welcome.

## Tools used

- **jadx-cli** for APK decompilation. <https://github.com/skylot/jadx>
- **APKMirror** for getting the APK file. <https://www.apkmirror.com/>
- A rooted Android device running Inkbird app 2.1.8 with `btsnoop_hci.log` capture enabled, then `parse_btsnoop_full.py` to extract `(challenge, response)` pairs from the captures
- **ESPHome** with a Seeed XIAO ESP32-C6 as the bridge platform
- **Home Assistant** as the consuming side
- Lots of `printf("%02x ", …)` and patience
