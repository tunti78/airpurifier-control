# -*- coding: utf-8 -*-
"""Minimaler QR-Code-Encoder (Byte-Modus, Fehlerkorrektur M, Version 1-10).

Eigene Implementierung fuer AirPurifier Control, nur Standardbibliothek,
Python 2.7 und Python 3. Lizenz: GPLv3 (wie das Gesamtprojekt).
Erzeugt eine Modul-Matrix oder ein PNG (Graustufen, ohne Zusatzbibliotheken).
"""
import struct
import zlib

# Version -> (ecc codewords per block, [(block count, data codewords per block), ...]) for level M
_ECC_M = {
    1: (10, [(1, 16)]),
    2: (16, [(1, 28)]),
    3: (26, [(1, 44)]),
    4: (18, [(2, 32)]),
    5: (24, [(2, 43)]),
    6: (16, [(4, 27)]),
    7: (18, [(4, 31)]),
    8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]),
}

_ALIGN = {
    1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
    7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50],
}

# GF(256)
_EXP = [0] * 512
_LOG = [0] * 256


def _init_gf():
    x = 1
    for i in range(255):
        _EXP[i] = x
        _LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _EXP[i] = _EXP[i - 255]


_init_gf()


def _gmul(a, b):
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(n):
    g = [1]
    for i in range(n):
        # multiply by (x - a^i)
        new = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            new[j] ^= c
            new[j + 1] ^= _gmul(c, _EXP[i])
        g = new
    return g


def _rs_remainder(data, n):
    g = _rs_generator(n)
    res = list(data) + [0] * n
    for i in range(len(data)):
        coef = res[i]
        if coef:
            for j in range(1, len(g)):
                res[i + j] ^= _gmul(g[j], coef)
    return res[len(data):]


def _data_capacity_bits(version):
    _, blocks = _ECC_M[version]
    return sum(c * d for c, d in blocks) * 8


