"""Logic view of an envelope: the digital signal a keyed carrier carries, its bit time and what it decodes to

An on-off keyed or amplitude shift keyed carrier is a digital signal in its envelope. `digitize` turns the envelope into
ones and zeros with a Schmitt trigger (two thresholds, so noise on an edge does not chatter), `runs` lists how long each
state lasts, `bit_time` finds the unit interval those lengths are whole multiples of, and `nrz`, `uart` and `manchester`
read the bits out. This is what a logic analyzer does with a wire, done to a radio's envelope: a decoder reads what the
levels say and not what a protocol's checksum would confirm, so each result says what it could not verify.
"""
from dataclasses import dataclass

import numpy as np


def thresholds(env: np.ndarray, hysteresis: float = 0.1) -> tuple[float, float, float, float]:
    """(base, top, low, high): the envelope's off and on levels (the modes of the lower and upper half of its range) and the two
    thresholds, `hysteresis` of the amplitude either side of the middle"""
    from .pulse import levels
    base, top = levels(np.nan_to_num(np.asarray(env, dtype=np.float64)))
    mid, half = (base + top) / 2.0, hysteresis * (top - base)
    return base, top, mid - half, mid + half

def digitize(env: np.ndarray, low: float, high: float, start: bool | None = None) -> np.ndarray:
    """The envelope as a boolean signal: on once it rises to `high`, off once it falls to `low`, and holding between (the
    state before the first crossing is `start`, or the nearer threshold's)"""
    env = np.asarray(env, dtype=np.float64)
    state = np.where(env >= high, 1, np.where(env <= low, 0, -1)).astype(np.int8)
    known = np.nonzero(state >= 0)[0]
    if not len(known):
        return np.full(len(env), bool(start), dtype=bool)
    last = np.maximum.accumulate(np.where(state >= 0, np.arange(len(env)), -1))
    out = np.where(last >= 0, state[np.maximum(last, 0)], state[known[0]] if start is None else int(start))
    return out.astype(bool)

