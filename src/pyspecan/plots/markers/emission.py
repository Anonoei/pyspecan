"""Emission measurements against a carrier: the spectrum emission mask and the spurious emissions"""

import numpy as np

from ...measure import peaks
from ...measure.peaks import floor_of
from ..frame import RED, Band, Marker, Trace
from ..parse import fmt_hz, hz, mask_segments, mask_text
from ..settings import Setting
from .core import SETTING_BW, SETTING_FREQ, MarkerKind, Result, marker_kind

SETTING_REF = Setting("ref", "Levels", "select", default="dBc", options=("dBc", "abs"),
                      help="dBc: relative to the carrier's peak level; abs: in the plot's unit")

def _carrier(ctx, p) -> tuple[float, float, float] | None:
    """(center, bandwidth, the peak level in the channel), None when the channel is off the plot"""
    c = hz(p["freq"], ctx.cf)
    bw = hz(p["bw"], ctx.fs / 10)
    if ctx.outside(c - bw / 2, c + bw / 2):
        return None
    sel = (ctx.freqs >= c - bw / 2) & (ctx.freqs <= c + bw / 2)
    if not sel.any():
        return None
    return c, bw, float(ctx.trace[sel].max())

@marker_kind("sem")
class EmissionMask(MarkerKind):
    """Spectrum emission mask: a stepped limit around a carrier, given as offsets from the channel's edge, the same on both
    sides. Each segment's margin is its limit less the strongest level in it; the least of them decides pass or fail"""
    COLOR = RED
    PARAMS = (
        SETTING_FREQ, SETTING_BW,
        Setting("mask", "Mask", "text", default="0:1M:-30, 1M:5M:-45", coerce=mask_text, hint="start:stop:level",
                help="segments of offset from the channel edge and their limit, like '0:1M:-30, 1M:5M:-45'"),
        SETTING_REF,
    )

    def evaluate(self, ctx, mid, p):
        car = _carrier(ctx, p)
        if car is None:
            return Result([["-", "carrier outside span"]])
        c, bw, peak = car
        segs = mask_segments(p["mask"])
        if not segs:
            return Result([["-", "no mask"]])
        base = peak if p["ref"] == "dBc" else 0.0
        rows, traces, bands, worst = [], [], [], None
        lo, hi = ctx.edges
        for k, (a, b, level) in enumerate(segs):
            limit = base + level
            for sign, tag in ((-1, "-"), (1, "+")):
                f1, f2 = sorted((c + sign * (bw / 2 + a), c + sign * (bw / 2 + b)))
                traces.append(Trace(np.array([limit, limit]), np.array([f1, f2]), color=self.COLOR, name=f"{mid} mask{k}{tag}"))
                sel = (ctx.freqs >= max(f1, lo)) & (ctx.freqs <= min(f2, hi))
                if not sel.any():
                    rows.append([f"{tag}{fmt_hz(a)}-{fmt_hz(b)}", "outside span"])
                    continue
                tr, fr = ctx.trace[sel], ctx.freqs[sel]
                i = int(np.argmax(tr))
                margin = float(limit - tr[i])
                rows.append([f"{tag}{fmt_hz(a)}-{fmt_hz(b)}", f"{margin:+.2f} dB at {fmt_hz(float(fr[i]))}"])
                if worst is None or margin < worst[0]:
                    worst = (margin, float(fr[i]), float(tr[i]))
                if margin < 0:
                    bands.append(Band(max(f1, lo), min(f2, hi), self.COLOR, 0.18))
        if worst is None:
            return Result([["-", "mask outside span"]])
        ok = worst[0] >= 0
        head = [f"{fmt_hz(c)} / {fmt_hz(bw)}", f"{'PASS' if ok else 'FAIL'}, {worst[0]:.2f} dB margin" if ok else f"FAIL by {-worst[0]:.2f} dB"]
        return Result([head, *rows], [Marker(c, 0, mid, self.COLOR, kind="vline"), Marker(worst[1], worst[2], "worst", self.COLOR)], bands,
                      values=[("margin", worst[0], "dB"), ("carrier", peak, ctx.unit)], traces=traces,
                      verdict=("PASS" if ok else "FAIL", worst[0], worst[1]))

@marker_kind("spurs")
class Spurious(MarkerKind):
    """Spurious emissions: the strongest peaks outside the carrier's channel, each against a limit (dBc below the
    carrier's peak, or an absolute level in the plot's unit); the table says which are over it"""
    COLOR = RED
    PARAMS = (
        SETTING_FREQ, SETTING_BW,
        Setting("limit", "Limit", "number", default=-50.0, step=1, help="the level spurs must stay under (dBc, or the plot's unit with abs levels)"),
        SETTING_REF,
        Setting("count", "Spurs", "int", default=6, min=1, max=50, help="how many are listed"),
        Setting("excursion", "Excursion (dB)", "number", default=6.0, min=0, step=1, help="how far a peak must rise above its surroundings"),
        Setting("above_floor", "Above floor (dB)", "number", default=15.0, min=0, step=1,
                help="how far above the median level of the trace a peak must be to count (the noise has peaks too)"),
    )

    def evaluate(self, ctx, mid, p):
        car = _carrier(ctx, p)
        if car is None:
            return Result([["-", "carrier outside span"]])
        c, bw, peak = car
        floor = floor_of(ctx.trace) + p["above_floor"]
        limit = (peak + p["limit"]) if p["ref"] == "dBc" else p["limit"]
        rows, marks, worst = [], [], None
        listed = 0
        for i in peaks.find_peaks(ctx.trace, max(p["count"] * 4, 20), floor, p["excursion"]):
            pos, lvl = peaks.interp(ctx.trace, int(i))
            f = ctx.freq_of(pos)
            if abs(f - c) <= bw / 2:
                continue # the carrier is not a spur
            listed += 1
            margin = float(limit - lvl)
            rows.append([f"S{listed} {fmt_hz(f)}", f"{lvl:.2f} {ctx.unit}, {margin:+.2f} dB" + ("" if margin >= 0 else " OVER")])
            marks.append(Marker(f, lvl, f"{mid}.{listed}", self.COLOR if margin < 0 else "#8bd17c"))
            if worst is None or margin < worst[0]:
                worst = (margin, f)
            if listed >= p["count"]:
                break
        bands = [Band(c - bw / 2, c + bw / 2, "#8bd17c", 0.08)]
        if worst is None:
            return Result([[f"{fmt_hz(c)} / {fmt_hz(bw)}", "no spurs"]], [], bands)
        ok = worst[0] >= 0
        head = [f"{fmt_hz(c)} / {fmt_hz(bw)}", f"limit {limit:.2f} {ctx.unit}: " + ("PASS" if ok else "FAIL")]
        return Result([head, *rows], marks, bands, values=[("margin", worst[0], "dB"), ("spurs", float(listed), "")],
                      traces=[Trace(np.array([limit, limit]), np.array(ctx.edges), color=self.COLOR, name=f"{mid} limit", width=1.0)],
                      verdict=("PASS" if ok else "FAIL", worst[0], worst[1]))
