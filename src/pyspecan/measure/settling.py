"""Settling time: how long a frequency (or phase) takes to get within a tolerance of its final value after a step, a
synthesizer's hop or a transmitter's turn on. The number a real-time analyzer's settling time measurement gives"""
from dataclasses import dataclass

import numpy as np

HEAD = TAIL = 0.1 # the share of the record the first and the final value are read over


@dataclass
class Settling:
    initial: float              # the value before the step
    final: float                # the value it settles to
    start: int                  # the sample the step leaves the initial value at
    settled: int | None         # the sample from which it stays within the tolerance, None if it did not
    peak: float                 # the furthest it goes from the final value after the step
    fs: float

    @property
    def time(self) -> float | None:
        """Seconds from the step to the settling, None when it did not settle"""
        return None if self.settled is None else (self.settled - self.start) / self.fs

    @property
    def overshoot(self) -> float:
        """How far the peak goes past the final value, in the direction of the step, 0 for none"""
        return max(0.0, self.peak)


def frequency(f: np.ndarray, fs: float, tol: float, final: float | None = None) -> Settling | None:
    """The settling of `f` (a frequency at each sample, any unit) to within +/- `tol` of its final value (the mean of the
    last tenth of the record, or `final`) after the step away from its initial value (the mean of the first tenth). None
    when it never leaves the initial value by more than `tol` (no step to time, or one smaller than the tolerance)"""
    f = np.asarray(f, dtype=np.float64)
    if tol <= 0:
        raise ValueError("the tolerance is over 0")
    n = len(f)
    if n < 10:
        return None
    k = max(1, int(n * HEAD))
    initial = float(np.mean(f[:k]))
    end = float(np.mean(f[-k:])) if final is None else float(final)
    away = np.flatnonzero(np.abs(f - initial) > tol)
    if not len(away):
        return None
    start = int(away[0])
    bad = np.flatnonzero(np.abs(f[start:] - end) > tol)
    settled = start if not len(bad) else (None if start + int(bad[-1]) >= n - 1 else start + int(bad[-1]) + 1)
    direction = 1.0 if end >= initial else -1.0
    peak = float(np.max(direction * (f[start:] - end))) if n > start else 0.0
    return Settling(initial, end, start, settled, peak, fs)

def phase(samples: np.ndarray, fs: float, tol_deg: float, start: int | None = None) -> tuple[float | None, float] | None:
    """The settling of a signal's phase: the phase (unwrapped, in degrees) leaves a line through its last tenth, its final
    frequency, and stays within +/- `tol_deg` of it from some sample on. Returns (seconds from `start` (the sample the
    step begins, the first by default) to that sample, None when it did not settle; the largest error after it, degrees),
    None for a record too short"""
    x = np.asarray(samples)
    n = len(x)
    if n < 10:
        return None
    if tol_deg <= 0:
        raise ValueError("the tolerance is over 0")
    ph = np.degrees(np.unwrap(np.angle(x)))
    k = max(1, int(n * TAIL))
    tail = np.arange(n - k, n)
    slope, offset = np.polyfit(tail, ph[tail], 1) if k > 1 else (0.0, float(ph[-1]))
    err = ph - (slope * np.arange(n) + offset)
    s0 = 0 if start is None else int(start)
    bad = np.flatnonzero(np.abs(err[s0:]) > tol_deg)
    worst = float(np.max(np.abs(err[s0:]))) if n > s0 else 0.0
    if not len(bad):
        return 0.0, worst
    last = s0 + int(bad[-1])
    return (None if last >= n - 1 else (last + 1 - s0) / fs), worst
