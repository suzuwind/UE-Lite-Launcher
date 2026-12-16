"""Generate a crisp multi-size RGBA .ico file with light-green glass aesthetic."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path


def _make_png(size: int) -> bytes:
    """Render a rounded-square mint/jade glass icon with 'UE' emblem into PNG bytes."""
    rows = bytearray()
    r_corner = size * 0.22
    half = size / 2.0

    # Simple 5x7 pixel bitmap glyphs for 'U' and 'E'
    glyph_u = [
        "10001",
        "10001",
        "10001",
        "10001",
        "10001",
        "10001",
        "01110",
    ]
    glyph_e = [
        "11111",
        "10000",
        "10000",
        "11110",
        "10000",
        "10000",
        "11111",
    ]

    def in_glyph(nx: float, ny: float) -> bool:
        # Placed centered vertically (y: 0.28..0.72)
        if not (0.28 <= ny <= 0.72):
            return False
        gy = int(((ny - 0.28) / 0.44) * 7)
        if not (0 <= gy < 7):
            return False
        if 0.20 <= nx <= 0.46:
            gx = int(((nx - 0.20) / 0.26) * 5)
            return 0 <= gx < 5 and glyph_u[gy][gx] == "1"
        if 0.54 <= nx <= 0.80:
            gx = int(((nx - 0.54) / 0.26) * 5)
            return 0 <= gx < 5 and glyph_e[gy][gx] == "1"
        return False

    for y in range(size):
        rows.append(0)  # PNG filter type 0
        ny = y / size
        for x in range(size):
            nx = x / size
            # Signed distance to rounded box
            dx = abs(x + 0.5 - half) - (half - r_corner - 1)
            dy = abs(y + 0.5 - half) - (half - r_corner - 1)
            ox = max(dx, 0.0)
            oy = max(dy, 0.0)
            dist = (ox * ox + oy * oy) ** 0.5 + min(max(dx, dy), 0.0) - r_corner

            if dist > 1.0:
                rows.extend((0, 0, 0, 0))
                continue

            alpha = 255 if dist <= 0 else int(max(0.0, min(1.0, 1.0 - dist)) * 255)

            # Diagonal light-green glass gradient (#A7F3D0 -> #34D399 -> #10B981)
            t = 0.55 * ny + 0.45 * nx
            r = int(167 * (1 - t) + 16 * t)
            g = int(243 * (1 - t) + 185 * t)
            b = int(208 * (1 - t) + 129 * t)

            # Top-left frosted specular glass sheen
            if ny < 0.45 and dist < -2.0:
                sheen = (0.45 - ny) * 0.45
                r = int(r + (255 - r) * sheen)
                g = int(g + (255 - g) * sheen)
                b = int(b + (255 - b) * sheen)

            # Crisp white glass rim
            if -2.2 <= dist <= 0.0:
                r = int(r * 0.35 + 255 * 0.65)
                g = int(g * 0.35 + 255 * 0.65)
                b = int(b * 0.35 + 255 * 0.65)

            if in_glyph(nx, ny):
                # Deep forest-emerald crisp emblem or pure white frosted glyph
                r, g, b = 255, 255, 255

            rows.extend((r, g, b, alpha))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(rows), 9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def build_ico(output_path: Path, sizes: tuple[int, ...] = (16, 32, 48, 64, 128)) -> None:
    images = [(s, _make_png(s)) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = bytearray()
    payload = bytearray()
    for s, png in images:
        w_byte = 0 if s >= 256 else s
        entries.extend(struct.pack("<BBBBHHII", w_byte, w_byte, 0, 0, 1, 32, len(png), offset))
        payload.extend(png)
        offset += len(png)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(header + bytes(entries) + bytes(payload))


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "app_icon.ico"
    build_ico(out)
    print(f"Generated icon: {out}")
