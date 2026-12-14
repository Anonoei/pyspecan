"""Loopback measurements: a tone sent from the transmitter to the receiver, what comes back of it

`tone_burst` makes the stimulus (a tone with soft edges), `read_tone` finds it in a capture and gives its complex gain and
the SINAD (the tone's power over everything else in the same stretch: noise, distortion, images, leakage), `compression`
finds the input level a stepped-power sweep's gain falls 1 dB at. What it measures is the path: the transmitter's DAC
and filters, the cable or attenuator, the receiver: the receiver alone is not separated from the transmitter"""
from dataclasses import dataclass

import numpy as np


def tone_burst(n: int, offset: float, fs: float, amplitude: float) -> np.ndarray:
    """`n` samples of a tone `offset` Hz from the centre, `amplitude` of full scale, faded in and out over a tenth each end"""
    t = np.arange(n) / fs
    edge = max(1, n // 10)
    env = np.ones(n)
    ramp = 0.5 - 0.5 * np.cos(np.pi * np.arange(edge) / edge)
    env[:edge], env[-edge:] = ramp, ramp[::-1]
    return (amplitude * env * np.exp(2j * np.pi * offset * t)).astype(np.complex64)


@dataclass
class Tone:
    gain: complex       # received over sent amplitude
    sinad_db: float     # the tone over all else in the stretch
    power_db: float     # the tone's power, dB full scale
    n: int              # samples analysed
    start: int          # where in the capture


def read_tone(x: np.ndarray, offset: float, fs: float, amplitude: float) -> Tone | None:
    """The tone burst in the capture `x`: located by its envelope (the middle of where it is over half its peak), then fitted at
    its known frequency. None when nothing stands out"""
    x = np.asarray(x, dtype=np.complex128)
    if len(x) < 64:
        return None
    k = max(3, len(x) // 200)
    env = np.convolve(np.abs(x), np.ones(k) / k, mode="same")
    top = float(env.max())
    if not top > 0 or top < 4 * float(np.percentile(env, 5)):
        return None
    on = np.flatnonzero(env > 0.5 * top)
    lo, hi = int(on[0]), int(on[-1]) + 1
    pad = (hi - lo) // 5 # the soft edges and the filters' settling
    seg = x[lo + pad: hi - pad]
    if len(seg) < 32:
        return None
    t = np.arange(len(seg)) / fs
    ref = np.exp(2j * np.pi * offset * t)
    a = complex(np.mean(seg * np.conj(ref)))
    res = seg - a * ref
    pa, pr = abs(a) ** 2, float(np.mean(np.abs(res) ** 2))
    return Tone(a / amplitude, float(10 * np.log10(pa / max(pr, 1e-30))), float(10 * np.log10(max(pa, 1e-30))), len(seg), lo + pad)


def compression(level_db: np.ndarray, gain_db: np.ndarray, drop: float = 1.0) -> float | None:
    """The level (dB, as `level_db`) the gain has fallen `drop` dB below its small signal value, interpolated; None when it
    has not. The small signal gain is the median of the lowest third of the steps"""
    level, gain = np.asarray(level_db, float), np.asarray(gain_db, float)
    order = np.argsort(level)
    level, gain = level[order], gain[order]
    if len(level) < 3:
        return None
    ref = float(np.median(gain[: max(1, len(gain) // 3)]))
    below = np.flatnonzero(gain < ref - drop)
    if not len(below):
        return None
    j = int(below[0])
    if j == 0:
        return float(level[0])
    g0, g1 = gain[j - 1], gain[j]
    frac = (ref - drop - g0) / (g1 - g0) if g1 != g0 else 0.0
    return float(level[j - 1] + frac * (level[j] - level[j - 1]))
