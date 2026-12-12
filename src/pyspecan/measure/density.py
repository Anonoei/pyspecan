"""Density of a spectrum display: how often the traces of frames pass through a box of frequency and level, the number
a real-time analyzer reads off its persistence (DPX) display at a point"""
import numpy as np


def passes(rows: np.ndarray, freqs: np.ndarray, f_lo: float, f_hi: float, l_lo: float, l_hi: float) -> np.ndarray:
    """Which of the `rows` (frames of levels at `freqs`) pass through the box: a bin of the frames inside it, or a line from
    one bin to the next that crosses it (a trace is drawn joined up, so a steep edge between bins is in the box too)"""
    rows = np.atleast_2d(rows)
    if l_hi < l_lo or f_hi < f_lo:
        raise ValueError("a density box has its low edges under its high ones")
    sel = np.flatnonzero((freqs >= f_lo) & (freqs <= f_hi))
    if not len(sel) or not len(rows):
        return np.zeros(len(rows), dtype=bool)
    r = rows[:, sel]
    above, below = r > l_hi, r < l_lo
    hit = (~above & ~below).any(axis=1)
    if r.shape[1] > 1:
        hit |= ((above[:, :-1] & below[:, 1:]) | (below[:, :-1] & above[:, 1:])).any(axis=1)
    return hit

def density(rows: np.ndarray, freqs: np.ndarray, f_lo: float, f_hi: float, l_lo: float, l_hi: float) -> tuple[float, np.ndarray]:
    """The share (0 to 1) of the frames passing through the box, and which they are"""
    hit = passes(rows, freqs, f_lo, f_hi, l_lo, l_hi)
    return (float(hit.mean()) if len(hit) else 0.0), hit
