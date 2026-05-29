#!/usr/bin/env python3
"""
Inkbird INT-12-BW / INT-14-BW BLE auth response generator.

Reverse-engineered from Idt34Helper.getBleGetVerifyCode() in the decompiled
Android app (com.inkbird.inkbirdapp 2.1.8). The function is shared by the whole
INT/IBT/Bbq device family.

Wire handshake (control characteristic 0xFF02, all values are <len><payload>):
    Phone -> Dev:  01 fb                 (hello / "give me a challenge")
    Dev   -> Phone: 07 fb <6 bytes>      (07 = length; fb = type; 6 random bytes)
    Phone -> Dev:  08 fc <7 bytes>       (08 = length; fc = type; verify code)

The 7-byte verify body is NOT mostly derived from the challenge. It is the
phone's own System.currentTimeMillis() packed into 6 bytes, plus 1 CRC byte
that mixes in the challenge. Layout of the 7 returned bytes:

    [0] = millis_remainder  & 0xFF      (low  byte of millis % 1000)
    [1] = millis_remainder >> 8         (high byte of millis % 1000, 0..3)
    [2] = epoch_seconds       & 0xFF
    [3] = epoch_seconds >>  8 & 0xFF
    [4] = epoch_seconds >> 16 & 0xFF
    [5] = epoch_seconds >> 24 & 0xFF
    [6] = CRC8/DVB-S2 over [ b0..b5, CRC8/DVB-S2(b0..b5), CRC8/CDMA2000(challenge) ]

where epoch_seconds = int(str(millis)[:10])  (== millis // 1000 for 13-digit millis)
      millis_remainder = int(str(millis)[10:13])  (== millis % 1000)
"""


def _crc8(data, poly, init):
    """Non-reflected (MSB-first) CRC-8. RefIn=RefOut=false, XorOut=0 for both
    variants the app uses, so this matches CrcCalculator exactly."""
    crc = init
    for b in data:
        crc ^= b & 0xFF
        for _ in range(8):
            crc = ((crc << 1) ^ poly) & 0xFF if (crc & 0x80) else (crc << 1) & 0xFF
    return crc


def crc8_dvbs2(data):       # Crc8.Params[3]: poly=0xD5 init=0x00
    return _crc8(data, 0xD5, 0x00)


def crc8_cdma2000(data):    # Crc8.Params[1]: poly=0x9B init=0xFF
    return _crc8(data, 0x9B, 0xFF)


def build_response_body(challenge, uptime_or_epoch, millis_remainder, hi16=None):
    """Build the 7-byte body that follows '08 fc'.

    challenge        : bytes/list, the 6 challenge bytes that followed '07 fb'
    uptime_or_epoch  : the 32-bit phone epoch-seconds value. (The app feeds the
                       phone's wall clock here; see notes. Pass the full 32-bit
                       epoch seconds. For compatibility with the original prompt,
                       if you pass a 16-bit "uptime" plus hi16, they are combined.)
    millis_remainder : 0..999, the milliseconds part (str(millis)[10:13]).
    hi16             : optional; if given, epoch = (hi16<<16)|(uptime_or_epoch&0xFFFF)
    """
    if hi16 is not None:
        epoch = ((hi16 & 0xFFFF) << 16) | (uptime_or_epoch & 0xFFFF)
    else:
        epoch = uptime_or_epoch & 0xFFFFFFFF

    b0 = millis_remainder & 0xFF
    b1 = (millis_remainder >> 8) & 0xFF
    b2 = epoch & 0xFF
    b3 = (epoch >> 8) & 0xFF
    b4 = (epoch >> 16) & 0xFF
    b5 = (epoch >> 24) & 0xFF
    time6 = [b0, b1, b2, b3, b4, b5]

    inner = crc8_dvbs2(time6)
    cdma = crc8_cdma2000(list(challenge))
    buf8 = time6 + [inner, cdma]
    chk = crc8_dvbs2(buf8)
    return bytes(time6 + [chk])


def build_response_from_millis(challenge, millis):
    """Faithful reproduction of getBleGetVerifyCode(challengeHex, str(millis))."""
    s = str(millis)
    epoch = int(s[0:10])
    remainder = int(s[10:13])
    return build_response_body(challenge, epoch, remainder)


def full_packet(challenge, millis):
    """Returns the full bytes written to FF02: 08 fc <7 bytes>."""
    body = build_response_from_millis(challenge, millis)
    return bytes([len(body) + 1, 0xFC]) + body   # len counts the 0xFC type byte


# ----------------------------------------------------------------------------
# Validation against the 17 captured (challenge -> response) pairs.
# We can't know the exact millis used at capture time, but the timestamp is
# encoded in response bytes [0:6]; we recompute byte[6] (the CRC) from those
# 6 time bytes + the challenge and check it matches. That exercises the entire
# algorithm except the (recoverable) choice of timestamp.
# ----------------------------------------------------------------------------
VECTORS = [
    ("2a19e11e78aa", "e2019f5a186a78"),
    ("5d734b60667d", "2100e45a186a9c"),
    ("47377c8de21e", "a401135b186aa5"),
    ("596c67b2e5d3", "80003a5b186a8f"),
    ("cb6ec0dcf745", "1e02665b186a54"),
    ("b5af2104872d", "41038f5b186a78"),
    ("ffa2421a66a9", "2b00a75b186a24"),
    ("8950e5402fc7", "2f02cf5b186a85"),
    ("6ba0ca5c6ee9", "2103ec5b186a10"),
    ("2daa38762211", "d201075c186a2b"),
    ("a00e0f1e07ce", "92009259186afd"),
    ("b806c756e057", "0e03cd57186aa1"),
    ("4a6db7788717", "7201f157186a87"),
    ("ec7039b602f2", "64033158186a4c"),
    ("3e3548d38de7", "52015058186ae8"),
    ("b0b70b26dcec", "6d01265d186a2a"),
    ("d228101ad821", "aa02325f186aa0"),
]


def _validate():
    ok = 0
    for ch_hex, rsp_hex in VECTORS:
        challenge = bytes.fromhex(ch_hex)
        rsp = bytes.fromhex(rsp_hex)
        time6 = list(rsp[0:6])
        # recompute CRC byte exactly as the app does
        inner = crc8_dvbs2(time6)
        cdma = crc8_cdma2000(list(challenge))
        chk = crc8_dvbs2(time6 + [inner, cdma])

        # decode the embedded phone timestamp for human inspection
        remainder = (rsp[1] << 8) | rsp[0]
        epoch = rsp[2] | (rsp[3] << 8) | (rsp[4] << 16) | (rsp[5] << 24)
        millis = epoch * 1000 + remainder

        # round-trip the faithful builder through reconstructed millis
        rebuilt = build_response_from_millis(challenge, millis)

        match = (chk == rsp[6]) and (rebuilt == rsp)
        ok += match
        import datetime
        ts = datetime.datetime.utcfromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")
        print(f"{ch_hex} -> {rsp_hex}  crc={chk:02x} want={rsp[6]:02x}  "
              f"epoch={epoch}({ts}Z) ms_rem={remainder:3d}  "
              f"{'OK' if match else 'FAIL'}")
    print(f"\n{ok}/{len(VECTORS)} vectors pass")
    return ok == len(VECTORS)


if __name__ == "__main__":
    import sys
    sys.exit(0 if _validate() else 1)
