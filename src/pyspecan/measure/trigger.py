"""Oscilloscope triggering and decimation, and the gate that picks the frames of a gated spectrum"""
import numpy as np
from numpy.typing import NDArray

SOURCES = ("I", "Q", "Mag")
EDGES = ("rising", "falling")

def signal(samples: NDArray[np.complexfloating], source: str = "I") -> np.ndarray:
    """The real signal a trigger watches"""
    if source == "I":
        return samples.real
    if source == "Q":
        return samples.imag
    if source == "Mag":
        return np.abs(samples)
    raise ValueError(f"unknown trigger source {source!r}, use {', '.join(SOURCES)}")

def find(sig: np.ndarray, level: float = 0.0, edge: str = "rising", spacing: float = 0.0) -> np.ndarray:
    """Fractional sample positions where `sig` crosses `level` on `edge`, oldest first

    A crossing between samples i-1 and i is placed by linear interpolation, so a trace drawn
    relative to it does not jitter by a sample. Triggers closer than `spacing` samples to the
    previous kept one are skipped (a scope re-arms only after its record and holdoff).
    """
    sig = np.asarray(sig, dtype=np.float64)
    if len(sig) < 2:
        return np.empty(0)
    a, b = sig[:-1], sig[1:]
    if edge == "rising":
        idx = np.flatnonzero((a < level) & (b >= level))
    elif edge == "falling":
        idx = np.flatnonzero((a > level) & (b <= level))
    else:
        raise ValueError(f"unknown trigger edge {edge!r}, use {', '.join(EDGES)}")
    pos = idx + (level - a[idx]) / (b[idx] - a[idx]) # b != a: they lie on opposite sides of level
    if spacing <= 1 or len(pos) < 2:
        return pos
    kept = []
    i = 0
    while i < len(pos):
        kept.append(pos[i])
        i = int(np.searchsorted(pos, pos[i] + spacing, side="left"))
    return np.asarray(kept)

def envelope(sig: np.ndarray, bins: int) -> tuple[np.ndarray, np.ndarray]:
    """(min, max) of `sig` over `bins` equal spans, a spike shorter than a span is kept

    With no more samples than bins, the samples themselves are both min and max.
    """
    sig = np.asarray(sig)
    n = len(sig)
    if n <= bins:
        return sig, sig
    edges = (np.arange(bins) * n) // bins
    return np.minimum.reduceat(sig, edges), np.maximum.reduceat(sig, edges)

def power_db(samples: np.ndarray, smooth: int = 1) -> np.ndarray:
    """Each sample's power in dB full scale (|x|^2 = 1 is 0 dBFS), a moving average over `smooth` samples first"""
    p = np.abs(np.asarray(samples)) ** 2
    if smooth > 1 and len(p) >= smooth:
        c = np.concatenate(([0.0], np.cumsum(p, dtype=np.float64)))
        p = np.concatenate((np.full(smooth - 1, c[smooth] / smooth), (c[smooth:] - c[:-smooth]) / smooth))
    return 10.0 * np.log10(np.maximum(p, 1e-30))

def gate_spans(power: np.ndarray, level: float, delay: int = 0, length: int = 0) -> list[tuple[int, int]]:
    """[(start, stop)) sample spans a gate is open over: each run of `power` at or over `level` opens it `delay` samples
    after the run starts, for `length` samples (0: until the run ends). A run already on at the start of the record has
    no edge to delay from and is used from its start"""
    on = np.asarray(power) >= level
    if not on.any():
        return []
    d = np.diff(on.astype(np.int8))
    starts = np.flatnonzero(d == 1) + 1
    stops = np.flatnonzero(d == -1) + 1
    if on[0]:
        starts = np.concatenate(([0], starts))
    if on[-1]:
        stops = np.concatenate((stops, [len(on)]))
    out = []
    for a, b in zip(starts, stops, strict=True):
        a0 = int(a) + (delay if a > 0 else 0)
        b0 = min(a0 + length, len(on)) if length > 0 else int(b)
        if b0 > a0:
            out.append((a0, b0))
    return out

