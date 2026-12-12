"""Lock-in: the part of a block that is at a reference frequency, with the rest averaged away

The block is mixed with the reference (a complex oscillator at `ref` Hz from the center), and the product averaged over the
time constant: a boxcar of that length, so a signal `f` away from the reference is cut by sinc(f * tc) and the noise
bandwidth is 1 / (2 * tc). In phase (X), quadrature (Y), magnitude (R) and phase (theta) are the usual outputs of the
instrument. The reference here is the one given: a signal that wanders from it by more than 1 / tc is lost, as it is in a
lock-in with a fixed reference.
"""
from dataclasses import dataclass

import numpy as np


@dataclass
class LockIn:
    time: np.ndarray    # seconds from the start of the block, one per output sample
    x: np.ndarray       # in phase with the reference
    y: np.ndarray       # in quadrature
    r: np.ndarray       # magnitude, sqrt(x^2 + y^2) (the amplitude of the tone, for a complex block)
    theta: np.ndarray   # phase [degrees]
    enbw: float         # the noise bandwidth of the averaging [Hz]
    taps: int           # samples averaged

def lockin(x: np.ndarray, fs: float, ref: float, tc: float, phase: float = 0.0) -> LockIn:
    """Lock-in detection of `x` at `ref` Hz from the center with a time constant `tc` [s] and a reference phase `phase`
    [degrees]; the output starts once a full time constant is in the block"""
    x = np.asarray(x, dtype=np.complex128)
    if not 0 < tc:
        raise ValueError("the time constant is above 0")
    m = int(round(tc * fs))
    if m < 1:
        raise ValueError(f"a time constant of {tc:g} s is under one sample at {fs:g} Hz")
    if len(x) < m:
        raise ValueError(f"the block is shorter than the time constant of {tc:g} s: raise the sweep time (-st) or lower it")
    t = np.arange(len(x)) / fs
    z = x * np.exp(-1j * (2 * np.pi * ref * t + np.deg2rad(phase)))
    c = np.concatenate(([0.0], np.cumsum(z)))
    avg = (c[m:] - c[:-m]) / m
    return LockIn(t[m - 1:], avg.real, avg.imag, np.abs(avg), np.degrees(np.angle(avg)), 1.0 / (2.0 * tc), m)
