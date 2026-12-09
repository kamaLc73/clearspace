"""Draw the Clearspace icon (a treemap of a disk, like the one in Disk usage) without any image library.

Writes clearspace/web/icon.png (window icon) and tools/clearspace.ico (the .exe icon).
"""
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TILE = (30, 39, 50)        # dark slate tile
# Treemap blocks as fractions of the tile: (x0, y0, x1, y1, colour). The largest block is the
# "big folder" the app is built to find; the light one is free space.
BLOCKS = [
    (0.16, 0.16, 0.58, 0.84, (38, 166, 154)),   # teal, largest
    (0.62, 0.16, 0.84, 0.50, (242, 177, 52)),   # amber
    (0.62, 0.54, 0.84, 0.84, (226, 232, 238)),  # free space
]
RADIUS = 0.2       # tile corner
BLOCK_RADIUS = 0.04


def in_round_rect(x, y, x0, y0, x1, y1, r):
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    dx = max(x0 + r - x, 0, x - (x1 - r))
    dy = max(y0 + r - y, 0, y - (y1 - r))
    return dx * dx + dy * dy <= r * r


def colour_at(n, x, y):
    u, v = x / n, y / n
    if not in_round_rect(u, v, 0, 0, 1, 1, RADIUS):
        return None
    for x0, y0, x1, y1, c in BLOCKS:
        if in_round_rect(u, v, x0, y0, x1, y1, BLOCK_RADIUS):
            return c
    return TILE


def pixel(n, px, py, ss=4):
    """Colour of one pixel, averaged over ss*ss samples for smooth edges."""
    r = g = b = hits = 0
    for sy in range(ss):
        for sx in range(ss):
            c = colour_at(n, px + (sx + 0.5) / ss, py + (sy + 0.5) / ss)
            if c:
                r, g, b, hits = r + c[0], g + c[1], b + c[2], hits + 1
    if not hits:
        return (0, 0, 0, 0)
    return (round(r / hits), round(g / hits), round(b / hits), round(255 * hits / (ss * ss)))


def png(n):
    rows = b"".join(b"\x00" + b"".join(bytes(pixel(n, x, y)) for x in range(n)) for y in range(n))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def ico(images):
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, blobs = b"", b""
    for n, data in images:
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        blobs += data
    return head + entries + blobs


if __name__ == "__main__":
    sizes = [16, 24, 32, 48, 64, 256]
    images = [(n, png(n)) for n in sizes]
    with open(os.path.join(ROOT, "clearspace", "web", "icon.png"), "wb") as f:
        f.write(dict(images)[64])
    with open(os.path.join(HERE, "clearspace.ico"), "wb") as f:
        f.write(ico(images))
    print("icon written")
