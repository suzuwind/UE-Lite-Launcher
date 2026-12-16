"""Convert user-uploaded icon image into multi-size transparent app_icon.ico and header_icon.png."""

from __future__ import annotations

import sys
from collections import deque
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter


def convert_icon(src_path: Path, out_ico: Path, out_header_png: Path) -> None:
    im = Image.open(src_path).convert("RGBA")

    # 1. Find bounding box of the rounded-square icon (diff from pure white background)
    rgb = im.convert("RGB")
    white = Image.new("RGB", rgb.size, (255, 255, 255))
    diff = ImageChops.difference(rgb, white).convert("L")
    bbox = diff.point(lambda p: 255 if p > 6 else 0).getbbox()
    if bbox:
        # Expand by 2px safely inside image bounds
        x0, y0, x1, y1 = bbox
        x0 = max(0, x0 - 2)
        y0 = max(0, y0 - 2)
        x1 = min(im.width, x1 + 2)
        y1 = min(im.height, y1 + 2)
        im = im.crop((x0, y0, x1, y1))

    # 2. Make exact square canvas centered
    side = max(im.width, im.height)
    sq = Image.new("RGBA", (side, side), (255, 255, 255, 255))
    sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))

    # 3. Flood-fill near-white pixels starting from the 4 corners to remove outer white background cleanly
    px = sq.load()
    visited = bytearray(side * side)
    q: deque[tuple[int, int]] = deque()

    def _is_outer_white(r: int, g: int, b: int) -> bool:
        return r >= 248 and g >= 248 and b >= 248

    for sx, sy in ((0, 0), (side - 1, 0), (0, side - 1), (side - 1, side - 1)):
        r, g, b, _a = px[sx, sy]
        if _is_outer_white(r, g, b):
            visited[sy * side + sx] = 1
            q.append((sx, sy))

    while q:
        x, y = q.popleft()
        px[x, y] = (255, 255, 255, 0)
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < side and 0 <= ny < side:
                idx = ny * side + nx
                if not visited[idx]:
                    r, g, b, _a = px[nx, ny]
                    if _is_outer_white(r, g, b):
                        visited[idx] = 1
                        q.append((nx, ny))

    # Smooth alpha edge slightly for crisp anti-aliased rounded corners
    alpha = sq.getchannel("A").filter(ImageFilter.GaussianBlur(radius=0.6))
    sq.putalpha(alpha)

    out_ico.parent.mkdir(parents=True, exist_ok=True)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    sq.save(out_ico, format="ICO", sizes=sizes)

    header_img = sq.resize((34, 34), Image.Resampling.LANCZOS)
    header_img.save(out_header_png, format="PNG")
    print(f"Saved {out_ico} and {out_header_png} from {src_path} (cropped side={side})")


if __name__ == "__main__":
    src = Path(sys.argv[1])
    ico = Path(__file__).resolve().parent / "app_icon.ico"
    png = Path(__file__).resolve().parent / "header_icon.png"
    convert_icon(src, ico, png)
