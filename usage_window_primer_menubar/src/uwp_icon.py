"""The tray's app icon: the primer mark read as a gauge on a dawn tile, drawn as SVG text.

The motif is the menu-bar glyph's primer mark
(`PrimerMark.swift`) read as a gauge; the "dawn" palette is an indigo to warm orange tile
with a white arc and an amber spark; and the Swift runtime Dock icon is dropped, so the
bundle's icon built from these drawings is the app's only icon. The gauge's track is a
full gray circle, and the white run over it is exactly the glyph's 300-degree arc, so the
glyph's 60-degree gap (10 to 12 o'clock) reads as the unfilled
part of the gauge.

Every art constant lives here, in one place; the geometry restates `PrimerMark.swift`'s
24-unit grid (y down), and the tests pin both sides. `large_svg` is the drawing above 32
pixels, `small_svg` the flat one at 32 and below. The committed copies sit in `icon/`
beside the entry script; `stale` and `write_all` check and rewrite them, atomically.

Entry point assumptions: imported with `src/` and the shared libraries on `sys.path`
(`uwp_libs.install` has run), so `atomic_write` imports.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Final

import atomic_write

#: Apple's icon canvas, and the rounded tile inside it.
VIEW: Final = 1024
TILE_ORIGIN: Final = 100
TILE_SIDE: Final = 824
TILE_RADIUS: Final = 185
#: The hairline: 3 wide, inset 1.5, white at 18%.
HAIRLINE: Final = (
    '<rect x="101.5" y="101.5" width="821" height="821" rx="184" fill="none" '
    'stroke="#ffffff" stroke-opacity="0.18" stroke-width="3"/>'
)
#: The dawn sky: a vertical gradient on the large tile (top, bottom), one blend on the small.
SKY: Final = ("#26346a", "#c4673f")
SMALL_SKY: Final = "#4b3f66"
#: Pixels per grid unit; the grid's center lands on the canvas center.
LARGE_SCALE: Final = 30.0
SMALL_SCALE: Final = 34.0

# The primer mark, restated from PrimerMark.swift on its 24-unit grid, y down.
#: Side of the design grid, and its center.
GRID: Final = 24.0
CENTER: Final = (12.0, 12.0)
#: The arc: radius, stroke width, start angle, and sweep, in degrees.
ARC_RADIUS: Final = 9.0
ARC_LINE_WIDTH: Final = 2.2
ARC_START_DEGREES: Final = -90.0
ARC_SWEEP_DEGREES: Final = 300.0
#: The 4-point spark's tip radius.
SPARK_OUTER_RADIUS: Final = 5.4

#: Colors: the gauge's gray track, its white run, the amber spark.
TRACK_COLOR: Final = "#9aa1b2"
PROGRESS_COLOR: Final = "#ffffff"
SPARK_COLOR: Final = "#ffd166"
#: The spark's glow: amber at 85%, blurred this many grid units.
GLOW_OPACITY: Final = 0.85
GLOW_BLUR: Final = 1.1
#: An SVG arc sweeping more than this many degrees takes the large-arc flag.
HALF_TURN_DEGREES: Final = 180.0

#: The committed drawings, in `icon/` beside the entry script.
ICON_DIR: Final = Path(__file__).resolve().parents[1] / "icon"
LARGE_NAME: Final = "app-icon.svg"
SMALL_NAME: Final = "app-icon-small.svg"


def num(value: float) -> str:
    """A coordinate as short text: no trailing zeros, no exponent."""
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def point_at(degrees: float) -> tuple[float, float]:
    """The point on the arc's circle at `degrees`, y down (90 is straight below)."""
    radians = math.radians(degrees)
    return (
        CENTER[0] + ARC_RADIUS * math.cos(radians),
        CENTER[1] + ARC_RADIUS * math.sin(radians),
    )


def progress_path() -> str:
    """The glyph's arc as an SVG path: from the start angle through the whole sweep."""
    start = point_at(ARC_START_DEGREES)
    end = point_at(ARC_START_DEGREES + ARC_SWEEP_DEGREES)
    large = 1 if ARC_SWEEP_DEGREES > HALF_TURN_DEGREES else 0
    radius = num(ARC_RADIUS)
    return (
        f"M{num(start[0])} {num(start[1])} "
        f"A{radius} {radius} 0 {large} 1 {num(end[0])} {num(end[1])}"
    )


