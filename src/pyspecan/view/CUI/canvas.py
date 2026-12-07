"""A terminal canvas: braille dots for lines, ANSI colors, short number labels"""
import numpy as np

from ...plots.frame import Band

RESET = "\x1b[0m"
DIM = "\x1b[2m"
RAMP = " .:-=+*#%@"

# braille dot bits, [dot column][dot row]
_BITS = ((0x01, 0x02, 0x04, 0x40), (0x08, 0x10, 0x20, 0x80))

def rgb(hexcolor: str) -> tuple[int, int, int]:
    h = hexcolor.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)

def fg(rgb) -> str:
    return "\x1b[38;2;%d;%d;%dm" % rgb

def bg(rgb) -> str:
    return "\x1b[48;2;%d;%d;%dm" % rgb

# --- number formatting --- #
def fmt_hz(v: float) -> str:
    for scale, suffix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if abs(v) >= scale:
            return f"{v/scale:.3f}".rstrip("0").rstrip(".") + suffix
    return f"{v:.0f}"

def fmt_num(v: float) -> str:
    if v != 0 and (abs(v) >= 10000 or abs(v) < 0.01):
        return f"{v:.1e}"
    return f"{v:.2f}".rstrip("0").rstrip(".") if abs(v) < 100 else f"{v:.0f}"

# --- braille canvas --- #
class Canvas:
    """cols x rows characters, each a 2x4 dot grid"""
    def __init__(self, cols: int, rows: int):
        self.cols, self.rows = cols, rows
        self.w, self.h = cols * 2, rows * 4
        self.bits = np.zeros((rows, cols), dtype=np.uint16)
        self.color: list[list] = [[None] * cols for _ in range(rows)]
        self.over: dict[tuple[int, int], tuple[str, str | None]] = {} # (row, col) -> (char, color), drawn over the dots

    def dot(self, x: int, y: int, color):
        if 0 <= x < self.w and 0 <= y < self.h:
            r, c = y >> 2, x >> 1
            self.bits[r, c] |= _BITS[x & 1][y & 3]
            self.color[r][c] = color

    def text(self, row: int, col: int, text: str, color):
        """Write characters over the cells, clipped to the canvas"""
        for k, ch in enumerate(text):
            if 0 <= row < self.rows and 0 <= col + k < self.cols:
                self.over[(row, col + k)] = (ch, color)

    def line(self, x0: int, y0: int, x1: int, y1: int, color):
        """Bresenham"""
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        for _ in range(dx - dy + 2): # bounded, never loops forever on bad input
            self.dot(x0, y0, color)
            if x0 == x1 and y0 == y1:
                return
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def lines(self, use_color: bool) -> list[str]:
        out = []
        for r in range(self.rows):
            parts, prev = [], None
            for c in range(self.cols):
                bits = int(self.bits[r, c])
                ov = self.over.get((r, c))
                col = (ov[1] if ov else self.color[r][c] if bits else None) if use_color else None
                if col != prev:
                    parts.append(RESET if col is None else fg(rgb(col)))
                    prev = col
                parts.append(ov[0] if ov else chr(0x2800 + bits))
            if prev is not None:
                parts.append(RESET)
            out.append("".join(parts))
        return out

# --- axes --- #

def scale(v, lo, hi, n):
    """data -> dot coordinate in 0..n-1"""
    return np.clip(np.round((np.asarray(v, dtype=np.float64) - lo) / ((hi - lo) or 1.0) * (n - 1)), 0, n - 1).astype(int)

EDGE = "#6b6b6b"

def band_rows(b: Band, yr, n: int) -> tuple[int, int]:
    """The (top, bottom) dot / pixel rows of a band's y span out of n, the whole height without one"""
    top = 0 if b.yhi is None else (n - 1) - int(scale(b.yhi, yr[0], yr[1], n))
    btm = n - 1 if b.ylo is None else (n - 1) - int(scale(b.ylo, yr[0], yr[1], n))
    return min(top, btm), max(top, btm)
