"""Images in the terminal: half blocks, two pixels a character, with the markers over them"""
import numpy as np

from ...plots import colormap
from ...plots.frame import Axis
from .canvas import EDGE, RAMP, RESET, band_rows, bg, fg, rgb, scale


def resample(data: np.ndarray, rows: int, cols: int) -> np.ndarray:
    """Shrink (or stretch) to rows x cols, keeping the peak of every bin"""
    out = data
    for axis, n in ((0, rows), (1, cols)):
        src = out.shape[axis]
        if n < src:
            edges = np.linspace(0, src, n + 1).astype(int)[:-1]
            out = np.maximum.reduceat(out, edges, axis=axis)
        elif n > src:
            idx = np.minimum((np.arange(n) * src // n), src - 1)
            out = np.take(out, idx, axis=axis)
    return out

def draw_image(data: np.ndarray, cmap: str, cols: int, rows: int, use_color: bool) -> list[list[str]]:
    """rows x cols cells, each a half block (or a ramp character) with its own color codes"""
    img = resample(np.asarray(data, dtype=np.uint8), rows * 2, cols)
    lut = colormap.lut(cmap)
    out = []
    for r in range(rows):
        top, bot = img[2 * r], img[2 * r + 1]
        if use_color:
            out.append([f"{fg(tuple(lut[a]))}{bg(tuple(lut[b]))}▀" for a, b in zip(top.tolist(), bot.tolist(), strict=True)])
        else:
            avg = (top.astype(np.int32) + bot) // 2
            out.append([RAMP[min(int(v) * len(RAMP) // 256, len(RAMP) - 1)] for v in avg])
    return out

def join(cells: list[list[str]], use_color: bool) -> list[str]:
    return ["".join(row) + (RESET if use_color else "") for row in cells]

def draw_image_marks(cells: list[list[str]], ax: Axis, xr, yr, use_color: bool):
    """Band edges and vline markers as vertical lines over an image, point markers (on a level axis) as a
    triangle and label, written over the cells"""
    rows = len(cells)
    cols = len(cells[0]) if rows else 0
    if not cols:
        return
    def col(v):
        return int(scale(v, xr[0], xr[1], cols))
    def put(r, c, text, color):
        for k, ch in enumerate(text):
            if 0 <= r < rows and 0 <= c + k < cols:
                cells[r][c + k] = f"{RESET}{fg(rgb(color))}{ch}{RESET}" if use_color else ch
    def vline(v, color, top=0, btm=rows - 1):
        for r in range(top, btm + 1):
            put(r, col(v), "│", color)
    level = ax.ymin is not None # an image without a y range ignores y spans
    for b in ax.bands:
        top, btm = band_rows(b, yr, rows * 2) if level else (0, rows * 2 - 1)
        top, btm = top // 2, btm // 2
        for v in (b.lo, b.hi):
            if xr[0] <= v <= xr[1]:
                vline(v, EDGE, top, btm)
        if level and (b.ylo is not None or b.yhi is not None):
            for r in (top, btm):
                for c in range(col(max(b.lo, xr[0])), col(min(b.hi, xr[1])) + 1):
                    put(r, c, "─", EDGE)
    for b in ax.bands:
        if b.label and xr[0] <= b.lo <= xr[1]:
            put(rows - 1, col(b.lo) + 1, b.label, b.color)
    for m in ax.markers:
        if m.kind == "hline":
            if level and yr[0] <= m.y <= yr[1]:
                r = (rows * 2 - 1 - int(scale(m.y, yr[0], yr[1], rows * 2))) // 2
                for c in range(0, cols, 2):
                    put(r, c, "╌", m.color)
                if m.label:
                    put(r, cols - len(m.label), m.label, m.color)
            continue
        if not xr[0] <= m.x <= xr[1]:
            continue
        if m.kind == "vline" or ax.ymin is None: # no level axis: a point is only a frequency
            vline(m.x, m.color)
            if m.label:
                put(0, col(m.x) + 1, m.label, m.color)
            continue
        row = (rows * 2 - 1 - int(scale(m.y, yr[0], yr[1], rows * 2))) // 2
        above = row > 0
        put(row - 1 if above else row + 1, col(m.x), ("▼" if above else "▲") + m.label, m.color)

