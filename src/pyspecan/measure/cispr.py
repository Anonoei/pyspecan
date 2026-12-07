"""CISPR 16-1-1 measuring bandwidths and their filter shape

An EMC receiver does not use a 3 dB resolution bandwidth: CISPR names the **6 dB** bandwidth of each band (200 Hz below
150 kHz, 9 kHz to 30 MHz, 120 kHz to 1 GHz, 1 MHz above) and a selectivity the filter must stay inside. The window of a
spectrum analyzer's FFT is not that filter, so `apply` puts it there: it takes a spectrum measured with finer bins, as a
power density, and measures it through a Gaussian filter whose 6 dB bandwidth is the band's. A Gaussian is the shape the
standard's tolerance mask is built around, and its skirts fall faster than the mask's lower bound; this is the shape's
approximation and a calibrated receiver is checked against the mask, which this is not.
"""
import numpy as np

from .units import db_to_lin, lin_to_db, nfft_for_rbw


class Band:
    """A measuring band: its name, where it starts [Hz], and the 6 dB bandwidth it is measured with [Hz]"""
    def __init__(self, name: str, lo: float, bw6: float):
        self.name, self.lo, self.bw6 = name, lo, bw6

BANDS = (Band("A", 9e3, 200.0), Band("B", 150e3, 9e3), Band("C/D", 30e6, 120e3), Band("E", 1e9, 1e6))
NAMES = tuple(b.name for b in BANDS)

def band_for(freq: float, name: str = "auto") -> Band:
    """Band `name` (A, B, C/D, E), or the one `freq` falls in (below 9 kHz is A, the lowest)"""
    if name != "auto":
        if name not in NAMES:
            raise ValueError(f"unknown CISPR band {name!r}, one of: {', '.join(NAMES)}")
        return BANDS[NAMES.index(name)]
    hit = BANDS[0]
    for b in BANDS:
        if freq >= b.lo:
            hit = b
    return hit

_SLOPE = 6.0 * np.log(10.0) / 10.0 * 4.0 # |H|^2 = exp(-_SLOPE * (f / bw6)^2): 6 dB down at f = bw6 / 2

def response_db(offset, bw6: float) -> np.ndarray:
    """The filter's response [dB] at `offset` Hz from its center"""
    return -6.0 * (2.0 * np.asarray(offset, dtype=float) / bw6) ** 2

def enbw(bw6: float) -> float:
    """The filter's noise bandwidth [Hz]: what white noise of density d reads, as d * enbw"""
    return float(bw6 * np.sqrt(np.pi / _SLOPE))

def nfft(fs: float, bw6: float, window: str = "blackman") -> int:
    """The FFT size whose bins are fine enough (a quarter of the bandwidth) for `apply` to shape the filter"""
    return nfft_for_rbw(fs, bw6 / 4.0, window)

def apply(level_db, df: float, bw6: float, rbw: float, density: bool = False) -> np.ndarray:
    """A spectrum of bins `df` apart, measured with a resolution bandwidth `rbw`, through the filter of 6 dB bandwidth `bw6`.

    `level_db` is a power in each bin (dBm...) or, with `density`, a density (dBm/Hz). Returns the same kind of level as
    the filter reads it: the power through the filter, or its density. Bins are taken with the filter centered on each; the
    ends are measured with what lies inside the span."""
    y = np.asarray(level_db, dtype=float)
    lin = db_to_lin(y) if density else db_to_lin(y) / rbw # a power per Hz either way
    half = int(np.ceil(1.5 * bw6 / df)) # the kernel to 1.5 x the bandwidth: down 54 dB
    k = np.exp(-_SLOPE * (np.arange(-half, half + 1) * df / bw6) ** 2)
    padded = np.concatenate((np.full(half, lin[0]), lin, np.full(half, lin[-1]))) if len(lin) else lin
    power = np.convolve(padded, k, mode="valid") * df # W through the filter
    return lin_to_db(power / enbw(bw6) if density else power)

def centre(rows_db, df: float, bw6: float, rbw: float, density: bool = False, offset: float = 0.0) -> np.ndarray:
    """The level a CISPR filter reads, for each of the (k, n) rows of a spectrum of bins `df` apart, centered on the frequency
    `offset` Hz from the middle bin (n // 2): `apply` for one frequency, over every frame of a dwell"""
    rows = np.atleast_2d(np.asarray(rows_db, dtype=float))
    n = rows.shape[-1]
    mid = int(np.clip(n // 2 + round(offset / df), 0, n - 1))
    half = min(int(np.ceil(1.5 * bw6 / df)), mid, n - 1 - mid)
    k = np.exp(-_SLOPE * (np.arange(-half, half + 1) * df / bw6) ** 2)
    lin = db_to_lin(rows[:, mid - half:mid + half + 1])
    power = (lin if density else lin / rbw) @ k * df
    return lin_to_db(power / enbw(bw6) if density else power)

def readings(env_db, dt: float, freq: float) -> dict[str, float | None]:
    """Peak, quasi-peak and CISPR average [dB, as the rows were] of an envelope level measured every `dt` seconds. Quasi-peak
    is defined to 1 GHz and None above it. The weighting is `quasipeak`'s, in its time constants: an approximation"""
    from . import quasipeak
    env = np.asarray(env_db, dtype=float).reshape(-1, 1)
    band = quasipeak.band_for(freq)
    out: dict[str, float | None] = {"peak": float(env.max()), "quasi-peak": None, "average": None}
    out["average"] = float(quasipeak.Weighting("average", band, dt).update(env)[0])
    if freq < 1e9:
        out["quasi-peak"] = float(quasipeak.Weighting("quasi-peak", band, dt).update(env)[0])
    return out
