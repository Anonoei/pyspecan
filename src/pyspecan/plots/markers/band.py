"""Measurements over a frequency span: channel power, adjacent channel power, occupied bandwidth"""

import numpy as np

from ...measure import channel, units
from ...measure.units import DENSITY_UNIT, POWER_UNIT
from ..frame import BLUE, GREEN, YELLOW, Band, Marker
from ..parse import fmt_hz, freq_list_text, freq_text, hz, hz_list
from ..settings import Setting
from .core import SETTING_BW, SETTING_FREQ, MarkerKind, Result, marker_kind

# channel presets: (occupied bandwidth, channel spacing) in Hz, what a standard's channel is measured over. A bandwidth
# or offsets given by hand win over them
PRESETS = {
    "LTE 1.4 MHz": (1.08e6, 1.4e6), "LTE 3 MHz": (2.7e6, 3e6), "LTE 5 MHz": (4.5e6, 5e6), "LTE 10 MHz": (9e6, 10e6),
    "LTE 15 MHz": (13.5e6, 15e6), "LTE 20 MHz": (18e6, 20e6), "Wi-Fi 20 MHz": (16.6e6, 20e6), "FM broadcast": (180e3, 200e3),
}
SETTING_PRESET = Setting("preset", "Preset", "select", default="", options=("", *PRESETS),
                         help="a standard's channel: sets the bandwidth and, for ACPR, the adjacent channel offset (what is typed wins)")

class _Band(MarkerKind):
    """Measurements over a frequency span"""
    def span(self, ctx, p, key="bw") -> float:
        if p[key] == "" and p.get("preset"):
            return PRESETS[p["preset"]][0]
        return hz(p[key], ctx.fs / 10)

    @staticmethod
    def spacing(p) -> float | None:
        return PRESETS[p["preset"]][1] if p.get("preset") else None

@marker_kind("channel")
class ChannelPower(_Band):
    """Power and mean density in a channel"""
    COLOR = GREEN
    PARAMS = (SETTING_FREQ, SETTING_BW, SETTING_PRESET)

    def evaluate(self, ctx, mid, p):
        c, bw = hz(p["freq"], ctx.cf), self.span(ctx, p)
        if ctx.outside(c - bw/2, c + bw/2):
            return Result([[f"{fmt_hz(c)} / {fmt_hz(bw)}", "outside span"]])
        power = channel.band_power(ctx.density(), ctx.freqs, c - bw/2, c + bw/2)
        u = ctx.unit
        return Result([
            [f"{fmt_hz(c)} / {fmt_hz(bw)}", f"{units.lin_to_db(power):.2f} {POWER_UNIT[u]}"],
            ["", f"{units.lin_to_db(power / bw):.2f} {DENSITY_UNIT[u]}"],
        ], [Marker(c, 0, mid, self.COLOR, kind="vline")], [Band(c - bw/2, c + bw/2, self.COLOR, label=mid, owner=mid, edit=("freq", "bw"))],
            values=[("power", float(units.lin_to_db(power)), POWER_UNIT[u])])

