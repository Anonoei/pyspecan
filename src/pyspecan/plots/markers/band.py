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
    # the occupied tones or resource blocks of the channel (subcarriers or RBs x their spacing), not the nominal width
    "NR 5 MHz": (4.5e6, 5e6), "NR 10 MHz": (9.36e6, 10e6), "NR 20 MHz": (19.08e6, 20e6), "NR 40 MHz": (38.16e6, 40e6),
    "NR 100 MHz": (98.28e6, 100e6), "Wi-Fi 40 MHz": (35.6e6, 40e6), "Wi-Fi 80 MHz": (75.6e6, 80e6), "Wi-Fi 160 MHz": (151.3e6, 160e6),
    "Bluetooth": (1e6, 1e6), "Bluetooth LE": (1e6, 2e6), "ZigBee": (2e6, 5e6), "GSM": (180e3, 200e3),
    "WCDMA": (3.84e6, 5e6),
}
# the standards whose adjacent channel power is read through a root raised cosine filter: (roll-off)
PRESET_RRC = {"WCDMA": 0.22}
SETTING_PRESET = Setting("preset", "Preset", "select", default="", options=("", *PRESETS),
                         help="a standard's channel: sets the bandwidth and, for ACPR, the adjacent channel offset (what is typed wins)")
SETTING_FILTER = Setting("filter", "Filter", "select", default="", options=("", "rect", "rrc"),
                         help="rect: the power in the band; rrc: through a root raised cosine filter of the bandwidth as its rate "
                              "(WCDMA, NR ACLR); blank: the preset's, else rect")
SETTING_ROLLOFF = Setting("rolloff", "Roll-off", "number", default=0.22, min=0.01, max=1.0, step=0.01,
                          help="the root raised cosine filter's roll-off (WCDMA 0.22)")

class _Band(MarkerKind):
    """Measurements over a frequency span"""
    def span(self, ctx, p, key="bw") -> float:
        if p[key] == "" and p.get("preset"):
            return PRESETS[p["preset"]][0]
        return hz(p[key], ctx.fs / 10)

    @staticmethod
    def alpha(p) -> float | None:
        """The roll-off of the root raised cosine filter the channel is measured through, None for the plain band"""
        mode = p.get("filter") or ("rrc" if p.get("preset") in PRESET_RRC else "rect")
        if mode == "rect":
            return None
        return p["rolloff"] if p.get("filter") else PRESET_RRC[p["preset"]]

    @staticmethod
    def spacing(p) -> float | None:
        return PRESETS[p["preset"]][1] if p.get("preset") else None

@marker_kind("channel")
class ChannelPower(_Band):
    """Power and mean density in a channel"""
    COLOR = GREEN
    PARAMS = (SETTING_FREQ, SETTING_BW, SETTING_PRESET, SETTING_FILTER, SETTING_ROLLOFF)

    def evaluate(self, ctx, mid, p):
        c, bw = hz(p["freq"], ctx.cf), self.span(ctx, p)
        if ctx.outside(c - bw/2, c + bw/2):
            return Result([[f"{fmt_hz(c)} / {fmt_hz(bw)}", "outside span"]])
        power = channel.filtered_power(ctx.density(), ctx.freqs, c, bw, self.alpha(p), ctx.widths)
        u = ctx.unit
        return Result([
            [f"{fmt_hz(c)} / {fmt_hz(bw)}", f"{units.lin_to_db(power):.2f} {POWER_UNIT[u]}"],
            ["", f"{units.lin_to_db(power / bw):.2f} {DENSITY_UNIT[u]}"],
        ], [Marker(c, 0, mid, self.COLOR, kind="vline")], [Band(c - bw/2, c + bw/2, self.COLOR, label=mid, owner=mid, edit=("freq", "bw"))],
            values=[("power", float(units.lin_to_db(power)), POWER_UNIT[u])])