def runs(bits: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(start, length, value) of every run of equal bits, in samples; the first and last run are cut by the record"""
    bits = np.asarray(bits, dtype=bool)
    if not len(bits):
        return np.empty(0, int), np.empty(0, int), np.empty(0, bool)
    edges = np.nonzero(bits[1:] != bits[:-1])[0] + 1
    starts = np.concatenate(([0], edges))
    lengths = np.diff(np.concatenate((starts, [len(bits)])))
    return starts, lengths, bits[starts]

def bit_time(lengths: np.ndarray, min_runs: int = 8, tol: float = 0.08) -> float | None:
    """The unit interval [samples] the run lengths are whole multiples of, None when there is not enough to say. The shortest
    runs give a first guess (the median of the shortest tenth, at least two); candidates around it are scored by how close
    each run is to a whole number of them; a fit must be within `tol` (relative, on average) and under half of what lengths with no
    unit would give, and of the fits about as good as the best the largest wins, so a bit time is not mistaken for half of itself. The result is the least squares unit at the runs' whole multiples"""
    n = np.asarray(lengths, dtype=np.float64)
    if len(n) < min_runs:
        return None
    srt = np.sort(n)
    guess = float(np.median(srt[:max(2, len(srt) // 10)]))
    cand = np.linspace(guess * 1.4, guess * 0.6, 161)   # largest first
    errs = np.empty(len(cand))
    fits = np.zeros(len(cand), dtype=bool)
    for j, t in enumerate(cand):
        k = np.maximum(np.round(n / t), 1.0)
        errs[j] = float(np.mean(np.abs(n - k * t) / (k * t)))
        # a unit much smaller than the data always fits some: it must beat what lengths with no unit would give (a rounding
        # error of a quarter of a unit on average), by half
        fits[j] = errs[j] <= min(tol, 0.5 * float(np.mean(1.0 / (4.0 * k))))
    if not fits.any():
        return None
    ok = np.nonzero(fits & (errs <= errs[fits].min() * 1.5 + 0.004))[0]
    best = float(cand[ok[0]])
    k = np.maximum(np.round(n / best), 1.0)
    return float(np.dot(k, n) / np.dot(k, k))

def nrz(start: np.ndarray, length: np.ndarray, value: np.ndarray, t: float) -> np.ndarray:
    """The bits of the runs read at the unit interval `t`: each run is its length over `t`, rounded, bits of its value (at
    least one). The partial run at either end of the record is dropped"""
    if len(length) < 3:
        return np.empty(0, dtype=bool)
    out = []
    for ln, v in zip(length[1:-1], value[1:-1]):
        out.append(np.full(max(1, int(round(ln / t))), v, dtype=bool))
    return np.concatenate(out) if out else np.empty(0, dtype=bool)

@dataclass
class Byte:
    at: int            # sample of the start bit's falling edge
    value: int
    ok: bool           # a stop bit where there should be one, and the parity if one was asked for
    why: str = ""

def uart(bits: np.ndarray, t: float, data: int = 8, parity: str = "none", stop: int = 1, lsb_first: bool = True) -> list[Byte]:
    """The bytes of a UART signal: `bits` is the sampled signal (one entry a sample, idle high), `t` the bit time in samples. A
    start bit is a falling edge; each bit is read in the middle of its time. Framing and parity errors are marked and the
    scan goes on after the frame that went wrong, so one bad byte does not take the rest"""
    bits = np.asarray(bits, dtype=bool)
    if not t >= 2 or parity not in ("none", "even", "odd") or not 1 <= data <= 9:
        raise ValueError("a UART needs a bit time of at least 2 samples, 1 to 9 data bits and parity none, even or odd")
    n = len(bits)
    frame = (1 + data + (parity != "none") + stop) * t
    out: list[Byte] = []
    i = 1
    while i < n:
        if not (bits[i - 1] and not bits[i]):
            i += 1
            continue
        if i + frame > n + t / 2:   # the record ends inside the frame
            break

        def at(k, i=i):   # bit k of the frame (0 is the start bit), read in the middle of its time
            return bool(bits[min(n - 1, int(round(i + (k + 0.5) * t)))])

        if at(0):   # the start bit does not hold: a glitch
            i += 1
            continue
        raw = [at(1 + k) for k in range(data)]
        word = sum(int(b) << (k if lsb_first else data - 1 - k) for k, b in enumerate(raw))
        ok, why, k = True, [], 1 + data
        if parity != "none":
            want = (sum(raw) % 2 == 0) if parity == "even" else (sum(raw) % 2 == 1)
            if at(k) != want:
                ok = False
                why.append("parity")
            k += 1
        if not all(at(k + s) for s in range(stop)):
            ok = False
            why.append("stop bit")
        out.append(Byte(i, word, ok, ",".join(why)))
        i = int(i + frame - t / 2) if ok else int(i + (1 + data) * t)
    return out

def manchester(length: np.ndarray, value: np.ndarray, t: float, rising_is_one: bool = True) -> tuple[list[int], int]:
    """(bits, errors) of Manchester coded runs (`runs`' lengths and values, without the cut first and last) with the bit time
    `t`: a transition in the middle of every bit, upward for a one with `rising_is_one` (IEEE 802.3 has it the other way, so
    set it to match the signal). A run is one or two half bit times; any other length is an error. The pairing of halves is
    the alignment where every pair differs, and the pairs that do not are counted as errors too"""
    half = t / 2.0
    halves: list[bool] = []
    errors = 0
    for ln, v in zip(length, value):
        k = ln / half
        r = int(round(k))
        if r in (1, 2) and abs(k - r) < 0.35:
            halves.extend([bool(v)] * r)
        else:
            errors += 1
            halves.append(bool(v))
    best = (len(halves) + 1, 0)
    for off in (0, 1):
        bad = sum(a == b for a, b in zip(halves[off::2], halves[off + 1::2]))
        if bad < best[0]:
            best = (bad, off)
    off = best[1]
    bits = [int(not a and b) if rising_is_one else int(a and not b) for a, b in zip(halves[off::2], halves[off + 1::2])]
    return bits, errors + best[0]
