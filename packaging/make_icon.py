"""Draw harvwave.ico from the same shape as the web favicon.

Windows wants a real .ico with several sizes in it - the taskbar, the Start
menu, Explorer and the title bar all pick a different one - and an SVG is no
use to any of them. Rather than hand-drawing each size, this redraws the
favicon's four bars at 4x and scales them down, which keeps the rounded ends
clean at 16px.

Run it from the repository root:  python packaging/make_icon.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).parent / "harvwave.ico"
SIZES = (16, 24, 32, 48, 64, 128, 256)
SUPERSAMPLE = 4

BACKGROUND = "#0b1220"
BORDER = "#1e40af"
BARS = "#60a5fa"

# From the favicon's 32x32 viewBox: x, top, bottom for each bar.
BAR_GEOMETRY = ((9, 13, 19), (15, 8, 24), (21, 11, 21), (27, 14, 18))
BAR_WIDTH = 2.6
CORNER_RADIUS = 8


def draw(size: int) -> Image.Image:
    scale = size / 32 * SUPERSAMPLE
    big = size * SUPERSAMPLE
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)

    pen.rounded_rectangle(
        (0, 0, big - 1, big - 1),
        radius=CORNER_RADIUS * scale,
        fill=BACKGROUND,
        outline=BORDER,
        width=max(1, round(scale)),
    )

    # Each bar is a rounded rectangle rather than a line, because Pillow has no
    # round line cap and square ends look wrong next to the web icon.
    half = BAR_WIDTH * scale / 2
    for x, top, bottom in BAR_GEOMETRY:
        cx = x * scale
        pen.rounded_rectangle(
            (cx - half, top * scale - half, cx + half, bottom * scale + half),
            radius=half,
            fill=BARS,
        )

    return image.resize((size, size), Image.LANCZOS)


def main() -> None:
    frames = [draw(size) for size in SIZES]
    frames[-1].save(OUT, format="ICO", sizes=[(s, s) for s in SIZES])
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes, sizes {', '.join(str(s) for s in SIZES)})")


if __name__ == "__main__":
    main()
