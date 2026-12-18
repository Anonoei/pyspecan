"""A report: the plots' latest frames as one HTML page with the drawings inline (SVG, images as PNG), their readouts,
tables and limit logs. The page needs nothing to open or print; it is a snapshot, as an analyzer's screenshot is"""
import base64
import html
import struct
import zlib
from datetime import datetime, timezone

import numpy as np

from .. import settings
from . import colormap
from .export import trace_x
from .frame import Axis, Frame, fmt_time
from .parse import fmt_hz

W, H = 760, 280
LEFT, RIGHT, TOP, BOTTOM = 62, 12, 10, 40

STYLE = """body{font:14px/1.45 system-ui,sans-serif;max-width:820px;margin:2em auto;padding:0 1em;color:#1b1f23}
h1{font-size:1.6em;margin-bottom:.1em}h2{font-size:1.15em;margin:1.8em 0 .3em;border-bottom:1px solid #ccc;padding-bottom:.2em}
.meta{color:#555}table{border-collapse:collapse;margin:.4em 0}td,th{padding:.15em .8em .15em 0;text-align:left;vertical-align:top}
th{color:#555;font-weight:600}.read td:first-child{color:#555}svg{max-width:100%;height:auto;display:block;margin:.4em 0}
.plot{break-inside:avoid}.note{color:#777;font-style:italic}.fail{color:#b00020;font-weight:600}.pass{color:#1b7f3b}
@media print{body{margin:0}}"""

def esc(v) -> str:
    return html.escape(str(v), quote=True)

def darken(color: str, k: float = 0.72) -> str:
    """A color made for a dark screen as one for white paper"""
    c = color.lstrip("#")
    if len(c) != 6:
        return color
    return "#" + "".join(f"{int(int(c[i:i + 2], 16) * k):02x}" for i in (0, 2, 4))

def png(rgb: np.ndarray) -> bytes:
    """(rows, cols, 3) uint8 as a PNG file"""
    h, w, _ = rgb.shape
    raw = b"".join(b"\x00" + rgb[i].tobytes() for i in range(h))
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")

