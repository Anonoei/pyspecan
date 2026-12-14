"""Power meter: the power of a block in a band, as a sensor reports it: average, peak, minimum and crest factor

The block is filtered to the band (a brick wall in the FFT) and its instantaneous power |x|^2 read through an averaging
aperture. The readings are in dB relative to full scale; the plot adds the level calibration. `scatter_db` is how much the
average of a noise-like signal varies from block to block, from the number of independent samples the block holds
(bandwidth times duration): the statistical part of the uncertainty, which a longer block or a narrower band reduces.
"""
from dataclasses import dataclass

import numpy as np

from ..utils import fft


@dataclass
class Power:
    average: float      # mean power [dBFS]
    peak: float         # the highest power seen through the aperture [dBFS]
    minimum: float      # the lowest [dBFS]
    crest: float        # peak over average [dB]
    scatter_db: float   # one standard deviation of the average of a noise-like signal in this band and time [dB]
    bandwidth: float    # the band measured [Hz]
    duration: float     # the time measured [s]
    power: np.ndarray   # the power through the aperture over the block [dBFS]

def power(x: np.ndarray, fs: float, offset: float = 0.0, bw: float | None = None, aperture: float = 0.0) -> Power:
    """The power of `x` in `bw` Hz around `offset` Hz from the center (all of the sample rate by default), through an
    averaging `aperture` seconds long (a sample by default)"""
    x = np.asarray(x, dtype=np.complex128)
    n = len(x)
    if n < 2:
        raise ValueError("too few samples for a power reading")
    bw = fs if bw is None else float(bw)
    if not 0 < bw <= fs:
        raise ValueError(f"the bandwidth must be over 0 and at most the sample rate {fs:g} Hz")
    if bw < fs:
        spec = fft.fft(x)
        spec[np.abs(np.fft.fftfreq(n, 1 / fs) - offset) > bw / 2] = 0.0
        x = fft.ifft(spec)
    p = (x.real ** 2 + x.imag ** 2) # type: ignore
    m = max(1, int(round(aperture * fs)))
    if m > 1:
        c = np.concatenate(([0.0], np.cumsum(p)))
        p = (c[m:] - c[:-m]) / m
    if not len(p):
        raise ValueError("the aperture is longer than the block")
    avg = float(np.mean(p))
    floor = 1e-30
    db = 10 * np.log10(np.maximum(p, floor))
    a = 10 * np.log10(max(avg, floor))
    peak, low = float(db.max()), float(db.min())
    dur = n / fs
    independent = max(bw * dur, 1.0)
    return Power(a, peak, low, peak - a, float(4.343 / np.sqrt(independent)), bw, dur, db)
