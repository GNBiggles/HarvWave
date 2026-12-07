"""Draw harvwave.ico, the icon Windows shows for the app.

The mark is a waveform with an H standing in the middle of it. The letter is
made from the two tallest bars of the wave, joined by a crossbar, so it reads
as sound and as the initial at once rather than as two drawings glued
together.

Windows wants a real .ico holding several sizes: the taskbar, the Start menu,
Explorer's various views and the title bar each reach for a different one.
Each is drawn here rather than scaled from one master, because the detail that
makes a 256px icon good is what ruins it at 16px. So the wave either side of
the H thins from two bars to one below 32px: at that size four flanking bars
are a pixel of white and a pixel of gap repeated, which smears into a block
and takes the H down with it.

Run it from the repository root:  python packaging/make_icon.py
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).parent / "harvwave.ico"
PREVIEW = Path(__file__).parent / "harvwave-icon-preview.png"

# The sizes Windows actually asks for. 20 and 40 belong to the Start menu and
# to the larger display scalings; without them Windows scales 16 or 32 itself
# and the result looks soft.
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

# Drawn 4x and scaled down: Pillow does not anti-alias, so the rounded ends and
# the tile corners come out stepped without this.
SUPERSAMPLE = 4

# A vertical gradient, blue into cyan: calm enough for a taskbar, with enough
# shift not to read as a solid block beside other icons.
TOP_COLOUR = (37, 99, 235)
BOTTOM_COLOUR = (6, 182, 212)
MARK_COLOUR = (255, 255, 255)

# All geometry is on a 32-unit grid, whatever the output size.
GRID = 32.0
CORNER = 7.0


@dataclass(frozen=True)
class Layout:
    """One drawing of the mark: the wave either side, and the H between."""

    wave: tuple[float, ...]   # bar lengths for one side, outermost first
    wave_width: float
    gap: float
    h_height: float
    h_width: float            # outer edge to outer edge of the two uprights
    h_stroke: float           # how thick one upright is
    crossbar: float           # how thick the bar joining them is


# Two bars a side, growing toward the H, so the eye is carried into the letter.
FULL = Layout(wave=(10.0, 16.0), wave_width=2.3, gap=1.9,
              h_height=25.0, h_width=9.5, h_stroke=2.6, crossbar=2.4)

# One bar a side and everything thicker. Fewer, fatter shapes beat more detail
# every time once the pixels run out.
COMPACT = Layout(wave=(14.0,), wave_width=3.0, gap=2.6,
                 h_height=25.0, h_width=12.0, h_stroke=3.2, crossbar=3.0)

# At or below this, the four flanking bars stop resolving.
COMPACT_UNTIL = 24


def _lerp(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def _gradient(side: int) -> Image.Image:
    """A one-pixel-wide gradient stretched across, which is cheap and exact."""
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


def _tile(side: int, scale: float) -> Image.Image:
    tile = _gradient(side)
    tile.putalpha(_tile_mask(side, scale))
    # A faint light edge, so the tile keeps an outline of its own against a
    # dark taskbar rather than dissolving into it.
    sheen = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).rounded_rectangle(
        (0, 0, side - 1, side - 1), radius=CORNER * scale,
        outline=(255, 255, 255, 46), width=max(1, round(scale * 0.55)),
    )
    return Image.alpha_composite(tile, sheen)


def draw(size: int) -> Image.Image:
    plan = COMPACT if size <= COMPACT_UNTIL else FULL
    scale = size / GRID * SUPERSAMPLE
    side = size * SUPERSAMPLE

    image = _tile(side, scale)
    pen = ImageDraw.Draw(image)
    middle = GRID / 2 * scale

    def bar(centre_x: float, length: float, width: float) -> None:
        half_w, half_h = width * scale / 2, length * scale / 2
        x = centre_x * scale
        # Rounded rectangles rather than lines: Pillow has no round line cap,
        # and square ends look blunt against the tile's own curves.
        pen.rounded_rectangle(
            (x - half_w, middle - half_h, x + half_w, middle + half_h),
            radius=half_w, fill=MARK_COLOUR,
        )

    side_span = len(plan.wave) * plan.wave_width + (len(plan.wave) - 1) * plan.gap
    total = side_span * 2 + plan.gap * 2 + plan.h_width
    cursor = (GRID - total) / 2 + plan.wave_width / 2

    for length in plan.wave:
        bar(cursor, length, plan.wave_width)
        cursor += plan.wave_width + plan.gap

    left_upright = cursor - plan.wave_width / 2 + plan.h_stroke / 2
    right_upright = left_upright + plan.h_width - plan.h_stroke
    bar(left_upright, plan.h_height, plan.h_stroke)
    bar(right_upright, plan.h_height, plan.h_stroke)
    half_cross = plan.crossbar * scale / 2
    pen.rounded_rectangle(
        (left_upright * scale, middle - half_cross,
         right_upright * scale, middle + half_cross),
        radius=half_cross, fill=MARK_COLOUR,
    )

    cursor = right_upright + plan.h_stroke / 2 + plan.gap + plan.wave_width / 2
    for length in reversed(plan.wave):
        bar(cursor, length, plan.wave_width)
        cursor += plan.wave_width + plan.gap

    return image.resize((size, size), Image.LANCZOS)


def preview(frames: dict[int, Image.Image]) -> None:
    """A sheet of every size at its true scale, to judge the small ones by.

    The 256px version always looks fine. Whether an icon works is settled at 16
    and 24, and nothing but seeing them at their real size tells you that.
    """
    pad = 16
    largest = max(frames)
    width = pad + sum(size + pad for size in sorted(frames))
    sheet = Image.new("RGBA", (width, largest + pad * 2), (22, 27, 34, 255))
    x = pad
    for size in sorted(frames):
        sheet.alpha_composite(frames[size], (x, pad + (largest - size) // 2))
        x += size + pad
    sheet.save(PREVIEW)
    print(f"wrote {PREVIEW} ({PREVIEW.stat().st_size:,} bytes)")


def main() -> None:
    frames = {size: draw(size) for size in SIZES}
    # Pillow writes the whole set from one call, taking the rest as extra
    # frames, so the largest has to be the one saved.
    frames[max(SIZES)].save(OUT, format="ICO", sizes=[(s, s) for s in SIZES])
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes, sizes {', '.join(map(str, SIZES))})")
    preview(frames)


if __name__ == "__main__":
    main()
