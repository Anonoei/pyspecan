"""Phase noise from the carrier's phase: the phase detector method, and its cross-correlation form on two receivers

The spectrum method (the Phase Noise plot's default) reads the noise beside a carrier from an FFT, so the window's skirt and the
receiver's noise set what it can see. These take the carrier down to baseband and read its **phase** against time, whose power
spectral density S_phi(f) [rad^2/Hz] gives the single sideband phase noise L(f) = S_phi(f) / 2 (small angles). The window's skirt
is no longer in it, and the resolution is that of the phase record, so close-in offsets are as close as the record is long.

What limits it is the receiver's own noise, which the carrier phase carries too: the floor is the carrier to noise ratio in the
band kept. With **two receivers** fed the same carrier their noises are independent and the oscillator's is shared, so the cross
spectrum of their two phases averages the receivers' noise away (as 1 / sqrt(averages)) and leaves the oscillator's; the real part is
the estimate, and it can come out negative in a bin where the oscillator's noise is under what is left of the receivers'.
"""
from dataclasses import dataclass

import numpy as np

from ..utils import fft


def baseband(x: np.ndarray, fs: float, carrier: float, span: float) -> tuple[np.ndarray, float]:
    """(z, rate): `x` with the carrier at `carrier` Hz (from the center) taken to zero and only +-`span`/2 around it kept (a brick
    wall in the frequency domain), at the rate that band needs (a little over `span`, so everything after is a fraction of the work),
    the ends dropped where the wall rings. The carrier is moved by whole bins of the transform, so it is left within half a bin
    (`fs` / len(x) / 2) of zero: the straight line `phase` removes is that, and the carrier's real frequency error"""
    x = np.asarray(x, dtype=np.complex64)
    n = len(x)
    if n < 64 or not 0 < span <= fs:
        raise ValueError("a baseband needs 64 samples and a span within the sample rate")
    spec = fft.fft(x)
    m = max(64, 2 * int(round(n * span / fs / 2)))
    k0 = int(round(carrier / fs * n))
    j = np.fft.fftfreq(m, 1 / m).astype(int) # the bins around the carrier, in the order an inverse transform takes them (0 first)
    z = fft.ifft(spec[(k0 + j) % n]) * (m / n)
    rate = fs * m / n
    edge = min(m // 4, int(4 * rate / span) + 1)   # about four reciprocal bandwidths: where the brick wall has rung out
    return z[edge:m - edge].astype(np.complex128), rate

def phase(z: np.ndarray) -> tuple[np.ndarray, int]:
    """(the unwrapped phase of `z` [rad] with its straight line removed, the number of jumps of more than 0.8 pi between
    samples): the line is the carrier's frequency error and its offset, not noise; a jump is a place the unwrapping may have
    slipped a cycle, which noise this strong makes a floor of its own"""
    d = np.angle(z[1:] * np.conj(z[:-1]))   # the step of the phase, wrapped: a carrier left turning slowly is not a jump
    slips = int(np.sum(np.abs(d) > 0.8 * np.pi))
    p = np.unwrap(np.angle(z))
    k = np.arange(len(p))
    a, b = np.polyfit(k, p, 1)
    return p - (a * k + b), slips

def _segments(a: np.ndarray, nfft: int, w: np.ndarray) -> np.ndarray:
    hop = nfft // 2
    starts = np.arange(0, len(a) - nfft + 1, hop)
    seg = a[starts[:, None] + np.arange(nfft)]
    seg = seg - seg.mean(axis=1, keepdims=True)
    return fft.rfft(seg * w, axis=1)

@dataclass
class Density:
    freq: np.ndarray     # Hz, from df up (not zero)
    s: np.ndarray        # rad^2/Hz: the phase's one sided density (cross: its real part)
    segments: int        # how many were averaged
    df: float

    @property
    def L(self) -> np.ndarray:
        """single sideband phase noise, linear (1/Hz), L = S / 2: negative where a cross spectrum fell under zero"""
        return self.s / 2

def density(a: np.ndarray, fs: float, nfft: int, b: np.ndarray | None = None) -> Density:
    """The phase's Welch density from segments of `nfft` samples (Hann, half overlap); with `b` (another receiver's phase of the
    same carrier, as long as `a`) the real part of the cross density, which is the share of it both phases have"""
    n = min(len(a), len(b)) if b is not None else len(a)
    if n < nfft or nfft < 16:
        raise ValueError(f"{n} samples of phase are fewer than a segment of {nfft}")
    w = np.hanning(nfft)
    xa = _segments(np.asarray(a[:n], dtype=np.float64), nfft, w)
    xb = xa if b is None else _segments(np.asarray(b[:n], dtype=np.float64), nfft, w)
    s = np.mean(np.conj(xa) * xb, axis=0).real * 2 / (fs * float(np.sum(w * w)))
    return Density(np.arange(1, nfft // 2 + 1) * fs / nfft, s[1:], len(xa), fs / nfft)

def floor(cnr_db: float, bandwidth: float) -> float:
    """The phase noise [dBc/Hz] a receiver's own white noise puts under a single receiver's measurement, from the carrier to noise
    ratio `cnr_db` measured in `bandwidth` Hz: half of the noise density over the carrier's power, L = N0 / (2 Pc)"""
    return -cnr_db - 10 * np.log10(bandwidth) - 10 * np.log10(2)
