"""Peak search"""
import math

import numpy as np

from .. import settings
from ..utils import fft
from . import windows


def _walk_min(y: np.ndarray, i: int, step: int) -> float:
    """Lowest value walking from i in direction `step` until a value higher than y[i] (or the edge)"""
    lvl = y[i]
    lo = lvl
    pos = i + step
    chunk = 64
    while 0 <= pos < len(y):
        if step > 0:
            seg = y[pos:pos + chunk]
        else:
            seg = y[max(pos - chunk + 1, 0):pos + 1][::-1]
        hit = np.flatnonzero(seg > lvl)
        if len(hit):
            if hit[0]:
                lo = min(lo, float(seg[:hit[0]].min()))
            break
        lo = min(lo, float(seg.min()))
        pos += step * len(seg)
        chunk *= 2
    return lo

def _prominence(y: np.ndarray, i: int) -> float:
    """Height of y[i] above the higher of the left / right bases"""
    return float(y[i] - max(_walk_min(y, i, -1), _walk_min(y, i, 1)))

def find_peaks(y: np.ndarray, n: int, threshold: float | None = None, excursion_db: float = 6.0) -> np.ndarray:
    """Indices of the n highest local maxima of `y` that rise >= excursion_db above their surroundings
    (and are >= threshold when given), sorted by level, highest first"""
    y = np.asarray(y, dtype=float)
    if len(y) < 3 or n <= 0:
        return np.empty(0, dtype=np.intp)
    mid = y[1:-1]
    cand = np.flatnonzero((mid > y[:-2]) & (mid >= y[2:])) + 1
    if threshold is not None:
        cand = cand[y[cand] >= threshold]
    cand = cand[np.argsort(-y[cand], kind="stable")]
    found = []
    for i in cand:
        if _prominence(y, int(i)) >= excursion_db:
            found.append(int(i))
            if len(found) >= n:
                break
    return np.array(found, dtype=np.intp)

def interp(y: np.ndarray, i: int, circular: bool = False, log: bool = False) -> tuple[float, float]:
    """Parabolic refinement around bin i -> (fractional index, level). circular: bin 0 follows the last (a spectrum, a
    circular correlation), else an end bin is returned as it is. log: the parabola goes through the logarithms (a window's
    main lobe in power is nearly a gaussian), the level returned as y's are"""
    n = len(y)
    if not circular and (i <= 0 or i >= n - 1):
        return float(i), float(y[i])
    a, b, c = float(y[(i - 1) % n]), float(y[i]), float(y[(i + 1) % n])
    if log:
        a, b, c = math.log(a + 1e-300), math.log(b + 1e-300), math.log(c + 1e-300)
    den = a - 2*b + c
    if den == 0:
        return float(i), float(y[i])
    d = 0.5 * (a - c) / den
    level = b - 0.25 * (a - c) * d
    return i + d, math.exp(level) if log else level

def tone_power(x: np.ndarray) -> np.ndarray:
    """|FFT|^2 of the hann windowed `x`, bin 0 first: what the strongest tone of a block is looked for in"""
    return np.abs(fft.fft(x * windows.window("hanning", len(x)))) ** 2

def wrapped_hz(bins: float, n: int, fs: float) -> float:
    """The frequency of (fractional) bin `bins` of an `n` point transform, in +-fs/2"""
    f = bins * fs / n
    return float(f - fs if f > fs / 2 else f)

def floor_of(db: np.ndarray, sample: int = settings.measure_peaks.FLOOR_SAMPLE) -> float:
    """The noise floor of levels in dB: their median, which signals sparse in the span do not move. A large set is read at
    an even subsample (an odd step, so it does not keep to the same bins of every row)"""
    v = np.ravel(db)
    if v.size > sample:
        v = v[:: (v.size // sample) | 1]
    return float(np.median(v))
