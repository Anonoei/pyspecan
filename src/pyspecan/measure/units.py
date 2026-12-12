"""Spectrum scaling: windowed FFT bins -> calibrated dB"""
import numpy as np

UNITS = ("dB/Hz", "dBFS", "dBm", "dBm/Hz", "dBmV", "dBuV", "dBuV/m")
# the calibrated units, with what each reads for 0 dBm: a voltage level across 50 ohm (dBuV = dBm + 90 + 10 log10(50))
LEVEL_OFFSET = {"dBm": 0.0, "dBm/Hz": 0.0, "dBmV": 30.0 + 10.0 * np.log10(50.0), "dBuV": 90.0 + 10.0 * np.log10(50.0),
                "dBuV/m": 90.0 + 10.0 * np.log10(50.0)} # dBuV/m: dBuV plus an antenna factor, added per bin by the plot
FLOOR = 1e-30

def db_to_lin(db):
    return 10.0 ** (np.asarray(db, dtype=float) / 10.0)

def lin_to_db(lin):
    return 10.0 * np.log10(np.maximum(lin, FLOOR))

def is_density(unit: str) -> bool:
    return unit in ("dB/Hz", "dBm/Hz")

def rbw(fs: float, nfft: int, w: np.ndarray) -> float:
    """Resolution bandwidth (Hz) = ENBW * fs / nfft"""
    from .windows import enbw
    return enbw(w) * fs / nfft

def nfft_for_rbw(fs: float, target: float, w_name: str = "blackman", lo: int = 2, hi: int = 20) -> int:
    """The FFT size (a power of two, 2**lo to 2**hi) whose RBW with the window `w_name` is nearest `target` Hz in
    ratio. The window's ENBW in bins hardly depends on its size, so it is taken at 4096 points"""
    from .windows import enbw, window
    bins = enbw(window(w_name, 4096))
    exp = int(round(np.log2(bins * fs / target)))
    return 1 << min(max(exp, lo), hi)

def level_offset(unit: str, cal_db: float = 0.0, ext_gain_db: float = 0.0, enbw: float | None = None) -> float:
    """dB to add to a power in dBFS for a level in `unit`: the calibration for the calibrated units, and for a density
    unit the division by the noise bandwidth `enbw` (Hz) the power was measured in (a power unit ignores it)"""
    if unit not in UNITS:
        raise ValueError(f"unknown unit {unit!r}")
    off = cal_db - ext_gain_db + LEVEL_OFFSET[unit] if unit in LEVEL_OFFSET else 0.0
    if is_density(unit):
        if not enbw or enbw <= 0:
            raise ValueError("a density unit needs the noise bandwidth")
        off -= 10.0 * np.log10(enbw)
    return float(off)

def scale(spectra: np.ndarray, fs: float, w: np.ndarray, unit: str = "dB/Hz",
          cal_db: float = 0.0, ext_gain_db: float = 0.0) -> np.ndarray:
    """(k, nfft) complex spectra of x*w -> dB in `unit`

    Density units divide by fs*sum(w^2), so white noise of variance s2 reads 10log10(s2/fs)
    for any window. Power units divide by sum(w)^2, so a full scale complex tone reads 0 dBFS.
    The calibrated units (`LEVEL_OFFSET`: dBm, dBmV, dBuV) add `cal_db` (the dBm reading at 0 dBFS) and subtract
    `ext_gain_db`; dBmV and dBuV are the dBm reading as a voltage across 50 ohm.
    """
    spectra = np.asarray(spectra)
    p = np.abs(spectra)
    np.multiply(p, p, out=p)
    return _to_db(p, fs, w, unit, cal_db, ext_gain_db)

def scale_power(power: np.ndarray, fs: float, w: np.ndarray, unit: str = "dB/Hz",
                cal_db: float = 0.0, ext_gain_db: float = 0.0) -> np.ndarray:
    """`scale` of spectra given as their power |X|^2 (kept: a new array is returned)"""
    return _to_db(np.maximum(np.asarray(power), 0.0), fs, w, unit, cal_db, ext_gain_db)

def _to_db(p: np.ndarray, fs: float, w: np.ndarray, unit: str, cal_db: float, ext_gain_db: float) -> np.ndarray:
    """dB of the power `p` (a new array, overwritten) in `unit`: the window's power folds into one dB offset, and the math
    stays in the power's precision"""
    if unit not in UNITS:
        raise ValueError(f"unknown unit {unit!r}")
    w = np.asarray(w, dtype=float)
    den = fs * np.sum(w**2) if is_density(unit) else np.sum(w)**2
    np.maximum(p, FLOOR * den, out=p)
    np.log10(p, out=p)
    p *= 10.0
    offset = -10.0 * np.log10(den)
    if unit in LEVEL_OFFSET:
        offset += cal_db - ext_gain_db + LEVEL_OFFSET[unit]
    p += p.dtype.type(offset)
    return p

# what the level unit of a plot measures: a power in `dB` or a density in `dB/Hz`
POWER_UNIT = {"dB/Hz": "dB", "dBFS": "dBFS", "dBm": "dBm", "dBm/Hz": "dBm", "dBmV": "dBmV", "dBuV": "dBuV", "dBuV/m": "dBuV/m"}
DENSITY_UNIT = {"dB/Hz": "dB/Hz", "dBFS": "dBFS/Hz", "dBm": "dBm/Hz", "dBm/Hz": "dBm/Hz", "dBmV": "dBmV/Hz", "dBuV": "dBuV/Hz", "dBuV/m": "dBuV/m/Hz"}
