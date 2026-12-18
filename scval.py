"""A small, read-only decoder for the Soroban ScVal XDR that Stellar RPC returns in contract events.

It covers what event topics and data use here (numbers, bytes, strings, symbols, vectors, maps, addresses) and
raises ValueError on anything else, so an unknown shape is never read as a wrong value.
"""
import base64
import struct

ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
# strkey version bytes (SEP-23): G account, C contract, L liquidity pool
V_ACCOUNT, V_CONTRACT, V_POOL = 6 << 3, 2 << 3, 11 << 3


def crc16(data):
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def strkey(version, raw):
    payload = bytes([version]) + raw
    payload += struct.pack("<H", crc16(payload))
    bits = "".join(f"{b:08b}" for b in payload)
    bits += "0" * (-len(bits) % 5)
    return "".join(ALPHA[int(bits[i:i + 5], 2)] for i in range(0, len(bits), 5))


def strkey_raw(addr):
    """(version byte, raw bytes) of a 56-char strkey; ValueError on a bad alphabet or checksum."""
    if len(addr) != 56 or any(c not in ALPHA for c in addr):
        raise ValueError("not a strkey")
    bits = "".join(f"{ALPHA.index(c):05b}" for c in addr)
    raw = bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits) - len(bits) % 8, 8))
    payload, crc = raw[:-2], raw[-2:]
    if struct.pack("<H", crc16(payload)) != crc:
        raise ValueError("bad strkey checksum")
    return payload[0], payload[1:]


class Reader:
    def __init__(self, data):
        self.b, self.i = data, 0

    def take(self, n):
        if self.i + n > len(self.b):
            raise ValueError("xdr too short")
        v = self.b[self.i:self.i + n]
        self.i += n
        return v

    def u32(self):
        return struct.unpack(">I", self.take(4))[0]

    def i32(self):
        return struct.unpack(">i", self.take(4))[0]

    def u64(self):
        return struct.unpack(">Q", self.take(8))[0]

    def i64(self):
        return struct.unpack(">q", self.take(8))[0]

    def opaque(self):
        n = self.u32()
        v = self.take(n)
        self.take(-n % 4)
        return v


def address(r):
    t = r.u32()
    if t == 0:
        if r.u32() != 0:
            raise ValueError("unknown public key type")
        return strkey(V_ACCOUNT, r.take(32))
    if t == 1:
        return strkey(V_CONTRACT, r.take(32))
    if t == 4:
        return strkey(V_POOL, r.take(32))
    raise ValueError(f"unsupported address type {t}")


def scval(r):
    t = r.u32()
    if t == 0:
        return bool(r.u32())
    if t == 1:
        return None
    if t == 3:
        return r.u32()
    if t == 4:
        return r.i32()
    if t in (5, 7, 8):  # u64, timepoint, duration
        return r.u64()
    if t == 6:
        return r.i64()
    if t == 9:  # u128: hi, lo
        hi, lo = r.u64(), r.u64()
        return (hi << 64) | lo
    if t == 10:  # i128: signed hi, unsigned lo
        hi, lo = r.i64(), r.u64()
        return (hi << 64) | lo
    if t == 13:
        return r.opaque().hex()
    if t in (14, 15):  # string, symbol
        return r.opaque().decode()
    if t == 16:
        if not r.u32():
            return None
        return [scval(r) for _ in range(r.u32())]
    if t == 17:
        if not r.u32():
            return None
        out = {}
        for _ in range(r.u32()):
            k = scval(r)
            if not isinstance(k, str):
                raise ValueError("map key is not a symbol or string")
            out[k] = scval(r)
        return out
    if t == 18:
        return address(r)
    raise ValueError(f"unsupported scval type {t}")


def decode(b64):
    """One base64 ScVal -> Python value. ValueError on unknown types or trailing bytes."""
    r = Reader(base64.b64decode(b64))
    v = scval(r)
    if r.i != len(r.b):
        raise ValueError("trailing bytes after scval")
    return v


def symbol_b64(name):
    """The base64 ScVal of a symbol, as getEvents topic filters want it."""
    raw = name.encode()
    return base64.b64encode(struct.pack(">II", 15, len(raw)) + raw + b"\0" * (-len(raw) % 4)).decode()
