"""Noise figure by the Y-factor method: the noise power with a noise source on (hot) and off (cold)

For a noise source of excess noise ratio `enr` (dB) at its cold temperature of 290 K, a receiver with noise factor F reads
a power ratio Y = hot / cold, and F = ENR / (Y - 1). With a device under test in front of the receiver, its own noise
factor comes from the second stage correction F = F_sys - (F_rx - 1) / G, the gain G found from how much the hot - cold
difference grows when the device is inserted. All powers are linear (never dB), per bin, in one unit.
"""
from dataclasses import dataclass

import numpy as np

MIN_Y = 1.0005 # a ratio this close to 1 (hot and cold alike) has no noise figure to read

@dataclass
class NoiseFigure:
    nf_db: np.ndarray           # the noise figure per bin (the device's when a calibration is given, else the system's)
    gain_db: np.ndarray | None  # the device's gain per bin, with a calibration
    system_db: np.ndarray       # the noise figure of everything measured (the device and the receiver behind it)
    y_db: np.ndarray            # the hot / cold ratio in dB, whatever the noise figure

def y_factor(hot, cold, enr_db) -> tuple[np.ndarray, np.ndarray]:
    """(noise figure in dB, Y in dB) per bin of `hot` and `cold` powers; NaN where the source made no difference
    (Y at or under 1)"""
    hot, cold = np.asarray(hot, dtype=np.float64), np.asarray(cold, dtype=np.float64)
    if hot.shape != cold.shape:
        raise ValueError("hot and cold have to cover the same bins")
    y = hot / np.maximum(cold, 1e-300)
    ok = y > MIN_Y
    f = np.full(y.shape, np.nan)
    enr = 10.0 ** (np.asarray(enr_db, dtype=np.float64) / 10.0)
    f[ok] = (np.broadcast_to(enr, y.shape)[ok]) / (y[ok] - 1.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        return 10.0 * np.log10(np.where(f > 0, f, np.nan)), 10.0 * np.log10(np.maximum(y, 1e-300))

def measure(hot, cold, enr_db, cal_hot=None, cal_cold=None) -> NoiseFigure:
    """The noise figure from the (hot, cold) powers measured with the device and, when given, the (cal_hot, cal_cold)
    of the receiver alone: then the result is the device's, with its gain, by the second stage correction"""
    sys_db, y_db = y_factor(hot, cold, enr_db)
    if cal_hot is None or cal_cold is None:
        return NoiseFigure(sys_db, None, sys_db, y_db)
    rx_db, _ = y_factor(cal_hot, cal_cold, enr_db)
    dh = np.asarray(hot, dtype=np.float64) - np.asarray(cold, dtype=np.float64)
    dc = np.asarray(cal_hot, dtype=np.float64) - np.asarray(cal_cold, dtype=np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        g = np.where((dh > 0) & (dc > 0), dh / dc, np.nan)
        f_dut = 10.0 ** (sys_db / 10.0) - (10.0 ** (rx_db / 10.0) - 1.0) / g
        return NoiseFigure(10.0 * np.log10(np.where(f_dut > 0, f_dut, np.nan)), 10.0 * np.log10(g), sys_db, y_db)
