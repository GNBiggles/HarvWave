"""Draw harvwave.ico, the icon Windows shows for the app.

Windows wants a real .ico holding several sizes - the taskbar, the Start menu,
Explorer's various views and the title bar each reach for a different one - and
each is drawn here rather than scaled from one master, because the detail that
makes a 256px icon good is what ruins it at 16px.

So the same idea is drawn three ways, by how much room there is. The full
seven-bar waveform only holds together from 64px up; at 32px its bars and gaps
are a pixel each and smear into a block, so that range gets five, and 24px and
below get three fat ones. Fewer, thicker shapes beat more detail every time at
small sizes.

Run it from the repository root:  python packaging/make_icon.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).parent / "harvwave.ico"
PREVIEW = Path(__file__).parent / "harvwave-icon-preview.png"

# The sizes Windows actually asks for. 20 and 40 are used by the Start menu and
# by larger display scalings; leaving them out makes Windows scale 16 or 32,
# which looks soft.
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

# Drawn 4x and scaled down: Pillow has no anti-aliasing of its own, so the
# rounded ends and the tile corners come out stepped without this.
SUPERSAMPLE = 4

# A vertical gradient, blue into cyan. Flat enough to stay calm in a taskbar,
# with enough shift to not look like a solid block next to other icons.
TOP_COLOUR = (37, 99, 235)
BOTTOM_COLOUR = (6, 182, 212)
BAR_COLOUR = (255, 255, 255)

# All geometry is on a 32-unit grid, whatever the output size.
GRID = 32
CORNER = 7.0

# Bar lengths, centred vertically. Symmetrical, because a waveform that tails
# off to one side reads as an arrow pointing somewhere.
LARGE_BARS = (9.0, 15.0, 21.0, 25.0, 21.0, 15.0, 9.0)
LARGE_WIDTH, LARGE_GAP = 2.2, 1.3

# The same shape with the outer pair dropped and the rest fattened, so it still
# reads as a wave where seven bars would not.
MEDIUM_BARS = (14.0, 21.0, 25.0, 21.0, 14.0)
MEDIUM_WIDTH, MEDIUM_GAP = 3.1, 2.0

# With only three there is no wave left to be symmetrical about, so a slight
# lean keeps it from reading as a plain bar chart.
SMALL_BARS = (13.0, 22.0, 16.0)
SMALL_WIDTH, SMALL_GAP = 4.6, 3.0

# Where each drawing takes over.
SMALL_UNTIL = 24
MEDIUM_UNTIL = 48


def _lerp(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def _gradient(side: int) -> Image.Image:
    """A one-pixel-wide gradient stretched out, which is cheap and exact."""
    column = Image.new("RGB", (1, side))
    for y in range(side):
        column.putpixel((0, y), _lerp(TOP_COLOUR, BOTTOM_COLOUR, y / max(side - 1, 1)))
    return column.resize((side, side), Image.BILINEAR)


def _tile_mask(side: int, scale: float) -> Image.Image:
    """The rounded square the gradient shows through."""
    mask = Image.new("L", (side, side), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, side - 1, side - 1), radius=CORNER * scale, fill=255,
    )
    return mask


def draw(size: int) -> Image.Image:
    scale = size / GRID * SUPERSAMPLE
    side = size * SUPERSAMPLE

    tile = _gradient(side)
    tile.putalpha(_tile_mask(side, scale))

    # A faint light edge along the top, so the tile has an edge of its own
    # against a dark taskbar rather than dissolving into it.
    sheen = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).rounded_rectangle(
        (0, 0, side - 1, side - 1), radius=CORNER * scale,
        outline=(255, 255, 255, 46), width=max(1, round(scale * 0.55)),
    )
    tile = Image.alpha_composite(tile, sheen)

    if size <= SMALL_UNTIL:
        bars, width, gap = SMALL_BARS, SMALL_WIDTH, SMALL_GAP
    elif size <= MEDIUM_UNTIL:
        bars, width, gap = MEDIUM_BARS, MEDIUM_WIDTH, MEDIUM_GAP
    else:
        bars, width, gap = LARGE_BARS, LARGE_WIDTH, LARGE_GAP

    pen = ImageDraw.Draw(tile)
    span = len(bars) * width + (len(bars) - 1) * gap
    left = (GRID - span) / 2
    half_w = width * scale / 2
    middle = GRID / 2 * scale

    for index, length in enumerate(bars):
        centre_x = (left + index * (width + gap) + width / 2) * scale
        half_h = length * scale / 2
        # A rounded rectangle rather than a line: Pillow has no round line cap,
        # and square ends look blunt against the tile's own curves.
        pen.rounded_rectangle(
            (centre_x - half_w, middle - half_h, centre_x + half_w, middle + half_h),
            radius=half_w,
            fill=BAR_COLOUR,
        )

    return tile.resize((size, size), Image.LANCZOS)


def preview(frames: dict[int, Image.Image]) -> None:
    """A sheet of every size at actual scale, to judge the small ones by.

    The 256px version always looks fine; whether the icon works is decided at
    16 and 24, and only seeing them at their real size tells you that.
    """
    pad = 16
    shown = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    width = pad * (len(shown) + 1) + sum(shown)
    sheet = Image.new("RGBA", (width, 256 + pad * 2), (22, 27, 34, 255))
    x = pad
    for size in shown:
        sheet.alpha_composite(frames[size], (x, pad + (256 - size) // 2))
        x += size + pad
    sheet.save(PREVIEW)
    print(f"wrote {PREVIEW} ({PREVIEW.stat().st_size:,} bytes)")


def main() -> None:
    frames = {size: draw(size) for size in SIZES}
    # Pillow writes the whole set from one call, taking the others as extra
    # frames, so the largest has to be the one saved.
    frames[max(SIZES)].save(OUT, format="ICO", sizes=[(s, s) for s in SIZES])
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes, sizes {', '.join(map(str, SIZES))})")
    preview(frames)


if __name__ == "__main__":
    main()