def nice_ticks(lo: float, hi: float, n: int = 6) -> list[float]:
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        return [lo]
    raw = (hi - lo) / n
    mag = 10 ** np.floor(np.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first = np.ceil(lo / step) * step
    return [float(first + i * step) for i in range(int((hi - first) / step) + 1)]

def label(v: float, kind: str, span: float) -> str:
    if kind == "freq":
        return fmt_hz(v)
    if kind == "logfreq":
        return fmt_hz(10 ** v)
    if kind == "time":
        return fmt_time(v, span)
    if kind == "log10":
        return f"1e{v:g}"
    return f"{v:.4g}"

def axis_svg(ax: Axis) -> str:
    """One axis as an SVG drawing, or a note for what a page can not show (3d)"""
    if ax.projection == "3d":
        return '<p class="note">3D axis: not drawn in the report.</p>'
    xs = [trace_x(t, ax) for t in ax.traces]
    ys = [np.asarray(t.y, dtype=np.float64) for t in ax.traces]
    xlo, xhi = ax.xmin, ax.xmax
    if xlo is None or xhi is None:
        allx = [v[np.isfinite(v)] for v in xs if len(v)]
        xlo = float(min(v.min() for v in allx)) if allx else 0.0
        xhi = float(max(v.max() for v in allx)) if allx else 1.0
    ylo, yhi = ax.ymin, ax.ymax
    if ylo is None or yhi is None:
        ally = [v[np.isfinite(v)] for v in ys if len(v)]
        ylo = float(min(v.min() for v in ally)) if ally else 0.0
        yhi = float(max(v.max() for v in ally)) if ally else 1.0
    if ax.image is not None and ax.image.scroll:
        return '<p class="note">A scrolling history: not drawn in the report.</p>'
    if xhi == xlo:
        xhi = xlo + 1.0
    if yhi == ylo:
        yhi = ylo + 1.0
    px = lambda v: LEFT + (np.log10(np.maximum(v, 1e-300)) - np.log10(xlo)) / (np.log10(xhi) - np.log10(xlo)) * (W - LEFT - RIGHT) \
        if ax.xlog else LEFT + (np.asarray(v) - xlo) / (xhi - xlo) * (W - LEFT - RIGHT)
    py = lambda v: TOP + (yhi - np.asarray(v)) / (yhi - ylo) * (H - TOP - BOTTOM)
    out = [f'<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" font-size="11" font-family="system-ui,sans-serif">'
           f'<clipPath id="c"><rect x="{LEFT}" y="{TOP}" width="{W - LEFT - RIGHT}" height="{H - TOP - BOTTOM}"/></clipPath>',
           f'<rect x="{LEFT}" y="{TOP}" width="{W - LEFT - RIGHT}" height="{H - TOP - BOTTOM}" fill="#fff" stroke="#999"/>']
    if ax.image is not None:
        data = np.asarray(ax.image.data)
        rgb = colormap.lut(ax.image.cmap)[data]
        uri = base64.b64encode(png(rgb)).decode()
        out.append(f'<image x="{LEFT}" y="{TOP}" width="{W - LEFT - RIGHT}" height="{H - TOP - BOTTOM}" preserveAspectRatio="none" '
                   f'href="data:image/png;base64,{uri}"/>')
    for t in nice_ticks(ylo, yhi, 5):
        y = float(py(t))
        out.append(f'<line x1="{LEFT}" x2="{W - RIGHT}" y1="{y:.1f}" y2="{y:.1f}" stroke="#ddd"/>'
                   f'<text x="{LEFT - 5}" y="{y + 4:.1f}" text-anchor="end">{esc(label(t, ax.yfmt, yhi - ylo))}</text>')
    xticks = nice_ticks(xlo, xhi, 6) if not ax.xlog else [float(10 ** k) for k in range(int(np.ceil(np.log10(xlo))), int(np.floor(np.log10(xhi))) + 1)]
    for t in xticks:
        x = float(px(t))
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{TOP}" y2="{H - BOTTOM}" stroke="#ddd"/>'
                   f'<text x="{x:.1f}" y="{H - BOTTOM + 14}" text-anchor="middle">{esc(label(t, ax.xfmt, xhi - xlo))}</text>')
    out.append('<g clip-path="url(#c)">')
    for b in ax.bands:
        x0, x1 = float(px(b.lo)), float(px(b.hi))
        y0 = TOP if b.yhi is None else float(py(b.yhi))
        y1 = H - BOTTOM if b.ylo is None else float(py(b.ylo))
        out.append(f'<rect x="{min(x0, x1):.1f}" y="{min(y0, y1):.1f}" width="{abs(x1 - x0):.1f}" height="{abs(y1 - y0):.1f}" '
                   f'fill="{darken(b.color)}" fill-opacity="{b.alpha}"/>')
    for t, x, y in zip(ax.traces, xs, ys, strict=True):
        if len(y) == 0:
            continue
        step = max(1, len(y) // settings.report.MAX_POINTS)
        x, y = x[::step], y[::step]
        ok = np.isfinite(x) & np.isfinite(y)
        if not ok.any():
            continue
        pts = " ".join(f"{a:.1f},{b:.1f}" for a, b in zip(px(x[ok]), py(y[ok]), strict=True))
        color = darken(t.color)
        if t.kind == "scatter":
            out.extend(f'<circle cx="{a:.1f}" cy="{b:.1f}" r="1.6" fill="{color}" fill-opacity="{t.alpha}"/>'
                       for a, b in zip(px(x[ok]), py(y[ok]), strict=True))
        else:
            out.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="{max(t.width * 0.7, 0.8):.1f}" '
                       f'stroke-opacity="{t.alpha}" stroke-linejoin="round"/>')
    for m in ax.markers:
        color = darken(m.color)
        if m.kind == "hline":
            y = float(py(m.y))
            out.append(f'<line x1="{LEFT}" x2="{W - RIGHT}" y1="{y:.1f}" y2="{y:.1f}" stroke="{color}" stroke-dasharray="5 3"/>'
                       f'<text x="{W - RIGHT - 3}" y="{y - 3:.1f}" text-anchor="end" fill="{color}">{esc(m.label)}</text>')
        elif m.kind == "vline":
            x = float(px(m.x))
            out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{TOP}" y2="{H - BOTTOM}" stroke="{color}" stroke-dasharray="5 3"/>'
                       f'<text x="{x + 3:.1f}" y="{TOP + 11}" fill="{color}">{esc(m.label)}</text>')
        else:
            x, y = float(px(m.x)), float(py(m.y))
            out.append(f'<path d="M{x:.1f},{y - 2:.1f} l-5,-9 h10 z" fill="{color}"/>'
                       f'<text x="{x:.1f}" y="{y - 14:.1f}" text-anchor="middle" fill="{color}">{esc(m.label)}</text>')
    out.append("</g>")
    out.append(f'<text x="{(LEFT + W - RIGHT) / 2:.0f}" y="{H - 6}" text-anchor="middle" fill="#555">{esc(ax.xlabel)}</text>')
    if ax.ylabel:
        out.append(f'<text transform="translate(12 {(TOP + H - BOTTOM) / 2:.0f}) rotate(-90)" text-anchor="middle" fill="#555">{esc(ax.ylabel)}</text>')
    if ax.offscale:
        out.append(f'<text x="{LEFT + 6}" y="{TOP + 14}" fill="#b00020">the trace is {esc(ax.offscale)} the scale</text>')
    out.append("</svg>")
    return "".join(out)

