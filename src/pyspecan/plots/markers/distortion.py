"""Tables and limits: the strongest peaks, harmonics, third order intercept, limit lines"""

import numpy as np

from ...measure import limits, peaks, units
from ...measure.units import POWER_UNIT
from ..frame import BLUE, GREEN, RED, YELLOW, Band, Marker, Trace
from ..parse import fmt_hz, freq_text, hz, limit_points, limit_text, optional_float
from ..settings import Setting
from .core import SETTING_FREQ, MarkerKind, Result, marker_kind


def _power(ctx, lvl: float) -> float:
    """A tone's level in the plot's power unit: a density unit reads a tone low by the RBW"""
    if units.is_density(ctx.unit):
        return lvl + 10 * np.log10(ctx.rbw(ctx.n))
    return lvl

def _strongest(ctx, n: int, excursion: float = 6.0) -> list[tuple[float, float]]:
    """(freq, level) of the n strongest peaks, refined between bins, strongest first"""
    out = []
    for i in peaks.find_peaks(ctx.trace, n, None, excursion):
        pos, lvl = peaks.interp(ctx.trace, int(i))
        out.append((ctx.freq_of(pos), float(lvl)))
    return out

def _level_near(ctx, freq: float, bins: int = 3) -> tuple[float, float]:
    """(freq, level) of the highest point within `bins` of freq (a harmonic or product a little off its ideal place)"""
    i = ctx.index_of(freq)
    lo, hi = max(0, i - bins), min(ctx.n, i + bins + 1)
    k = lo + int(np.argmax(ctx.trace[lo:hi]))
    pos, lvl = peaks.interp(ctx.trace, k)
    return ctx.freq_of(pos), float(lvl)

@marker_kind("peaks")
class PeakTable(MarkerKind):
    """Peak table: the strongest peaks, strongest first"""
    COLOR = GREEN
    PARAMS = (
        Setting("count", "Peaks", "int", default=5, min=1, max=50),
        Setting("threshold", "Threshold", "text", default="", coerce=optional_float, hint="off", help="minimum peak level"),
        Setting("excursion", "Excursion (dB)", "number", default=6.0, min=0, step=1, help="how far a peak must rise above its surroundings"),
    )

    def evaluate(self, ctx, mid, p):
        thr = float(p["threshold"]) if p["threshold"] else None
        found = peaks.find_peaks(ctx.trace, p["count"], thr, p["excursion"])
        if not len(found):
            return Result([["-", "no peaks"]])
        rows, marks, at = [], [], None
        for k, i in enumerate(found, 1):
            pos, lvl = peaks.interp(ctx.trace, int(i))
            f = ctx.freq_of(pos)
            at = at or (f, lvl)
            rows.append([f"P{k} {fmt_hz(f)}", ctx.level_text(lvl)])
            marks.append(Marker(f, lvl, f"{mid}.{k}", self.COLOR))
        assert at is not None # found is not empty
        return Result(rows, marks, at=at, values=[ctx.level_value(at[1]), ("freq", at[0], "Hz")])

@marker_kind("harmonics")
class Harmonics(MarkerKind):
    """Harmonic distortion: the fundamental and its harmonics in dBc, and the total (THD)"""
    COLOR = YELLOW
    PARAMS = (
        Setting("freq", "Fundamental", "text", default="", coerce=freq_text, hint="strongest", help="the fundamental, blank for the strongest peak"),
        Setting("count", "Harmonics", "int", default=5, min=2, max=20, help="up to this harmonic"),
    )

    def evaluate(self, ctx, mid, p):
        if p["freq"]:
            f0, l0 = _level_near(ctx, hz(p["freq"], ctx.cf))
        else:
            top = _strongest(ctx, 1)
            if not top:
                return Result([["-", "no peak"]])
            f0, l0 = top[0]
        if f0 == 0:
            return Result([[fmt_hz(f0), "the fundamental is at 0 Hz: no harmonics"]])
        lo, hi = ctx.edges
        rows = [[f"H1 {fmt_hz(f0)}", ctx.level_text(l0)]]
        marks = [Marker(f0, l0, "H1", self.COLOR, owner=mid)]
        total = 0.0
        for n in range(2, p["count"] + 1):
            want = n * f0
            if not lo <= want <= hi:
                rows.append([f"H{n} {fmt_hz(want)}", "outside span"])
                continue
            f, lvl = _level_near(ctx, want)
            total += 10 ** ((lvl - l0) / 10)
            rows.append([f"H{n} {fmt_hz(f)}", f"{lvl - l0:+.2f} dBc"])
            marks.append(Marker(f, lvl, f"H{n}", self.COLOR))
        values = [ctx.level_value(l0)]
        if total:
            rows.append(["THD", f"{100 * np.sqrt(total):.3g}% ({10 * np.log10(total):.2f} dBc)"])
            values.append(("THD", float(10 * np.log10(total)), "dBc"))
        return Result(rows, marks, at=(f0, l0), values=values)