@marker_kind("acpr")
class ACPR(_Band):
    """Each adjacent channel against the main channel, in dBc. With `carriers` over 1 the main channel is that many carriers
    side by side (ACLR of a multicarrier signal): the adjacent channels are read against the power of all of them, their
    offsets from the outermost carrier's centre on their side"""
    COLOR = GREEN
    PARAMS = (
        SETTING_FREQ, SETTING_BW,
        Setting("adj_bw", "Adjacent BW", "text", default="", coerce=freq_text, hint="= bandwidth"),
        Setting("offsets", "Offsets", "text", default="", coerce=freq_list_text, hint="= bandwidth", help="adjacent channel center offsets, like '1M, 2M'"),
        Setting("carriers", "Carriers", "int", default=1, min=1, max=64, help="how many carriers side by side make the main channel (centered on the frequency)"),
        Setting("spacing", "Carrier spacing", "text", default="", coerce=freq_text, hint="preset's, else bandwidth",
                help="centre to centre between neighbouring carriers"),
        SETTING_PRESET, SETTING_FILTER, SETTING_ROLLOFF,
    )

    def evaluate(self, ctx, mid, p):
        c, bw = hz(p["freq"], ctx.cf), self.span(ctx, p)
        adj = hz(p["adj_bw"], bw)
        n = int(p["carriers"])
        step = hz(p["spacing"], self.spacing(p) or bw)
        half = (n - 1) * step / 2 + bw / 2 # half of the main channel: every carrier
        if ctx.outside(c - half, c + half):
            return Result([[f"{fmt_hz(c)} / {fmt_hz(2 * half)}", "outside span"]])
        offsets = [abs(o) for o in hz_list(p["offsets"])] or [self.spacing(p) or bw]
        powers, total, lower, upper = channel.aclr(ctx.density(), ctx.freqs, c, bw, n, step, offsets, adj, self.alpha(p), ctx.widths)
        lo, hi = ctx.edges
        centers = channel.carrier_centers(c, n, step)
        pu = POWER_UNIT[ctx.unit]
        bands = [Band(k - bw/2, k + bw/2, self.COLOR, label=mid if i == 0 else "", owner=mid, edit=("freq", "bw") if n == 1 else None)
                 for i, k in enumerate(centers)]
        rows = [[f"{fmt_hz(c)} / {fmt_hz(2 * half)}" if n > 1 else f"{fmt_hz(c)} / {fmt_hz(bw)}", f"{units.lin_to_db(total):.2f} {pu}"]]
        values = [("power", float(units.lin_to_db(total)), pu)]
        if n > 1:
            for i, (k, w) in enumerate(zip(centers, powers, strict=True), 1):
                rows.append([f"carrier {i} {fmt_hz(k)}", f"{units.lin_to_db(w):.2f} {pu}"])
        for o, l, u in zip(offsets, lower, upper, strict=True):
            for sign, dbc in ((-1, l), (1, u)):
                centre = (centers[0] if sign < 0 else centers[-1]) + sign * o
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
        f_lo, f_hi, total = channel.obw(dens, freqs, lo, hi, p["pct"], ctx.widths)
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


@marker_kind("noise")
class NoiseDensity(_Band):
    """The noise density at a frequency: the mean of the power per Hz over a band (default 20 bins, so one random bin does not
    set it), in the plot's density unit (dBm/Hz). With noise correction on the analyzer's own noise is taken out first"""
    COLOR = YELLOW
    PARAMS = (
        SETTING_FREQ,
        Setting("bw", "Bandwidth", "text", default="", coerce=freq_text, hint="20 bins", help="the band averaged over, like 100k"),
    )

    def evaluate(self, ctx, mid, p):
        c = hz(p["freq"], ctx.cf)
        bw = hz(p["bw"], 20 * ctx.df)
        if ctx.outside(c - bw / 2, c + bw / 2):
            return Result([[fmt_hz(c), "outside span"]])
        lo, hi = max(c - bw / 2, ctx.edges[0]), min(c + bw / 2, ctx.edges[1])
        power = channel.band_power(ctx.density(), ctx.freqs, lo, hi, ctx.widths)
        dens = float(units.lin_to_db(power / max(hi - lo, ctx.df)))
        u = DENSITY_UNIT[ctx.unit]
        return Result([[f"{fmt_hz(c)} / {fmt_hz(hi - lo)}", f"{dens:.2f} {u}"]], [Marker(c, 0, mid, self.COLOR, kind="vline")],
                      [Band(lo, hi, self.COLOR, 0.12, label=mid, owner=mid, edit=("freq", "bw"))], values=[("density", dens, u)])
