"""Pure-Python RIPEMD-160 and Keccak-256 for OpenTimestamps replay.

OpenSSL 3 builds often omit RIPEMD-160, and `hashlib.sha3_256` is the NIST variant with different
padding from the legacy Keccak-256 that OpenTimestamps uses. Offline verification must not depend on
how the reader's Python was built, so both live here.
"""
from __future__ import annotations

import struct

_M32 = 0xFFFFFFFF
_M64 = 0xFFFFFFFFFFFFFFFF

# RIPEMD-160 message word order, rotations and constants (Dobbertin, Bosselaers and Preneel, 1996).
_RMD_WORDS_L = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15),
    (7, 4, 13, 1, 10, 6, 15, 3, 12, 0, 9, 5, 2, 14, 11, 8),
    (3, 10, 14, 4, 9, 15, 8, 1, 2, 7, 0, 6, 13, 11, 5, 12),
    (1, 9, 11, 10, 0, 8, 12, 4, 13, 3, 7, 15, 14, 5, 6, 2),
    (4, 0, 5, 9, 7, 12, 2, 10, 14, 1, 3, 8, 11, 6, 15, 13),
)
_RMD_WORDS_R = (
    (5, 14, 7, 0, 9, 2, 11, 4, 13, 6, 15, 8, 1, 10, 3, 12),
    (6, 11, 3, 7, 0, 13, 5, 10, 14, 15, 8, 12, 4, 9, 1, 2),
    (15, 5, 1, 3, 7, 14, 6, 9, 11, 8, 12, 2, 10, 0, 4, 13),
    (8, 6, 4, 1, 3, 11, 15, 0, 5, 12, 2, 13, 9, 7, 10, 14),
    (12, 15, 10, 4, 1, 5, 8, 7, 6, 2, 13, 14, 0, 3, 9, 11),
)
_RMD_SHIFTS_L = (
    (11, 14, 15, 12, 5, 8, 7, 9, 11, 13, 14, 15, 6, 7, 9, 8),
    (7, 6, 8, 13, 11, 9, 7, 15, 7, 12, 15, 9, 11, 7, 13, 12),
    (11, 13, 6, 7, 14, 9, 13, 15, 14, 8, 13, 6, 5, 12, 7, 5),
    (11, 12, 14, 15, 14, 15, 9, 8, 9, 14, 5, 6, 8, 6, 5, 12),
    (9, 15, 5, 11, 6, 8, 13, 12, 5, 12, 13, 14, 11, 8, 5, 6),
)
_RMD_SHIFTS_R = (
    (8, 9, 9, 11, 13, 15, 15, 5, 7, 7, 8, 11, 14, 14, 12, 6),
    (9, 13, 15, 7, 12, 8, 9, 11, 7, 7, 12, 7, 6, 15, 13, 11),
    (9, 7, 15, 11, 8, 6, 6, 14, 12, 13, 5, 14, 13, 13, 7, 5),
    (15, 5, 8, 11, 14, 14, 6, 14, 6, 9, 12, 9, 12, 5, 15, 8),
    (8, 5, 12, 9, 12, 5, 14, 6, 8, 13, 6, 5, 15, 13, 11, 11),
)
_RMD_K_L = (0x00000000, 0x5A827999, 0x6ED9EBA1, 0x8F1BBCDC, 0xA953FD4E)
_RMD_K_R = (0x50A28BE6, 0x5C4DD124, 0x6D703EF3, 0x7A6D76E9, 0x00000000)


def _rol32(value: int, count: int) -> int:
    value &= _M32
    return ((value << count) | (value >> (32 - count))) & _M32


def _rmd_f(group: int, x: int, y: int, z: int) -> int:
    if group == 0:
        return x ^ y ^ z
    if group == 1:
        return (x & y) | (~x & _M32 & z)
    if group == 2:
        return (x | (~y & _M32)) ^ z
    if group == 3:
        return (x & z) | (y & ~z & _M32)
    return x ^ (y | (~z & _M32))


def _rmd_line(state, block, words, shifts, constants, groups):
    a, b, c, d, e = state
    for rnd in range(5):
        for i in range(16):
            t = _rol32(
                a + _rmd_f(groups[rnd], b, c, d) + block[words[rnd][i]] + constants[rnd],
                shifts[rnd][i],
            )
            a, b, c, d, e = e, (t + e) & _M32, b, _rol32(c, 10), d
    return a, b, c, d, e


def ripemd160(data: bytes) -> bytes:
    h = (0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0)
    padded = data + b"\x80" + b"\x00" * ((55 - len(data)) % 64) + struct.pack("<Q", len(data) * 8)
    for offset in range(0, len(padded), 64):
        block = struct.unpack_from("<16I", padded, offset)
        al, bl, cl, dl, el = _rmd_line(h, block, _RMD_WORDS_L, _RMD_SHIFTS_L, _RMD_K_L, (0, 1, 2, 3, 4))
        ar, br, cr, dr, er = _rmd_line(h, block, _RMD_WORDS_R, _RMD_SHIFTS_R, _RMD_K_R, (4, 3, 2, 1, 0))
        h = (
            (h[1] + cl + dr) & _M32,
            (h[2] + dl + er) & _M32,
            (h[3] + el + ar) & _M32,
            (h[4] + al + br) & _M32,
            (h[0] + bl + cr) & _M32,
        )
    return struct.pack("<5I", *h)


def _rol64(value: int, count: int) -> int:
    count %= 64
    return ((value << count) | (value >> (64 - count))) & _M64


def _keccak_f1600(lanes: list[list[int]]) -> list[list[int]]:
    lfsr = 1
    for _ in range(24):
        parity = [lanes[x][0] ^ lanes[x][1] ^ lanes[x][2] ^ lanes[x][3] ^ lanes[x][4] for x in range(5)]
        delta = [parity[(x + 4) % 5] ^ _rol64(parity[(x + 1) % 5], 1) for x in range(5)]
        lanes = [[lanes[x][y] ^ delta[x] for y in range(5)] for x in range(5)]
        x, y = 1, 0
        current = lanes[x][y]
        for t in range(24):
            x, y = y, (2 * x + 3 * y) % 5
            current, lanes[x][y] = lanes[x][y], _rol64(current, (t + 1) * (t + 2) // 2)
        for y in range(5):
            row = [lanes[x][y] for x in range(5)]
            for x in range(5):
                lanes[x][y] = row[x] ^ (~row[(x + 1) % 5] & _M64 & row[(x + 2) % 5])
        for j in range(7):
            lfsr = ((lfsr << 1) ^ ((lfsr >> 7) * 0x71)) % 256
            if lfsr & 2:
                lanes[0][0] ^= 1 << ((1 << j) - 1)
    return lanes


def keccak_sponge_256(data: bytes, domain: int) -> bytes:
    """Keccak[512] sponge with a 256-bit output. `domain` is 0x01 for legacy Keccak, 0x06 for SHA3-256."""
    rate = 136
    padded = bytearray(data)
    padded.append(domain)
    padded.extend(b"\x00" * (-len(padded) % rate))
    padded[-1] |= 0x80
    lanes = [[0] * 5 for _ in range(5)]
    for offset in range(0, len(padded), rate):
        for i, word in enumerate(struct.unpack_from("<17Q", padded, offset)):
            lanes[i % 5][i // 5] ^= word
        lanes = _keccak_f1600(lanes)
    return struct.pack("<4Q", *(lanes[i][0] for i in range(4)))


def keccak256(data: bytes) -> bytes:
    return keccak_sponge_256(data, 0x01)
