"""Draw the Clearspace icon without any image library: a disk-usage ring (used space in the app's blue
accent, free space gray) on a dark rounded tile.

Writes clearspace/web/icon.png (window icon) and tools/clearspace.ico (the .exe icon).
"""
import math
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# The app's own dark theme (app.css): window grays, the blue accent, the meter track.
TILE_TOP, TILE_BOTTOM = (46, 46, 46), (32, 32, 32)  # --pane-2 to --window
RING_START, RING_END = (61, 142, 224), (61, 142, 224)  # --accent
FREE = (74, 74, 74)  # --border-strong
RADIUS = 0.22            # tile corner
RING_OUT, RING_IN = 0.37, 0.25
USED = 0.72              # share of the ring that is "used"
GAP = 0.025              # gap between used and free, as a share of the turn


def in_round_rect(x, y, x0, y0, x1, y1, r):
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    dx = max(x0 + r - x, 0, x - (x1 - r))
    dy = max(y0 + r - y, 0, y - (y1 - r))
    return dx * dx + dy * dy <= r * r


def mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def colour_at(n, x, y):
    u, v = x / n, y / n
    if not in_round_rect(u, v, 0, 0, 1, 1, RADIUS):
        return None
    dx, dy = u - 0.5, v - 0.5
    d = math.hypot(dx, dy)
    if RING_IN <= d <= RING_OUT:
        turn = (math.atan2(dx, -dy) / (2 * math.pi)) % 1.0  # 0 at the top, clockwise
        if GAP / 2 <= turn <= USED - GAP / 2:
            return mix(RING_START, RING_END, turn / USED)
        if USED + GAP / 2 <= turn <= 1 - GAP / 2:
            return FREE
    return mix(TILE_TOP, TILE_BOTTOM, v)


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
