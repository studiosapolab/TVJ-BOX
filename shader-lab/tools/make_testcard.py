#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Genera media/testcard.png con puro Python (nessuna dipendenza esterna).

Testcard 512x288: griglia a colori, barre laterali, cerchi concentrici.
"""

import os
import struct
import zlib

W, H = 512, 288

palette = [
    (0, 0, 0),
    (255, 255, 255),
    (255, 0, 0),
    (0, 255, 0),
    (0, 0, 255),
    (255, 255, 0),
    (255, 0, 255),
    (0, 255, 255),
]

img = bytearray(W * H * 3)


def pset(x, y, c):
    if 0 <= x < W and 0 <= y < H:
        i = (y * W + x) * 3
        img[i:i + 3] = bytes(c)


# griglia 8x8 (blocchi di 64x36)
for by in range(8):
    for bx in range(8):
        c = palette[(bx + by) % 8]
        for y in range(by * H // 8, (by + 1) * H // 8):
            for x in range(bx * W // 8, (bx + 1) * W // 8):
                pset(x, y, c)

# barre laterali (8 px di larghezza)
for y in range(H):
    for x in range(0, 8):
        pset(x, y, palette[x % 8])
    for x in range(W - 8, W):
        pset(x, y, palette[(7 - (x - (W - 8))) % 8])

# cerchi concentrici al centro
cx, cy = W // 2, H // 2
for r in range(20, min(W, H) // 2, 14):
    col = (255, 255, 0) if (r // 14) % 2 == 0 else (0, 255, 255)
    for deg in range(0, 360, 2):
        import math
        a = math.radians(deg)
        pset(int(cx + r * math.cos(a)), int(cy + r * math.sin(a)), col)


def chunk(typ, data):
    c = struct.pack(">I", len(data)) + typ + data
    c += struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
    return c


raw = bytearray()
for y in range(H):
    raw.append(0)  # filtro "nessuno"
    raw += img[y * W * 3:(y + 1) * W * 3]

compressed = zlib.compress(bytes(raw), 6)

png = b"\x89PNG\r\n\x1a\n"
png += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
png += chunk(b"IDAT", compressed)
png += chunk(b"IEND", b"")

outdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "media")
os.makedirs(outdir, exist_ok=True)
out = os.path.join(outdir, "testcard.png")
with open(out, "wb") as f:
    f.write(png)
print("scritto", out, len(png), "byte")
