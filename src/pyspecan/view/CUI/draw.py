"""Draw frames as text, no plotting libraries

Traces are drawn with braille characters (2x4 dots per cell), images with half
blocks (two pixels per cell) in 24-bit color, or a character ramp without color.
`draw_frame` returns lines of text, the caller decides where they go.
"""
import numpy as np

from ...plots.format import fmt_log10
from ...plots.frame import Axis, Frame, Trace, fmt_time
from .canvas import DIM, EDGE, RESET, Canvas, band_rows, fmt_hz, fmt_num, scale
from .images import draw_image, draw_image_marks, join


def _extent(lo, hi, arrays, pad=0.05):
    if lo is not None and hi is not None:
        return float(lo), float(hi)
    vals = [a[np.isfinite(a)] for a in arrays if len(a)]
    vals = [v for v in vals if len(v)]
    if not vals:
        return (0.0, 1.0) if lo is None or hi is None else (lo, hi)
    mn, mx = min(v.min() for v in vals), max(v.max() for v in vals)
    if mn == mx:
        mn, mx = mn - 0.5, mx + 0.5
    p = (mx - mn) * pad
    return (float(mn - p) if lo is None else lo), (float(mx + p) if hi is None else hi)

def _trace_x(t: Trace, ax: Axis) -> np.ndarray:
    """A trace's x values, see Trace: one point per bin across the x range, or the index"""
    if t.x is not None:
        return np.asarray(t.x, dtype=np.float64)
    n = len(t.y)
    if ax.xmin is None or ax.xmax is None:
        return np.arange(n, dtype=np.float64)
    return ax.xmin + np.arange(n) * ((ax.xmax - ax.xmin) / max(n, 1))

def _draw_trace(cv: Canvas, t: Trace, x, xr, yr, use_color):
    y = np.asarray(t.y, dtype=np.float64)
    ok = np.isfinite(y)
    if not ok.any():
        return
    py = (cv.h - 1) - scale(np.where(ok, y, yr[0]), yr[0], yr[1], cv.h)
    n = len(y)
    px = scale(x, xr[0], xr[1], cv.w)
    if t.kind == "scatter":
        for a, b, k in zip(px, py, ok, strict=True):
            if k:
                cv.dot(int(a), int(b), t.color)
        return
    if t.x is None and n > cv.w: # more points than dot columns: draw each column's min..max
        edges = np.linspace(0, n, cv.w + 1).astype(int)
        prev = None
        for c in range(cv.w):
            seg = py[edges[c]:max(edges[c + 1], edges[c] + 1)]
            lo, hi = int(seg.min()), int(seg.max())
            if prev is not None: # reach back to the previous column so the line stays connected
                lo, hi = min(lo, prev), max(hi, prev)
            cv.line(c, lo, c, hi, t.color)
            prev = int(seg[-1])
        return
    for i in range(1, n):
        if ok[i] and ok[i - 1]:
            cv.line(int(px[i - 1]), int(py[i - 1]), int(px[i]), int(py[i]), t.color)