def table_html(rows: list[list], head: list | None = None, cls: str = "") -> str:
    out = [f'<table class="{cls}">']
    if head:
        out.append("<tr>" + "".join(f"<th>{esc(h)}</th>" for h in head) + "</tr>")
    for r in rows:
        out.append("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>")
    return "".join(out) + "</table>"

def verdict_html(text: str) -> str:
    cls = "fail" if "FAIL" in text else "pass" if "PASS" in text else ""
    return f'<span class="{cls}">{esc(text)}</span>' if cls else esc(text)

def plot_section(pid: str, name: str, frame: Frame, limit_log=None) -> str:
    """One plot: its title, drawings, readout, table and the log of its limit verdicts"""
    out = [f'<div class="plot"><h2>{esc(pid)} · {esc(frame.title or name)}</h2>']
    out += [axis_svg(ax) for ax in frame.axes]
    if frame.readout:
        out.append(table_html([[k, v] for k, v in frame.readout], cls="read"))
    if frame.table is not None and frame.table.rows:
        t = frame.table
        rows = [[r.id, *r.cells] if len(r.cells) < len(t.columns) else list(r.cells) for r in t.rows]
        out.append("<table><tr>" + "".join(f"<th>{esc(c)}</th>" for c in t.columns) + "</tr>"
                   + "".join("<tr>" + "".join(f"<td>{verdict_html(c)}</td>" for c in r) + "</tr>" for r in rows) + "</table>")
    if limit_log:
        rows = [[datetime.fromtimestamp(t, timezone.utc).strftime("%H:%M:%S.%f")[:-3], mid, v, f"{m:.2f} dB", fmt_hz(f)]
                for t, mid, v, m, f in limit_log]
        out.append("<p>Limit verdicts (every change)</p>" + table_html(rows, ["UTC", "Marker", "Verdict", "Margin", "At"]))
    return "".join(out) + "</div>"

def report_html(title: str, facts: list[tuple[str, str]], sections: list[str], when: datetime | None = None) -> str:
    """The page: a title, the instrument's facts, and each plot's section (`plot_section`)"""
    when = when or datetime.now(timezone.utc)
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)}</title><style>{STYLE}</style></head><body>'
            f'<h1>{esc(title)}</h1><div class="meta">{esc(when.strftime("%Y-%m-%d %H:%M:%S UTC"))}</div>'
            + table_html([[k, v] for k, v in facts], cls="read") + "".join(sections) + "</body></html>")
