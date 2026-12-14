"""Flatness: the receiver's response across its own band (its anti-alias and decimation filters rolling off toward the
edges), measured from a noise floor and taken out of every spectrum

A radio's band is not flat: the filters ahead of the ADC and in the decimation chain roll off near +-fs/2, so a flat
noise floor slopes down toward the edges of the span. `fit` measures that shape from a trace of a quiet input (best
terminated, or a band with nothing in it): a wide running median ignores narrow carriers, a gaussian smooths what is
left, and the middle of the band is 0 dB. `Flatness.at` gives the response on any FFT size's bins, for the sample rate
it was measured at, to subtract from the levels.

Only a shape is taken out, not noise: where the response is far down the noise floor rises with the correction, and
past `MAX_DB` it is held (the last bins are aliasing as much as filtering)
"""
from dataclasses import dataclass

import numpy as np

from .. import settings


def _running_median(y: np.ndarray, width: int) -> np.ndarray:
    """The median of `width` bins around each bin (the ends mirrored)"""
    half = max(1, width // 2)
    pad = np.pad(y, half, mode="reflect" if len(y) > half else "edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(pad, 2 * half + 1), axis=1)


def _smooth(y: np.ndarray, sigma: float) -> np.ndarray:
    k = max(1, int(4 * sigma))
    x = np.arange(-k, k + 1)
    kernel = np.exp(-x ** 2 / (2 * sigma ** 2))
    pad = np.pad(y, k, mode="reflect" if len(y) > k else "edge")
    return np.convolve(pad, kernel / kernel.sum(), mode="valid")


def fit(trace_db) -> np.ndarray:
    """The response (dB, 0 in the middle of the band, negative where it rolls off) of a trace of a noise floor across
    the band, as many bins as the trace"""
    y = np.asarray(trace_db, dtype=np.float64)
    n = len(y)
    if n < 16:
        raise ValueError("a flatness needs a trace of 16 bins at least")
    good = np.isfinite(y)
    if not good.all():
        y = np.interp(np.arange(n), np.flatnonzero(good), y[good])
    shape = _smooth(_running_median(y, max(5, n // 32)), max(1.0, n / 128))
    lo, hi = int(n * (1 - settings.measure_flatness.CENTER) / 2), int(n * (1 + settings.measure_flatness.CENTER) / 2)
    return np.maximum(shape - np.median(shape[lo:hi]), -settings.measure_flatness.MAX_DB)


@dataclass(frozen=True)
class Flatness:
    """A receiver's response: `gain_db` at baseband `offsets` (Hz from the center), measured at sample rate `fs`"""
    fs: float
    offsets: np.ndarray
    gain_db: np.ndarray

    @classmethod
    def measure(cls, fs: float, trace_db, base: "Flatness | None" = None) -> "Flatness":
        """From a trace across the band at `fs`. `base`: the correction the trace was already taken through, the new
        one adds to it (a second store refines the first)"""
        y = np.asarray(trace_db, dtype=np.float64)
        n = len(y)
        offsets = (np.arange(n) - n // 2) * (fs / n)
        gain = fit(y)
        if base is not None:
            prior = base.at(fs, n)
            if prior is not None:
                gain = np.maximum(gain + prior, -settings.measure_flatness.MAX_DB)
        return cls(float(fs), offsets, gain)

    def matches(self, fs: float) -> bool:
        return abs(self.fs - fs) <= 1e-6 * max(abs(fs), 1.0)

    def at(self, fs: float, n: int) -> np.ndarray | None:
        """The response on the `n` bins of a spectrum at `fs` (centered, as the plots' bins), None when it was measured at
        another sample rate (another filter)"""
        if not self.matches(fs):
            return None
        offsets = (np.arange(n) - n // 2) * (fs / n)
        return np.interp(offsets, self.offsets, self.gain_db)

    def edge_db(self) -> float:
        """The deepest roll-off it corrects [dB, positive]"""
        return float(-self.gain_db.min()) if len(self.gain_db) else 0.0