def _draw_marks(cv: Canvas, ax: Axis, xr, yr):
    """Band edges and vline markers as dim vertical lines (a band with a y span as a box), hline markers
    as a dashed horizontal line, point markers as a triangle and label"""
    def col(v):
        return int(scale(v, xr[0], xr[1], cv.w))
    for b in ax.bands:
        top, btm = band_rows(b, yr, cv.h)
        for v in (b.lo, b.hi):
            if xr[0] <= v <= xr[1]:
                cv.line(col(v), top, col(v), btm, EDGE)
        if b.ylo is not None or b.yhi is not None:
            a, z = col(max(b.lo, xr[0])), col(min(b.hi, xr[1]))
            for r in (top, btm):
                cv.line(a, r, z, r, EDGE)
        if b.label and xr[0] <= b.lo <= xr[1]:
            cv.text(btm // 4, col(b.lo) // 2 + 1, b.label, b.color)
    for m in ax.markers:
        if m.kind == "hline":
            if yr[0] <= m.y <= yr[1]:
                r = (cv.h - 1) - int(scale(m.y, yr[0], yr[1], cv.h))
                for c in range(0, cv.w, 3): # dashed
                    cv.dot(c, r, m.color)
                if m.label:
                    cv.text(r // 4, cv.cols - len(m.label), m.label, m.color)
            continue
        if not xr[0] <= m.x <= xr[1]:
            continue
        c = col(m.x) // 2
        if m.kind == "vline":
            cv.line(col(m.x), 0, col(m.x), cv.h - 1, m.color)
            continue
        row = (cv.h - 1 - int(scale(m.y, yr[0], yr[1], cv.h))) // 4
        above = row > 0
        cv.text(row - 1 if above else row + 1, c, "▼" if above else "▲", m.color)
        cv.text(row - 1 if above else row + 1, c + 1, m.label, m.color)


def _log_x(ax: Axis) -> Axis:
    """The axis with every x as its log10 (a log x axis is then drawn like a linear one)"""
    from dataclasses import replace
    lg = lambda v: float(np.log10(max(v, 1e-300)))
    traces = [replace(t, x=np.log10(np.maximum(np.asarray(t.x, dtype=np.float64), 1e-300))) if t.x is not None else t for t in ax.traces]
    return replace(ax, xmin=None if ax.xmin is None else lg(ax.xmin), xmax=None if ax.xmax is None else lg(ax.xmax), traces=traces,
                   markers=[replace(m, x=lg(m.x)) for m in ax.markers],
                   bands=[replace(b, lo=lg(b.lo), hi=lg(b.hi)) for b in ax.bands])

def draw_axis(ax: Axis, image_data, width: int, height: int, use_color=True) -> list[str]:
    """One axis in a width x height box of text"""
    xlog = ax.xlog
    if xlog:
        ax = _log_x(ax)
    image = ax.image
    is_image = image is not None
    span = image.span if image is not None and ax.ymin is None else None # a scrolling image's rows as time back from the newest
    show_y = not is_image or ax.ymin is not None or bool(span)
    arrays_y = [np.asarray(t.y, dtype=np.float64) for t in ax.traces]
    arrays_x = [_trace_x(t, ax) for t in ax.traces]
    xr = _extent(ax.xmin, ax.xmax, arrays_x)
    yr = (-span, 0.0) if span else _extent(ax.ymin, ax.ymax, arrays_y) if show_y else (0.0, 1.0)

    # y labels, evenly spaced rows
    plot_rows = max(height - 1, 1)
    ticks = max(2, min(8, plot_rows // 3 + 1)) if show_y else 0
    labels: dict[int, str] = {}
    for i in range(ticks):
        row = round(i * (plot_rows - 1) / (ticks - 1))
        fy = ((lambda v: fmt_time(-v, span)) if span else fmt_log10 if ax.yfmt == "log10" else fmt_hz if ax.yfmt == "freq"
              else (lambda v: fmt_hz(10.0 ** v)) if ax.yfmt == "logfreq" else fmt_num)
        labels[row] = fy(yr[1] - i / (ticks - 1) * (yr[1] - yr[0]))
    lw = min(max((len(s) for s in labels.values()), default=0) + 1, 10)
    cols = max(width - lw - 1, 4)
    if ax.square: # a braille cell is 2 dots wide, 4 tall: twice the columns make a square
        cols = min(cols, plot_rows * 2)

    # plot area
    if image is not None:
        cells = draw_image(image_data if image_data is not None else image.data, image.cmap, cols, plot_rows, use_color)
        draw_image_marks(cells, ax, xr, yr, use_color)
        body = join(cells, use_color)
    else:
        cv = Canvas(cols, plot_rows)
        for t, x in zip(ax.traces, arrays_x, strict=True):
            _draw_trace(cv, t, x, xr, yr, use_color)
        _draw_marks(cv, ax, xr, yr)
        body = cv.lines(use_color)
    if ax.levels is not None and body: # the levels the colors span, on the bottom row
        text = f"{fmt_num(ax.levels.lo)} to {fmt_num(ax.levels.hi)}"
        body[-1] = (DIM + text + RESET if use_color else text) + _skip_visible(body[-1], len(text))
    if ax.offscale:
        marker = "^ above range" if ax.offscale == "above" else "v below range"
        row = 0 if ax.offscale == "above" else len(body) - 1
        body[row] = (DIM + marker + RESET if use_color else marker) + _skip_visible(body[row], len(marker))

    lines = []
    for r, row in enumerate(body):
        label = labels.get(r, "")[:lw - 1].rjust(lw - 1)
        lines.append(f"{label}│{row}")

    # x labels
    if ax.xfmt == "freq":
        fmt = fmt_hz
    elif ax.xfmt == "time":
        def fmt_span(v):
            return fmt_time(v, xr[1] - xr[0])
        fmt = fmt_span
    else:
        fmt = fmt_num
    if xlog: # the ticks are log10 of the values
        lin = fmt
        def fmt(v):
            return lin(10.0 ** v)
    n = 5 if cols >= 50 else 3
    axis_row = [" "] * (lw + cols)
    for i in range(n):
        text = fmt(xr[0] + i / (n - 1) * (xr[1] - xr[0]))
        start = lw + round(i / (n - 1) * (cols - 1)) - (0 if i == 0 else len(text) if i == n - 1 else len(text) // 2)
        start = max(0, min(start, len(axis_row) - len(text)))
        axis_row[start:start + len(text)] = text
    lines.append("".join(axis_row))
    return lines

def _skip_visible(line: str, n: int) -> str:
    """`line` without its first n visible characters (escape sequences are kept)"""
    out, seen, i = [], 0, 0
    while i < len(line):
        if line[i] == "\x1b":
            j = line.index("m", i) + 1
            out.append(line[i:j])
            i = j
        else:
            if seen >= n:
                out.append(line[i])
            seen += 1
            i += 1
    return "".join(out)

def readout_lines(readout, width: int, limit: int, use_color=True) -> list[str]:
    """`label: value` items packed into lines of at most `width` characters, at most `limit` lines"""
    lines, cur = [], ""
    for label, value in readout:
        item = f"{label}: {value}"[:width]
        if cur and len(cur) + 2 + len(item) > width:
            lines.append(cur)
            cur = ""
        cur = f"{cur}  {item}" if cur else item
    if cur:
        lines.append(cur)
    lines = lines[:max(limit, 0)]
    return [DIM + line + RESET if use_color else line for line in lines]

def table_lines(table, width: int, limit: int, use_color=True) -> list[str]:
    """The marker table as aligned text rows, at most `limit` lines (a header plus rows)"""
    if table is None or not table.rows or limit < 2:
        return []
    rows = [[str(c) for c in r.cells] for r in table.rows]
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    w[-1] = max(w[-1], 0)
    lines = ["  ".join(c.ljust(w[i]) for i, c in enumerate(r))[:width].rstrip() for r in rows]
    lines = lines[:limit]
    return [DIM + line + RESET if use_color and k and not rows[k][0] else line for k, line in enumerate(lines)]

def draw_frame(frame: Frame, images: list, width: int, height: int, use_color=True) -> list[str]:
    """A frame as text lines in a width x height box. `images[i]` is axis i's full image data (see Scroller)"""
    title = frame.title[:width]
    lines = [DIM + title + RESET if use_color else title] if title else []
    n = max(len(frame.axes), 1)
    ro = readout_lines(frame.readout, width, min(4, (height - len(lines) - 3 * n) // 2), use_color)
    tb = table_lines(frame.table, width, min(8, (height - len(lines) - len(ro) - 3 * n) // 2), use_color)
    ro += tb
    avail = height - len(lines) - len(ro)
    each = max(avail // n, 3)
    for i, ax in enumerate(frame.axes):
        lines += draw_axis(ax, images[i] if i < len(images) else None, width, each, use_color)
    return lines + ro

