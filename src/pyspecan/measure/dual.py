"""Two receive channels of the same signal (numpy only): merging a high and a low gain spectrum, and the cross spectrum

    merged = merge(high_db, low_db)            # low where it is above its own floor, else high: the dynamic range of both
    avg = Cross(100); avg.add(spec_a, spec_b)  # rows of complex spectra; avg.power, avg.coherence, avg.phase
"""
import math
from dataclasses import dataclass

import numpy as np

_LN10_10 = math.log(10.0) / 10.0


@dataclass(frozen=True)
class Merged:
    """`level`: the merged trace. `from_low`: the bins taken from the low gain channel. `internal`: bins where the channels
    disagree by more than the tolerance although the low gain one is above its floor (the high gain channel makes products of its
    own there, or compresses), `floor`: the low gain channel's noise floor [dB]"""
    level: np.ndarray
    from_low: np.ndarray
    internal: np.ndarray
    floor: float


def floor_of(db: np.ndarray) -> float:
    """The noise floor of a spectrum in dB: its median, which signals sparse in the span do not move"""
    return float(np.median(db))


def merge(high: np.ndarray, low: np.ndarray, margin: float = 10.0, tolerance: float = 6.0) -> Merged:
    """The high gain spectrum `high` and the low gain one `low`, both in dB on the same scale (`low` with the gain
    difference added). A bin the low gain channel measures `margin` dB over its own floor is taken from it, since the
    high gain channel may be overloaded there, the rest from the high gain channel, which is the quieter one."""
    if high.shape != low.shape:
        raise ValueError("the two spectra differ in size")
    floor = floor_of(low)
    from_low = low > floor + margin
    level = np.where(from_low, low, high)
    internal = from_low & (np.abs(high - low) > tolerance)
    return Merged(level, from_low, internal, floor)


def mean_db(rows: np.ndarray) -> np.ndarray:
    """(k, n) dB rows -> their power average in dB (one row of n)"""
    return 10.0 * np.log10(np.mean(np.exp(np.atleast_2d(rows) * _LN10_10), axis=0)) # exp: 11 times quicker than 10 ** (x / 10)


class Cross:
    """The averaged cross spectrum of two channels' spectra. Each channel's own receiver noise is not correlated with the
    other's, so it averages away in `Sxy` while a signal both receive stays: the floor of `power` falls about 5 log10(n)
    dB below a single channel's, which is what lets it show what is under the receivers' own noise. `n` frames are averaged
    (running: the first n are a plain mean, then each new frame counts 1/n)"""
    def __init__(self, n: int = 100):
        self.n = max(1, int(n))
        self.count = 0
        self.sxy: np.ndarray | None = None # None until the first frames are added
        self.sxx: np.ndarray | None = None
        self.syy: np.ndarray | None = None

    def reset(self):
        self.count = 0
        self.sxy = self.sxx = self.syy = None

    def add(self, a: np.ndarray, b: np.ndarray):
        """Rows (k, n) of complex spectra of the two channels' same frames"""
        if a.shape != b.shape:
            raise ValueError("the two spectra differ in size")
        for x, y in zip(a, b):
            xy, xx, yy = x * np.conj(y), x.real**2 + x.imag**2, y.real**2 + y.imag**2
            if self.sxy is None or self.sxy.shape != xy.shape:
                self.sxy, self.sxx, self.syy, self.count = xy.astype(np.complex128), xx.astype(np.float64), yy.astype(np.float64), 1
                continue
            self.count = min(self.count + 1, self.n)
            w = 1.0 / self.count
            self.sxy += w * (xy - self.sxy)
            self.sxx += w * (xx - self.sxx)
            self.syy += w * (yy - self.syy)

    @property
    def power(self) -> np.ndarray:
        """|Sxy|, in the units of a spectrum's power (|X|^2)"""
        assert self.sxy is not None, "nothing added yet"
        return np.abs(self.sxy)

    @property
    def coherence(self) -> np.ndarray:
        """|Sxy|^2 / (Sxx Syy): 1 where the channels carry the same signal, near 0 where they have only their own noise
        (one frame always reads 1)"""
        assert self.sxy is not None and self.sxx is not None and self.syy is not None, "nothing added yet"
        return np.abs(self.sxy) ** 2 / np.maximum(self.sxx * self.syy, 1e-300)

    @property
    def phase(self) -> np.ndarray:
        """The phase of channel a relative to b [rad] at each bin"""
        assert self.sxy is not None, "nothing added yet"
        return np.angle(self.sxy)
