"""Frequency counter: the frequency of the strongest tone of a block, and how well that is known

The estimate has two steps: the peak of a windowed FFT (refined between bins), then the phase advance of the tone filtered
out of the block (the slope of a line through it), which is close to the best a block of that length and signal to noise ratio can do.
`sigma` is that limit (the Cramer-Rao bound for a complex tone in white noise), the statistical part of the uncertainty. The
rest is the radio's reference clock, which a block of samples can't see: `absolute` adds it, given in ppm.
"""
from dataclasses import dataclass

import numpy as np


@dataclass
class Count:
    freq: float         # the tone's frequency from the block's center [Hz]
    sigma: float        # its standard deviation from noise alone [Hz]
    snr_db: float       # the tone's power over the noise power in the whole sample rate
    resolution: float   # the width of an FFT bin of the block [Hz]: the finest two tones are told apart at

def count(x: np.ndarray, fs: float, lo: float | None = None, hi: float | None = None) -> Count:
    """The strongest tone of `x` (between `lo` and `hi` Hz from the center, anywhere by default)"""
    x = np.asarray(x, dtype=np.complex128)
    n = len(x)
    if n < 64:
        raise ValueError("too few samples for a frequency count: raise the sweep time (-st)")
    freqs = np.fft.fftfreq(n, 1 / fs)
    p = np.abs(np.fft.fft(x * np.hanning(n))) ** 2
    keep = np.ones(n, dtype=bool)
    if lo is not None:
        keep &= freqs >= lo
    if hi is not None:
        keep &= freqs <= hi
    if not keep.any():
        raise ValueError("the search range holds no frequency of the block")
    k = int(np.argmax(np.where(keep, p, -1.0)))
    f0 = strongest_near(p, k, fs)
    # the tone alone: a smooth window of bins around the peak (a brick wall rings at the block's ends), back to baseband,
    # the ends cut where that filter has not settled, then the slope of its phase (a least squares line, the estimator that reaches the bound at a useful SNR)
    width = 16
    off = np.arange(-4 * width, 4 * width + 1)
    mask = np.zeros(n)
    mask[(k + off) % n] = np.exp(-0.5 * (off / width) ** 2)
    y = np.fft.ifft(np.fft.fft(x) * mask)
    y = y * np.exp(-2j * np.pi * f0 * np.arange(n) / fs)
    cut = min(n // 4, int(2 * n / width))
    y = y[cut:n - cut]
    m = len(y)
    ph = np.unwrap(np.angle(y))   # the tone is within a fraction of a bin of f0, so its phase is nearly a straight line
    i = np.arange(m) - (m - 1) / 2
    delta = float(np.dot(i, ph - ph.mean()) / np.dot(i, i)) * fs / (2 * np.pi)
    f = f0 + float(delta)
    # signal to noise: the peak's lobe against the median bin (an exponential: median = ln 2 times the mean)
    noise_bin = float(np.median(p)) / np.log(2)
    lobe = np.arange(k - 2, k + 3) % n
    signal = max(float(p[lobe].sum()) - 5 * noise_bin, 1e-30)
    snr = signal / (noise_bin * n) if noise_bin > 0 else float("inf")
    sigma = fs / (2 * np.pi) * np.sqrt(6.0 / (snr * m * (m * m - 1))) if np.isfinite(snr) else 0.0
    f = float(f - fs if f > fs / 2 else f)
    return Count(f, float(sigma), float(10 * np.log10(snr)) if np.isfinite(snr) else float("inf"), fs / n)

def strongest_near(p: np.ndarray, k: int, fs: float) -> float:
    """The frequency of bin `k` of the power spectrum `p`, refined between it and its neighbours [Hz, wrapped to +-fs/2]"""
    n = len(p)
    a, b, c = np.log(p[(k - 1) % n] + 1e-300), np.log(p[k] + 1e-300), np.log(p[(k + 1) % n] + 1e-300)
    d = a - 2 * b + c
    f = (k + (0.5 * (a - c) / d if d != 0 else 0.0)) * fs / n
    return float(f - fs if f > fs / 2 else f)

def absolute(sigma: float, freq_hz: float, ppm: float | None) -> float | None:
    """The standard uncertainty of a frequency of `freq_hz` (the radio's tuning plus the offset) [Hz]: the statistical
    `sigma` and the reference clock's `ppm` (its accuracy, as one standard deviation) added in quadrature; None when the
    reference's accuracy is not known, since a number without it would claim more than the block can show"""
    if ppm is None:
        return None
    return float(np.hypot(sigma, abs(freq_hz) * ppm * 1e-6))

__all__ = ["Count", "count", "absolute", "strongest_near"]