def frame_starts(spans: list[tuple[int, int]], n: int) -> np.ndarray:
    """Starts of the back to back `n` sample frames that fit inside the spans"""
    starts = [np.arange(a, b - n + 1, n) for a, b in spans if b - a >= n]
    return np.concatenate(starts).astype(np.int64) if starts else np.empty(0, np.int64)

def auto_level(power: np.ndarray) -> float:
    """A gate level between the floor and the peaks: halfway (in dB) from the 10th to the 99th percentile"""
    lo, hi = np.percentile(power, (10, 99))
    return float((lo + hi) / 2)

def qualify(hit: np.ndarray, need: int, carry: int = 0) -> tuple[np.ndarray, int]:
    """Time qualification of a per frame condition: the frames of each run of `hit` that lasts `need` frames or more
    (the frames of the run before this block count, `carry` of them). Returns (which frames to keep, the length the run
    still on at the end of the block has, to pass to the next block). A run that has not got there yet is held back, and
    the part of it in the next block is kept once it does: what came before is not given back"""
    hit = np.asarray(hit, dtype=bool)
    keep = np.zeros(len(hit), dtype=bool)
    if need <= 1:
        return hit.copy(), 0
    i, n = 0, len(hit)
    while i < n:
        if not hit[i]:
            i += 1
            continue
        j = i
        while j < n and hit[j]:
            j += 1
        total = (carry if i == 0 else 0) + (j - i)
        if total >= need:
            keep[i:j] = True
        i = j
    run = 0
    if n and hit[-1]:
        k = n
        while k > 0 and hit[k - 1]:
            k -= 1
        run = (n - k) + (carry if k == 0 else 0)
    return keep, run

def periodic_starts(length: int, n: int, period: int, wait: int = 0) -> tuple[np.ndarray, int]:
    """Where the frames of `n` samples start in a block of `length` samples when one is taken every `period` samples,
    the first `wait` samples in. Returns (starts, wait for the next block): the samples that remain before the next one,
    a period that does not fit a whole frame in the block is given up (the next block starts a new one)"""
    if period < 1:
        raise ValueError("the period is one sample or more")
    starts = np.arange(max(wait, 0), max(length - n + 1, 0), period, dtype=np.int64)
    nxt = int(starts[-1]) + period if len(starts) else max(wait, 0)
    return starts, max(nxt - length, 0)

def edge_hits(level: np.ndarray, threshold: float, slope: str = "rising", last: bool | None = None) -> tuple[np.ndarray, bool]:
    """Which frames cross `threshold` between the frame before and themselves: rising (it goes over), falling (it goes
    under) or either. `last` is whether the frame before the block was over (None: unknown, the first frame has no edge).
    Returns (the frames that crossed, whether the block's last frame is over)"""
    over = np.asarray(level) >= threshold
    if not len(over):
        return over, last if last is not None else False
    prev = np.concatenate(([over[0] if last is None else last], over[:-1]))
    up, down = over & ~prev, ~over & prev
    hit = up if slope == "rising" else down if slope == "falling" else up | down
    return hit, bool(over[-1])

def held_edges(level: np.ndarray, threshold: float, need: int, slope: str = "rising", last: bool | None = None,
               run: int = 0) -> tuple[np.ndarray, int, bool, int]:
    """`edge_hits` for crossings that have to last: the frames `need` after whose crossing (that one included) the level is
    still on the side it crossed to. `run` is how many frames a crossing before the block has lasted (0: none pending).
    Returns (the frames, how many crossings there were, whether the last frame is over, the run to pass to the next block)"""
    over = np.asarray(level) >= threshold
    hit = np.zeros(len(over), dtype=bool)
    crossed = 0
    for i, now in enumerate(over.tolist()):
        if last is not None and now != last:
            run = 1 if slope == "either" or now == (slope == "rising") else 0
            crossed += run
        elif run:
            run += 1
        if run >= need:
            hit[i], run = True, 0
        last = now
    return hit, crossed, bool(last), run
