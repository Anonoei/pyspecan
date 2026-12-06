"""Markers on a point of the trace: a level at a frequency, the peak and its neighbours, a difference"""

import numpy as np

from ...measure import peaks
from ..frame import BLUE, GREEN, Marker
from ..parse import fmt_hz, freq_text, hz, optional_float
from ..settings import Setting
from .core import MARKER_TO, SETTING_FREQ, SETTING_NOISE, MarkerKind, Result, marker_kind


@marker_kind("point")
class Point(MarkerKind):
    """A fixed frequency"""
    ACTIONS = MARKER_TO
    PARAMS = (SETTING_FREQ, SETTING_NOISE)

    def evaluate(self, ctx, mid, p):
        want = hz(p["freq"], ctx.cf)
        if ctx.outside(want, want):
            return Result([[fmt_hz(want), "outside span"]])
        f, lvl = ctx.at(want)
        return Result([[fmt_hz(f), ctx.level_text(lvl, p["noise"])]], [Marker(f, lvl, mid, self.COLOR, owner=mid, edit="freq")], at=(f, lvl),
                      values=[ctx.level_value(lvl, p["noise"])])

@marker_kind("counter")
class Counter(MarkerKind):
    """A frequency counter: the strongest peak (in `span` around `freq`, whole span when blank) with its frequency to a
    fraction of a bin (the parabola through the peak and its neighbours), shown to 0.1 Hz. The resolution is how well the
    peak is placed, not how well the radio's clock is known: the reading is as accurate as that is"""
    COLOR = GREEN
    ACTIONS = MARKER_TO
    PARAMS = (
        SETTING_FREQ.with_(hint="whole span", help="center of the range searched"),
        Setting("span", "Span", "text", default="", coerce=freq_text, hint="whole span", help="width of the range searched"),
    )

    def evaluate(self, ctx, mid, p):
        lo, hi = ctx.edges
        if p["freq"] or p["span"]:
            c, half = hz(p["freq"], ctx.cf), hz(p["span"], hi - lo) / 2
            lo, hi = max(lo, c - half), min(hi, c + half)
        sel = np.flatnonzero((ctx.freqs >= lo) & (ctx.freqs <= hi))
        if not len(sel):
            return Result([["-", "outside span"]])
        i = int(sel[np.argmax(ctx.trace[sel])])
        frac, lvl = peaks.interp(ctx.trace, i)
        f = float(ctx.freqs[0] + frac * ctx.df)
        return Result([[f"{f:,.1f} Hz", ctx.level_text(lvl, False)]], [Marker(f, lvl, mid, self.COLOR)], at=(f, lvl),
                      values=[("freq", f, "Hz"), ctx.level_value(lvl)])