def _encode_data(data, version):
    bits = []

    def put(val, n):
        for i in range(n - 1, -1, -1):
            bits.append((val >> i) & 1)

    put(0x4, 4)  # byte mode
    put(len(data), 8 if version < 10 else 16)
    for b in bytearray(data):
        put(b, 8)
    cap = _data_capacity_bits(version)
    put(0, min(4, cap - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        v = 0
        for b in bits[i:i + 8]:
            v = (v << 1) | b
        codewords.append(v)
    pad = [0xEC, 0x11]
    i = 0
    while len(codewords) * 8 < cap:
        codewords.append(pad[i % 2])
        i += 1
    return codewords


def _add_ecc(codewords, version):
    ecclen, groups = _ECC_M[version]
    blocks = []
    pos = 0
    for count, dlen in groups:
        for _ in range(count):
            blocks.append(codewords[pos:pos + dlen])
            pos += dlen
    eccs = [_rs_remainder(b, ecclen) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        for b in blocks:
            if i < len(b):
                out.append(b[i])
    for i in range(ecclen):
        for e in eccs:
            out.append(e[i])
    return out


class _Matrix(object):
    def __init__(self, version):
        self.version = version
        self.size = version * 4 + 17
        self.m = [[0] * self.size for _ in range(self.size)]
        self.f = [[False] * self.size for _ in range(self.size)]

    def set(self, x, y, dark, func=True):
        self.m[y][x] = 1 if dark else 0
        if func:
            self.f[y][x] = True

    def draw_function_patterns(self):
        n = self.size
        for i in range(n):
            self.set(6, i, i % 2 == 0)
            self.set(i, 6, i % 2 == 0)
        for (cx, cy) in ((3, 3), (n - 4, 3), (3, n - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < n and 0 <= y < n:
                        d = max(abs(dx), abs(dy))
                        self.set(x, y, d != 2 and d != 4)
        pos = _ALIGN[self.version]
        for i, a in enumerate(pos):
            for j, b in enumerate(pos):
                if (i == 0 and j == 0) or (i == 0 and j == len(pos) - 1) or (i == len(pos) - 1 and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set(b + dx, a + dy, max(abs(dx), abs(dy)) != 1)
        self.draw_format(0)
        self.draw_version()

    def draw_format(self, mask):
        data = (0 << 3) | mask  # level M = 0b00
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = ((data << 10) | rem) ^ 0x5412
        n = self.size

        def bit(i):
            return ((bits >> i) & 1) != 0

        for i in range(6):
            self.set(8, i, bit(i))
        self.set(8, 7, bit(6))
        self.set(8, 8, bit(7))
        self.set(7, 8, bit(8))
        for i in range(9, 15):
            self.set(14 - i, 8, bit(i))
        for i in range(8):
            self.set(n - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set(8, n - 15 + i, bit(i))
        self.set(8, n - 8, True)

    def draw_version(self):
        if self.version < 7:
            return
        rem = self.version
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bits = (self.version << 12) | rem
        n = self.size
        for i in range(18):
            b = ((bits >> i) & 1) != 0
            a = n - 11 + i % 3
            c = i // 3
            self.set(a, c, b)
            self.set(c, a, b)

    def draw_codewords(self, data):
        n = self.size
        bits = []
        for b in data:
            for i in range(7, -1, -1):
                bits.append((b >> i) & 1)
        i = 0
        right = n - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(n):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = (n - 1 - vert) if upward else vert
                    if not self.f[y][x] and i < len(bits):
                        self.m[y][x] = bits[i]
                        i += 1
            right -= 2

    @staticmethod
    def mask_fn(mask, x, y):
        if mask == 0:
            return (x + y) % 2 == 0
        if mask == 1:
            return y % 2 == 0
        if mask == 2:
            return x % 3 == 0
        if mask == 3:
            return (x + y) % 3 == 0
        if mask == 4:
            return (x // 3 + y // 2) % 2 == 0
        if mask == 5:
            return x * y % 2 + x * y % 3 == 0
        if mask == 6:
            return (x * y % 2 + x * y % 3) % 2 == 0
        return ((x + y) % 2 + x * y % 3) % 2 == 0

    def apply_mask(self, mask):
        for y in range(self.size):
            for x in range(self.size):
                if not self.f[y][x] and self.mask_fn(mask, x, y):
                    self.m[y][x] ^= 1

    def penalty(self):
        n = self.size
        m = self.m
        score = 0
        lines = [m[y][:] for y in range(n)] + [[m[y][x] for y in range(n)] for x in range(n)]
        for line in lines:
            run = 1
            for i in range(1, n):
                if line[i] == line[i - 1]:
                    run += 1
                else:
                    if run >= 5:
                        score += run - 2
                    run = 1
            if run >= 5:
                score += run - 2
            s = "".join(str(v) for v in line)
            score += 40 * (s.count("10111010000") + s.count("00001011101"))
        for y in range(n - 1):
            for x in range(n - 1):
                c = m[y][x]
                if c == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3
        dark = sum(sum(r) for r in m)
        total = n * n
        k = (abs(dark * 20 - total * 10) + total - 1) // total - 1
        score += k * 10
        return score


def make_matrix(text):
    if isinstance(text, bytes):
        data = text
    else:
        data = text.encode("utf-8")
    version = None
    for v in range(1, 11):
        count_bits = 8 if v < 10 else 16
        if 4 + count_bits + 8 * len(data) <= _data_capacity_bits(v):
            version = v
            break
    if version is None:
        raise ValueError("Text zu lang fuer QR-Version 10")
    codewords = _add_ecc(_encode_data(data, version), version)
    best = None
    for mask in range(8):
        q = _Matrix(version)
        q.draw_function_patterns()
        q.draw_codewords(codewords)
        q.apply_mask(mask)
        q.draw_format(mask)
        p = q.penalty()
        if best is None or p < best[0]:
            best = (p, q)
    return best[1].m


def make_png(text, scale=8, border=4):
    m = make_matrix(text)
    n = len(m)
    size = (n + 2 * border) * scale
    rows = []
    for py in range(size):
        my = py // scale - border
        row = bytearray([0])
        for px in range(size):
            mx = px // scale - border
            dark = 0 <= mx < n and 0 <= my < n and m[my][mx]
            row.append(0 if dark else 255)
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, payload):
        return struct.pack("!I", len(payload)) + tag + payload + struct.pack("!I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack("!IIBBBBB", size, size, 8, 0, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")
    return png