def spark_path() -> str:
    """The concave 4-point spark: quadratic curves between tips, through the center."""
    cx, cy = CENTER
    tips = (
        (cx, cy - SPARK_OUTER_RADIUS),
        (cx + SPARK_OUTER_RADIUS, cy),
        (cx, cy + SPARK_OUTER_RADIUS),
        (cx - SPARK_OUTER_RADIUS, cy),
    )
    control = f"Q{num(cx)} {num(cy)}"
    steps = "".join(f" {control} {num(x)} {num(y)}" for x, y in (*tips[1:], tips[0]))
    return f"M{num(tips[0][0])} {num(tips[0][1])}{steps} Z"


def on_grid(scale: float, body: str) -> str:
    """`body`, drawn on the mark's grid at `scale`, the grid's center at the canvas's."""
    x = VIEW / 2 - CENTER[0] * scale
    y = VIEW / 2 - CENTER[1] * scale
    return f'<g transform="translate({num(x)} {num(y)}) scale({num(scale)})">{body}</g>'


def tile(fill: str) -> str:
    """The rounded tile in `fill`."""
    side, corner = num(TILE_SIDE), num(TILE_RADIUS)
    return (
        f'<rect x="{TILE_ORIGIN}" y="{TILE_ORIGIN}" width="{side}" height="{side}" '
        f'rx="{corner}" fill="{fill}"/>'
    )


def fade(ident: str, colors: tuple[str, str]) -> str:
    """A vertical linear gradient named `ident`, top color to bottom color."""
    return (
        f'<linearGradient id="{ident}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{colors[0]}"/>'
        f'<stop offset="1" stop-color="{colors[1]}"/></linearGradient>'
    )


def blur(ident: str, deviation: float) -> str:
    """A Gaussian blur filter named `ident`, with room around the shape for the spread."""
    return (
        f'<filter id="{ident}" x="-100%" y="-100%" width="300%" height="300%">'
        f'<feGaussianBlur stdDeviation="{num(deviation)}"/></filter>'
    )


def svg(body: str) -> str:
    """The whole document around `body`, ending in one newline."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {VIEW} {VIEW}" '
        f'width="{VIEW}" height="{VIEW}">{body}</svg>\n'
    )


def gauge() -> str:
    """The full gray track, then the glyph's white arc over it, both on the grid."""
    width = num(ARC_LINE_WIDTH)
    return (
        f'<circle cx="{num(CENTER[0])}" cy="{num(CENTER[1])}" r="{num(ARC_RADIUS)}" '
        f'fill="none" stroke="{TRACK_COLOR}" stroke-width="{width}"/>'
        f'<path d="{progress_path()}" fill="none" stroke="{PROGRESS_COLOR}" '
        f'stroke-width="{width}" stroke-linecap="round"/>'
    )


def glow() -> str:
    """The spark again, amber and blurred, under the crisp spark."""
    return (
        f'<path d="{spark_path()}" fill="{SPARK_COLOR}" '
        f'fill-opacity="{num(GLOW_OPACITY)}" filter="url(#glow)"/>'
    )


def spark() -> str:
    """The crisp amber spark."""
    return f'<path d="{spark_path()}" fill="{SPARK_COLOR}"/>'


def large_svg() -> str:
    """The icon above 32 pixels: dawn gradient, hairline, gauge, glow, spark."""
    defs = "<defs>" + fade("sky", SKY) + blur("glow", GLOW_BLUR) + "</defs>"
    body = (
        defs
        + tile("url(#sky)")
        + HAIRLINE
        + on_grid(LARGE_SCALE, gauge() + glow() + spark())
    )
    return svg(body)


def small_svg() -> str:
    """The icon at 32 pixels and below: a flat sky, a bigger gauge, a flat spark."""
    return svg(tile(SMALL_SKY) + on_grid(SMALL_SCALE, gauge() + spark()))


def drawings(folder: Path = ICON_DIR) -> dict[Path, str]:
    """Each committed drawing's path under `folder`, and the text it must hold."""
    return {folder / LARGE_NAME: large_svg(), folder / SMALL_NAME: small_svg()}


def _current(path: Path, text: str) -> bool:
    """Whether `path` holds exactly `text`; a missing file is not current."""
    try:
        return path.read_bytes() == text.encode("utf-8")
    except FileNotFoundError:
        return False


def stale(folder: Path = ICON_DIR) -> list[Path]:
    """The drawings under `folder` that are missing or differ from what is drawn now.

    An unreadable file raises its `OSError`, which the entry script reports as exit 1.
    """
    return [path for path, text in drawings(folder).items() if not _current(path, text)]


def write_all(folder: Path = ICON_DIR) -> list[Path]:
    """Write both drawings under `folder`, atomically, making it as needed."""
    folder.mkdir(parents=True, exist_ok=True)
    written = drawings(folder)
    for path, text in written.items():
        atomic_write.replace_text(path, text)
    return list(written)