@marker_kind("peak")
class Peak(MarkerKind):
    """Lands on the highest peak and stays at that frequency. next / prev step down / up the peaks by level, left /
    right to the nearest peak below / above in frequency (an analyzer's Next Peak keys); dragging it moves it too.
    `track` follows the peak every frame instead, `rank` picks which (1 the highest)"""
    COLOR = GREEN
    ACTIONS = ("prev", "next", "left", "right", *MARKER_TO)
    PARAMS = (
        SETTING_FREQ.with_(hint="highest peak", help="where it sits, set by the peak search (or by hand, like 1.2M)"),
        Setting("track", "Track", "check", default=False, help="follow the peak every frame instead of staying put"),
        Setting("rank", "Peak #", "int", default=1, min=1, max=64, advanced=True,
                help="which peak by level it lands on (or tracks): 1 the highest"),
        Setting("threshold", "Threshold", "text", default="", coerce=optional_float, hint="off", help="minimum peak level"),
        Setting("excursion", "Excursion (dB)", "number", default=6.0, min=0, step=1, help="how far a peak must rise above its surroundings"),
        SETTING_NOISE,
    )

    @staticmethod
    def _peaks(ctx, p) -> list[tuple[float, float]]:
        """(freq, level) of every peak over the threshold, highest first"""
        thr = float(p["threshold"]) if p["threshold"] else None
        out = []
        for i in peaks.find_peaks(ctx.trace, ctx.n, thr, p["excursion"]):
            pos, lvl = peaks.interp(ctx.trace, int(i))
            out.append((float(ctx.freqs[0] + pos * ctx.df), float(lvl)))
        return out

    def evaluate(self, ctx, mid, p):
        thr = float(p["threshold"]) if p["threshold"] else None
        line = [] if thr is None else [Marker(0.0, thr, f"{mid} thr", self.COLOR, kind="hline", owner=mid, edit="threshold")]
        if p["track"] or not p["freq"]:
            found = self._peaks(ctx, p)
            if len(found) < p["rank"]:
                return Result([["-", "no peak"]], line)
            f, lvl = found[p["rank"] - 1]
            if not p["track"]:
                p["freq"] = f"{f:.1f}" # found once: it stays here
        else:
            f = hz(p["freq"], ctx.cf)
            if ctx.outside(f, f):
                return Result([[fmt_hz(f), "outside span"]], line)
            lvl = float(np.interp(f, ctx.freqs, ctx.trace)) # at its frequency, whatever the trace does around it
        mark = Marker(f, lvl, mid, self.COLOR, owner=mid, edit="" if p["track"] else "freq")
        return Result([[fmt_hz(f), ctx.level_text(lvl, p["noise"])]], [mark, *line], at=(f, lvl),
                      values=[ctx.level_value(lvl, p["noise"]), ("freq", f, "Hz")])

    def act(self, ctx, mid, p, action):
        found = self._peaks(ctx, p)
        if not found:
            raise ValueError(f"{mid}: no peaks")
        f = hz(p["freq"], ctx.cf) if p["freq"] else found[0][0]
        here = float(np.interp(f, ctx.freqs, ctx.trace))
        on = [k for k, (pf, _) in enumerate(found) if abs(pf - f) <= 2 * ctx.df] # the peak it sits on
        if action in ("next", "prev"):
            if on:
                k = on[0] + (1 if action == "next" else -1)
                pick = found[k] if 0 <= k < len(found) else None
            elif action == "next": # off a peak: the highest one below where it is
                pick = next((q for q in found if q[1] < here), None)
            else:
                pick = next((q for q in reversed(found) if q[1] > here), None)
        else:
            side = [q for q in found if (q[0] < f - ctx.df / 2 if action == "left" else q[0] > f + ctx.df / 2)]
            pick = min(side, key=lambda q: abs(q[0] - f)) if side else None
        if pick is None:
            raise ValueError(f"{mid}: no peak {'lower' if action == 'next' else 'higher' if action == 'prev' else 'to the ' + action}")
        p["freq"], p["track"] = f"{pick[0]:.1f}", False

@marker_kind("delta")
class Delta(MarkerKind):
    """A fixed frequency measured against another marker"""
    COLOR = BLUE
    PARAMS = (SETTING_FREQ, Setting("ref", "Reference", "text", default="M1", help="the marker to measure against, like M1"))

    def evaluate(self, ctx, mid, p):
        want = hz(p["freq"], ctx.cf)
        if ctx.outside(want, want):
            return Result([[fmt_hz(want), "outside span"]])
        f, lvl = ctx.at(want)
        mark = [Marker(f, lvl, mid, self.COLOR, owner=mid, edit="freq")]
        ref = ctx.found.get(str(p["ref"]).strip().upper())
        if ref is None:
            return Result([[fmt_hz(f), f"no marker {p['ref']}"]], mark, at=(f, lvl))
        return Result([[fmt_hz(f - ref[0]), f"{lvl - ref[1]:+.2f} dB"]], mark, at=(f, lvl), values=[("delta", lvl - ref[1], "dB")])