@marker_kind("toi")
class TOI(MarkerKind):
    """Third order intercept from two tones and their third order products (2f1-f2, 2f2-f1)"""
    COLOR = BLUE
    PARAMS = (
        Setting("f1", "Tone 1", "text", default="", coerce=freq_text, hint="strongest", help="lower tone, blank: the two strongest peaks"),
        Setting("f2", "Tone 2", "text", default="", coerce=freq_text, hint="2nd strongest"),
    )

    def evaluate(self, ctx, mid, p):
        if p["f1"] and p["f2"]:
            tones = [_level_near(ctx, hz(p["f1"], ctx.cf)), _level_near(ctx, hz(p["f2"], ctx.cf))]
        else:
            tones = _strongest(ctx, 2)
            if len(tones) < 2:
                return Result([["-", "needs two tones"]])
        (f1, l1), (f2, l2) = sorted(tones)
        lo, hi = ctx.edges
        u = POWER_UNIT[ctx.unit]
        rows = [[f"{fmt_hz(f1)}, {fmt_hz(f2)}", f"{_power(ctx, l1):.2f}, {_power(ctx, l2):.2f} {u}"]]
        marks = [Marker(f1, l1, "T1", self.COLOR, owner=mid), Marker(f2, l2, "T2", self.COLOR)]
        ips = []
        for name, want, tone in (("IM3 low", 2*f1 - f2, l1), ("IM3 high", 2*f2 - f1, l2)):
            if not lo <= want <= hi:
                rows.append([name, "outside span"])
                continue
            f, lvl = _level_near(ctx, want)
            delta = tone - lvl
            ip = _power(ctx, tone) + delta / 2
            ips.append(ip)
            rows.append([f"{name} {fmt_hz(f)}", f"{-delta:+.2f} dBc, TOI {ip:.2f} {u}"])
            marks.append(Marker(f, lvl, name.replace("IM3 ", "I"), self.COLOR))
        if ips:
            rows.append(["TOI", f"{min(ips):.2f} {u}"])
        return Result(rows, marks, values=[("TOI", float(min(ips)), u)] if ips else [])