@marker_kind("acpr")
class ACPR(_Band):
    """Each adjacent channel against the main channel, in dBc"""
    COLOR = GREEN
    PARAMS = (
        SETTING_FREQ, SETTING_BW,
        Setting("adj_bw", "Adjacent BW", "text", default="", coerce=freq_text, hint="= bandwidth"),
        Setting("offsets", "Offsets", "text", default="", coerce=freq_list_text, hint="= bandwidth", help="adjacent channel center offsets, like '1M, 2M'"),
        SETTING_PRESET,
    )

    def evaluate(self, ctx, mid, p):
        c, bw = hz(p["freq"], ctx.cf), self.span(ctx, p)
        adj = hz(p["adj_bw"], bw)
        if ctx.outside(c - bw/2, c + bw/2):
            return Result([[f"{fmt_hz(c)} / {fmt_hz(bw)}", "outside span"]])
        offsets = [abs(o) for o in hz_list(p["offsets"])] or [self.spacing(p) or bw]
        main, lower, upper = channel.acpr(ctx.density(), ctx.freqs, c, bw, offsets, adj)
        lo, hi = ctx.edges
        bands = [Band(c - bw/2, c + bw/2, self.COLOR, label=mid, owner=mid, edit=("freq", "bw"))]
        rows = [[f"{fmt_hz(c)} / {fmt_hz(bw)}", f"{units.lin_to_db(main):.2f} {POWER_UNIT[ctx.unit]}"]]
        values = [("power", float(units.lin_to_db(main)), POWER_UNIT[ctx.unit])]
        for o, l, u in zip(offsets, lower, upper, strict=True):
            for sign, dbc in ((-1, l), (1, u)):
                centre = c + sign * o
                inside = centre - adj/2 >= lo and centre + adj/2 <= hi # a channel cut by the span would read low
                label = ("-" if sign < 0 else "+") + fmt_hz(o)
                rows.append([label, f"{dbc:.2f} dBc" if inside else "outside span"])
                if inside:
                    values.append((label, float(dbc), "dBc"))
                if lo <= centre <= hi:
                    bands.append(Band(centre - adj/2, centre + adj/2, BLUE, label=label))
        return Result(rows, [Marker(c, 0, mid, self.COLOR, kind="vline")], bands, values=values)

@marker_kind("obw")
class OBW(_Band):
    """Occupied bandwidth (the span holding pct % of the power) and the -x dB bandwidth"""
    COLOR = GREEN
    PARAMS = (
        SETTING_FREQ,
        Setting("span", "Span", "text", default="", coerce=freq_text, hint="whole band", help="range searched around the frequency"),
        Setting("pct", "Power %", "number", default=99.0, min=1, max=99.99, step=1),
        Setting("xdb", "x dB", "number", default=26.0, min=0.1, step=1),
    )

    def evaluate(self, ctx, mid, p):
        lo, hi = ctx.edges
        c = hz(p["freq"], ctx.cf)
        bands = []
        if p["span"] and ctx.outside(c - hz(p["span"], 0) / 2, c + hz(p["span"], 0) / 2):
            return Result([["span", "outside span"]])
        if p["span"]:
            half = hz(p["span"], 0) / 2
            bands.append(Band(c - half, c + half, YELLOW, alpha=0.04, owner=mid, edit=("freq", "span"))) # what the drag edits
            lo, hi = max(lo, c - half), min(hi, c + half)
        dens, freqs = ctx.density(), ctx.freqs
        f_lo, f_hi, total = channel.obw(dens, freqs, lo, hi, p["pct"])
        bands.append(Band(f_lo, f_hi, self.COLOR, label=mid))
        marks = [Marker(f_lo, kind="vline", color=self.COLOR), Marker(f_hi, kind="vline", color=self.COLOR)]
        rows = [[f"{p['pct']:g}%", fmt_hz(f_hi - f_lo)]]
        values = [("obw", float(f_hi - f_lo), "Hz")]
        sel = np.flatnonzero((freqs >= lo) & (freqs <= hi))
        if len(sel) and total > 0:
            centroid = float(np.sum(freqs[sel] * dens[sel]) / np.sum(dens[sel]))
            peak = sel[int(np.argmax(ctx.trace[sel]))]
            x_lo, x_hi = channel.xdb_bw(ctx.trace, freqs, int(peak), p["xdb"])
            bands.append(Band(x_lo, x_hi, YELLOW, alpha=0.08))
            rows += [["centroid", f"{fmt_hz(centroid - c)} from center"], [f"-{p['xdb']:g} dB", fmt_hz(x_hi - x_lo)]]
        rows.append(["total", f"{units.lin_to_db(total):.2f} {POWER_UNIT[ctx.unit]}"])
        return Result(rows, marks, bands, values=values)

