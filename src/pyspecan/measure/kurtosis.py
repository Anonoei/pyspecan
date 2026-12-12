"""Spectral kurtosis: how non-Gaussian each frequency bin is over time

For each bin the power of M independent frames gives S1 = sum p and S2 = sum p^2, and the estimator (Antoni, Randall)
SK = M / (M - 1) * ((M + 1) * S2 / S1^2 - 2)
is 0 for Gaussian noise (a bin of complex noise has exponentially distributed power, whose S2 / S1^2 is 2 / M), -1 for a steady tone (power does not vary)
and large for impulsive or intermittent signals (a bin that is mostly quiet and sometimes loud). Where a spectrum
shows a pulsed signal buried under steady ones, its kurtosis stands out. For noise the estimate scatters by about
2 / sqrt(M) (`noise_sigma`), which is what 'standing out' is measured against."""
import numpy as np


def spectral_kurtosis(s1: np.ndarray, s2: np.ndarray, m: int) -> np.ndarray:
    """SK of every bin from the sums of power (`s1`) and of its square (`s2`) over `m` independent frames"""
    if m < 4:
        raise ValueError("a spectral kurtosis needs at least four frames")
    s1 = np.asarray(s1, dtype=np.float64)
    ratio = np.asarray(s2, dtype=np.float64) / np.maximum(s1 * s1, 1e-300)
    return m / (m - 1) * ((m + 1) * ratio - 2)


def noise_sigma(m: int) -> float:
    """The standard deviation of the estimate for Gaussian noise over `m` frames"""
    return 2.0 / np.sqrt(max(m, 1))