@marker_kind("limit")
class Limit(MarkerKind):
    """A limit line, pass / fail: the trace must stay under (upper) or over (lower) the level, over the whole span or
    a part of it. The line can be dragged up and down. With `points` (freq:level pairs, like 1M:-40, 2M:-50) it is a
    line through them instead (the same frequency twice makes a step), tested between its first and last point. The
    margin is the least distance to the line, and the log (`MarkerSet.log`) keeps every change of verdict"""
    COLOR = RED
    ACTIONS = ("from trace",)
    SEGMENTS = 24 # the points of a line made from the trace
    PARAMS = (
        Setting("level", "Level", "number", default=-50.0, step=1, help="the limit, in the plot's unit"),
        Setting("side", "Kind", "select", default="upper", options=("upper", "lower"), help="upper: the trace must stay under it"),
        SETTING_FREQ.with_(hint="whole span", help="center of the part tested, blank for the whole span"),
        Setting("span", "Span", "text", default="", coerce=freq_text, hint="whole span", help="width of the part tested"),
        Setting("points", "Points", "text", default="", coerce=limit_text, hint="flat at Level",
                help="a line through freq:level pairs, like 1M:-40, 2M:-50 (replaces Level)"),
        Setting("preset", "Standard", "select", default="", options=("", *limits.LIMITS),
                help="an EMC standard's limit line (CISPR 32, FCC 15): replaces Level and Points, in the unit it names (dBuV or dBuV/m)"),
        Setting("offset", "Offset", "number", default=0.0, step=1,
                help="dB added to a standard's line, or to a line made from the trace (from trace): a negative number is a margin under "
                     "it (6 dB, say), a positive one over the trace"),
    )

    def act(self, ctx, mid, p, action):
        """from trace: a line of points along the trace (the highest level of each part for an upper limit, the lowest for a lower),
        moved by Offset: the limit to hold the signal as it is now, with a margin"""
        if action != "from trace":
            return super().act(ctx, mid, p, action)
        parts = [part for part in np.array_split(np.arange(ctx.n), self.SEGMENTS) if len(part)]
        pick = np.max if p["side"] == "upper" else np.min
        away = np.ceil if p["side"] == "upper" else np.floor # to the 0.1 dB written, never to the trace's side
        pts = [(float(ctx.freqs[part[0]]), float(ctx.freqs[part[-1]]), float(away((pick(ctx.trace[part]) + float(p.get("offset", 0.0))) * 10) / 10)) for part in parts]
        # a flat piece per part, so the line holds the whole of the part and not only its middle
        text = ", ".join(f"{a:.0f}:{lvl:.1f}, {b:.0f}:{lvl:.1f}" for a, b, lvl in pts)
        p["points"], p["preset"], p["freq"], p["span"] = text, "", "", ""

    def evaluate(self, ctx, mid, p):
        lo, hi = ctx.edges
        bands = []
        if p["freq"] or p["span"]:
            c, half = hz(p["freq"], ctx.cf), hz(p["span"], hi - lo) / 2
            lo, hi = max(lo, c - half), min(hi, c + half)
            bands.append(Band(lo, hi, self.COLOR, 0.06, owner=mid, edit=("freq", "span")))
        pts = limit_points(p.get("points", ""))
        note = ""
        if p.get("preset"):
            pts, unit, det = limits.get(p["preset"], p.get("offset", 0.0))
            if ctx.unit != unit:
                return Result([[p["preset"], f"needs the unit {unit}, this plot is in {ctx.unit}"]])
            note = f"{p['preset']}, {det}"
        sel = (ctx.freqs >= lo) & (ctx.freqs <= hi)
        curve = None # the limit's (freqs, levels) when it is a line of points
        if pts:
            fx, fy = curve = np.array([a for a, _ in pts]), np.array([b for _, b in pts])
            sel &= (ctx.freqs >= fx[0]) & (ctx.freqs <= fx[-1])
            line, traces = [], [Trace(fy, fx, color=self.COLOR, name=f"{mid} limit")]
        else:
            line, traces = [Marker(0.0, p["level"], f"{mid} {p['side']}", self.COLOR, kind="hline", owner=mid, edit="level")], []
        if not sel.any():
            return Result([["-", "outside span"]], line, bands, traces=traces)
        tr, freqs = ctx.trace[sel], ctx.freqs[sel]
        limit = np.interp(freqs, *curve) if curve is not None else p["level"]
        gap = (limit - tr) if p["side"] == "upper" else (tr - limit) # above zero: inside the limit
        k = int(np.argmin(gap))
        margin, f, worst = float(gap[k]), float(freqs[k]), float(tr[k])
        ok = margin >= 0
        if not ok and bands:
            bands[0] = Band(lo, hi, self.COLOR, 0.18, owner=mid, edit=("freq", "span"))
        verdict = f"PASS, {margin:.2f} dB margin" if ok else f"FAIL by {-margin:.2f} dB"
        rows = [[fmt_hz(f), verdict]] + ([["", note]] if note else [])
        return Result(rows, line + [Marker(f, worst, "worst", self.COLOR)], bands,
                      values=[("margin", margin, "dB")], traces=traces, verdict=("PASS" if ok else "FAIL", margin, f))
