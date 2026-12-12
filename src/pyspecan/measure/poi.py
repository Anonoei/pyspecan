"""Probability of intercept of a real-time spectrum analyzer: the shortest pulse it sees at its full level

A real-time analyzer cuts the signal into overlapping frames (`nfft` samples, a new one every `hop`), each weighted by a
window. A burst of a tone `d` samples long is read at the fraction of the level a continuous tone reads that the window's
weight over the burst's part of the frame holds: a burst in the window's tail reads low. The frame that holds the burst
best, wherever it falls against the frame grid, sets what the instrument reports for it. The **minimum duration for 100 %
intercept at a level accuracy** is the shortest burst whose best frame reads within that many dB of the continuous tone, for
every position of the burst: a shorter one is seen only by chance, so with a probability under 1. Overlap and window set it,
and it is a statement about the analysis alone: a gap in the samples (`Source.tick(contiguous)`, a radio's overrun) or a
block of frames that takes longer to compute than it covers voids it (see `verify.checks.poi_claim`).
"""
from functools import lru_cache

import numpy as np

from .windows import window


def fraction(w: np.ndarray, hop: int, d: int, offsets: int = 64) -> float:
    """The worst case, over where a burst of `d` samples starts against the frame grid, of the best frame's reading of it, as a
    fraction (0 to 1) of what a continuous tone reads: window weights `w` (one frame), a new frame every `hop` samples"""
    n = len(w)
    c = np.concatenate(([0.0], np.cumsum(w)))
    total = c[-1]
    worst = 1.0
    for s in np.unique(np.linspace(0, hop, offsets, endpoint=False).astype(int)):
        best = 0.0
        first = -(-(s - n + 1) // hop)   # the first frame (index j, starting j * hop) that reaches the burst
        for j in range(first, (s + d) // hop + 1):
            f = j * hop
            lo, hi = max(s, f), min(s + d, f + n)
            if hi > lo:
                best = max(best, (c[hi - f] - c[lo - f]) / total)
        worst = min(worst, best)
    return float(worst)

@lru_cache(maxsize=64)
def min_duration(fs: float, nfft: int, overlap: float = 0.5, win: str = "blackman", tol_db: float = 1.0) -> float:
    """The shortest burst [s] a real-time analyzer with these settings reads within `tol_db` of a continuous tone wherever it
    falls: frames of `nfft` samples at `fs`, `overlap` (0 to under 1) of each shared with the next, window `win`. Found by
    bisection on the burst length (the reading only rises with it)"""
    if not 0 <= overlap < 1:
        raise ValueError("overlap is 0 or more and under 1")
    if not tol_db > 0:
        raise ValueError("the level accuracy is above 0 dB")
    w = window(win, nfft)
    hop = max(1, int(round(nfft * (1 - overlap))))
    need = 10 ** (-tol_db / 20)
    lo, hi = 1, nfft + hop      # a burst this long covers a whole frame wherever it falls
    while lo < hi:
        mid = (lo + hi) // 2
        if fraction(w, hop, mid) >= need:
            hi = mid
        else:
            lo = mid + 1
    return lo / fs

def frame_rate(fs: float, nfft: int, overlap: float = 0.5) -> float:
    """New frames per second of a gapless analysis [Hz]: the rate the computation must keep up with"""
    return fs / max(1, int(round(nfft * (1 - overlap))))
