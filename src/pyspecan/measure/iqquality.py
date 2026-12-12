"""IQ quality of a receiver: DC offset, gain and phase imbalance, image rejection

Two ways. `blind` needs no test signal: noise (or any signal whose I and Q are uncorrelated and equally strong, which a
band of many signals is) has I and Q that are, when the receiver is perfect, equal in power and uncorrelated; any
difference is the receiver. `tone` measures a single tone: the image is the mirror of the tone about DC, LO leakage is
what sits at DC, both as dB below the tone."""
from dataclasses import dataclass

import numpy as np


@dataclass
class Quality:
    dc: complex                # mean of the block (full scale units)
    dc_dbfs: float             # its power
    gain_db: float             # Q power over I power, in dB (0 for a perfect receiver)
    phase_deg: float           # the skew of Q away from 90 degrees to I
    image_rejection_db: float  # what an imbalance this size gives, dB (large is good)
    tone_hz: float = float("nan")      # tone mode: the tone's frequency from the centre
    image_dbc: float = float("nan")    # tone mode: the image below the tone, dB
    leakage_dbc: float = float("nan")  # tone mode: DC (LO leakage) below the tone, dB


def rejection(gain_db: float, phase_deg: float) -> float:
    """Image rejection in dB of an amplitude imbalance (dB) and a phase imbalance (degrees): |K1|^2 / |K2|^2"""
    g, p = 10 ** (gain_db / 20), np.radians(phase_deg)
    num, den = 1 + 2 * g * np.cos(p) + g * g, 1 - 2 * g * np.cos(p) + g * g
    return float(10 * np.log10(num / max(den, 1e-30)))


def blind(x: np.ndarray) -> Quality:
    """DC offset, gain and phase imbalance from second order statistics of I and Q"""
    x = np.asarray(x, dtype=np.complex128)
    dc = complex(x.mean())
    y = x - dc
    i, q = y.real, y.imag
    pii, pqq, piq = float(np.mean(i * i)), float(np.mean(q * q)), float(np.mean(i * q))
    if not (pii > 0 and pqq > 0):
        return Quality(dc, -300.0, 0.0, 0.0, float("inf"))
    gain = 10 * np.log10(pqq / pii)
    phase = float(np.degrees(np.arcsin(np.clip(piq / np.sqrt(pii * pqq), -1, 1))))
    return Quality(dc, float(10 * np.log10(max(abs(dc) ** 2, 1e-30))), float(gain), phase, rejection(gain, phase))


def tone(x: np.ndarray, guard: int = 8, span: int = 2) -> Quality:
    """The same, and the image and LO leakage of the strongest tone, from a Hann windowed spectrum. The tone must be
    at least `guard` bins away from DC; the image and leakage are the power within `span` bins of their frequency"""
    x = np.asarray(x, dtype=np.complex128)
    n = len(x)
    base = blind(x)
    p = np.abs(np.fft.fft(x * np.hanning(n))) ** 2
    ctr = np.fft.fftshift(p)
    mid = n // 2
    off = np.arange(n) - mid
    k = int(np.argmax(np.where(np.abs(off) >= guard, ctr, 0)))
    f_bins = int(off[k])
    def band(c: int) -> float:
        c = c % n
        return float(sum(ctr[(mid + (c if c < n // 2 else c - n) + d) % n] for d in range(-span, span + 1)))
    peak = band(f_bins)
    if not peak > 0:
        return base
    base.tone_hz = f_bins * 1.0 # in bins: the plot scales by the sample rate
    base.image_dbc = float(10 * np.log10(max(band(-f_bins), 1e-30) / peak))
    base.leakage_dbc = float(10 * np.log10(max(band(0), 1e-30) / peak))
    return base
