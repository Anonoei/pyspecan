"""Oscilloscope automatic measurements of one waveform: levels, frequency, period, duty and edge times

The levels are the record's own (maximum, minimum, peak to peak, mean, rms). The timing comes from the crossings of the middle
level between the waveform's low and high (the modes of its histogram, so ringing and noise do not move them): the period is the
mean time between rising crossings, the duty the share of it spent above the middle, the rise and fall the 10 to 90 % times
of the edges (`pulse.measure`) and the overshoot how far the peak goes beyond the high level. A waveform with fewer than two
rising crossings has no period, and the fields that need one are None.
"""
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import pulse, trigger


@dataclass
class Scope:
    maximum: float
    minimum: float
    pp: float
    mean: float
    rms: float
    low: float                  # the waveform's low and high levels (the histogram modes)
    high: float
    period: float | None        # seconds
    frequency: float | None     # Hz
    duty: float | None          # fraction of the period above the middle
    rise: float | None          # seconds, 10 to 90 %
    fall: float | None
    overshoot: float | None     # fraction of the amplitude the peak is beyond the high level

def measure(y: np.ndarray, fs: float) -> Scope:
    """The measurements of the waveform `y` sampled at `fs` Hz"""
    y = np.asarray(y, dtype=np.float64)
    if len(y) < 4:
        raise ValueError("a measurement needs at least four samples")
    mx, mn = float(y.max()), float(y.min())
    low, high = pulse.levels(y)
    amp = high - low
    out: dict[str, Any] = dict(maximum=mx, minimum=mn, pp=mx - mn, mean=float(y.mean()), rms=float(np.sqrt(np.mean(y * y))), low=low, high=high,
               period=None, frequency=None, duty=None, rise=None, fall=None, overshoot=None)
    if amp <= 0:
        return Scope(**out)
    mid = low + amp / 2
    rising, falling = trigger.find(y, mid, "rising"), trigger.find(y, mid, "falling")
    if len(rising) >= 2:
        period = float(np.mean(np.diff(rising))) / fs
        out["period"], out["frequency"] = period, 1.0 / period
        widths = []
        for r in rising[:-1]:
            f = falling[falling > r]
            if len(f):
                widths.append(f[0] - r)
        if widths:
            out["duty"] = float(np.mean(widths)) / fs / period
    # the edge times of the pulses in it, and the peak's overshoot
    shifted = y - mn + 1e-9 * max(amp, 1.0)
    pulses, _, _ = pulse.measure(shifted, fs, min_amplitude=0.05)
    if pulses:
        out["rise"] = float(np.mean([p.rise for p in pulses]))
        out["fall"] = float(np.mean([p.fall for p in pulses]))
    out["overshoot"] = max(0.0, (mx - high) / amp)
    return Scope(**out)
