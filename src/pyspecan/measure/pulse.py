"""Pulse measurements on an envelope: levels, edges, width, period and droop (after IEEE 181)"""
from dataclasses import dataclass

import numpy as np

from . import trigger


@dataclass
class Pulse:
    """One complete pulse; times in seconds from the start of the record, levels linear (same unit as the envelope)"""
    start: float        # the rising edge at 50% of the amplitude
    width: float        # 50% to 50%
    rise: float         # 10% to 90% of the amplitude
    fall: float         # 90% to 10%
    period: float | None # to the next pulse's start, None for the last
    top: float          # the pulse's own top level (median of its middle half)
    peak: float
    droop: float        # how far the top sags from the start of the pulse to its end, as a fraction of the amplitude
    overshoot: float    # peak above the top, as a fraction of the amplitude

    @property
    def duty(self) -> float | None:
        return None if self.period is None or self.period <= 0 else self.width / self.period

def levels(env: np.ndarray) -> tuple[float, float]:
    """(base, top): the most common level in the lower and in the upper half of the envelope's range (a histogram's
    two modes), which is how a pulse's off and on states are told from its edges and ringing"""
    env = np.asarray(env, dtype=np.float64)
    lo, hi = float(env.min()), float(env.max())
    if hi <= lo:
        return lo, hi
    hist, edges = np.histogram(env, bins=100, range=(lo, hi))
    mid = 50
    b = int(np.argmax(hist[:mid]))
    t = int(np.argmax(hist[mid:])) + mid
    c = (edges[:-1] + edges[1:]) / 2
    return float(c[b]), float(c[t])

def measure(env: np.ndarray, fs: float, min_amplitude: float = 0.2) -> tuple[list[Pulse], float, float]:
    """(pulses, base, top) of the amplitude envelope `env` (linear, one value per sample at `fs`)

    Only pulses with both edges in the record count. With a top less than `min_amplitude` of the base's level above it
    (no pulses, only noise or a steady carrier) there are none.
    """
    env = np.asarray(env, dtype=np.float64)
    if len(env) < 4:
        return [], 0.0, 0.0
    base, top = levels(env)
    amp = top - base
    if amp <= 0 or amp < min_amplitude * max(abs(top), 1e-30):
        return [], base, top
    l10, l50, l90 = base + 0.1 * amp, base + 0.5 * amp, base + 0.9 * amp
    rising = trigger.find(env, l50, "rising")
    falling = trigger.find(env, l50, "falling")
    out: list[Pulse] = []
    for r in rising:
        f = falling[falling > r]
        if not len(f):
            break
        f = float(f[0])
        if out and r < out[-1].start * fs + out[-1].width * fs:
            continue # inside the last pulse (ringing across the middle)
        a, b = int(r), int(f) + 1
        rise = _edge(env, a, l10, l90, "rising", fs)
        fall = _edge(env, b, l10, l90, "falling", fs)
        if rise is None or fall is None:
            continue # an edge cut by the record
        seg = env[int(np.ceil(r)):int(f) + 1]
        n = len(seg)
        mid = seg[n // 4: max(n // 4 + 1, n - n // 4)]
        q = max(1, n // 4)
        out.append(Pulse(start=float(r) / fs, width=(f - float(r)) / fs, rise=rise, fall=fall, period=None,
                         top=float(np.median(mid)), peak=float(seg.max()),
                         droop=float(np.mean(seg[:q]) - np.mean(seg[-q:])) / amp,
                         overshoot=max(0.0, float(seg.max()) - top) / amp))
    for p, q in zip(out, out[1:], strict=False):
        p.period = q.start - p.start
    return out, base, top

def _edge(env: np.ndarray, at: int, l10: float, l90: float, kind: str, fs: float) -> float | None:
    """Seconds between the 10% and 90% crossings of the edge next to sample `at`, None when the record ends first"""
    lo = max(0, at - _reach(env, at, l10, l90, -1))
    hi = min(len(env), at + _reach(env, at, l10, l90, 1) + 1)
    seg = env[lo:hi]
    if kind == "rising":
        t0, t1 = trigger.find(seg, l10, "rising"), trigger.find(seg, l90, "rising")
    else:
        t0, t1 = trigger.find(seg, l90, "falling"), trigger.find(seg, l10, "falling")
    if not len(t0) or not len(t1):
        return None
    # the crossings nearest the 50% point
    mid = at - lo
    a = t0[np.argmin(np.abs(t0 - mid))]
    b = t1[np.argmin(np.abs(t1 - mid))]
    return float(abs(b - a)) / fs

def _reach(env, at, l10, l90, step) -> int:
    """How many samples from `at` the edge extends: until the envelope is clear of the 10 to 90% band on that side"""
    i, n = at, 0
    while 0 <= i < len(env) and l10 <= env[i] <= l90 and n < 10000:
        i += step
        n += 1
    return n + 2
