from functools import lru_cache

import numpy as np


def sigma2fwhm(sigma):
    return sigma * np.sqrt(8 * np.log(2))

def fwhm2sigma(fwhm):
    return fwhm / np.sqrt(8 * np.log(2))

def _pad(rows: np.ndarray, k: int) -> np.ndarray:
    """(rows, n) mirrored k bins out at both ends, so a smoothing reads the trace's own level and slope past its edges
    (a constant or zero pad bends the ends toward it). A row shorter than k repeats its end values"""
    n = rows.shape[1]
    if k <= 0:
        return rows
    return np.pad(rows, ((0, 0), (k, k)), mode="reflect" if n > k else "edge")

def gaussian(y, sigma):
    """`y` smoothed by a gaussian of `sigma` bins (direct convolution: the reference for `vbw_rows`)"""
    x = np.arange(-int(sigma)*4, int(sigma)*4+1)
    kernel = np.exp(-(x) ** 2 / (2 * sigma ** 2))
    kernel = kernel[kernel > 0.0001]
    kernel = kernel / kernel.sum()
    k = (len(kernel) - 1) // 2
    return np.convolve(_pad(np.asarray(y, dtype=np.float64)[None, :], k)[0], kernel, mode="valid")

def vbw(psd, smooth):
    return gaussian(psd, fwhm2sigma(smooth))

@lru_cache(maxsize=16)
def _kernel(smooth: float) -> tuple[np.ndarray, int]:
    """The gaussian of a vbw (normalised, cut where it is below 1e-4) and the taps before its center"""
    sigma = fwhm2sigma(smooth)
    x = np.arange(-int(sigma)*4, int(sigma)*4+1)
    kernel = np.exp(-(x) ** 2 / (2 * sigma ** 2))
    kernel = kernel[kernel > 0.0001]
    kernel = kernel / kernel.sum()
    kernel.setflags(write=False)
    return kernel, int((len(kernel) - 1) / 2.)

@lru_cache(maxsize=16)
def _kernel_fft(smooth: float, size: int) -> np.ndarray:
    """The kernel's rfft at `size`, the same for every block of a trace"""
    out = np.fft.rfft(_kernel(smooth)[0], size)
    out.setflags(write=False)
    return out

def vbw_rows(psd, smooth):
    """`vbw` applied to every row of a (rows, n) array at once"""
    psd = np.asarray(psd, dtype=np.float64)
    if psd.ndim == 1:
        return vbw_rows(psd[None, :], smooth)[0]
    kernel, k = _kernel(float(smooth))
    rows, n = psd.shape
    ext = _pad(psd, k) # as far as the kernel reaches: no bin reads a pad or the fft's zeros
    size = 1 << int(np.ceil(np.log2(ext.shape[1] + len(kernel) - 1)))
    conv = np.fft.irfft(np.fft.rfft(ext, size, axis=1) * _kernel_fft(float(smooth), size), size, axis=1)
    return conv[:, 2*k:2*k + n]
