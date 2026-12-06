"""Frequency stability of a carrier: its phase through a block, the frequency it implies and the Allan deviation"""
from dataclasses import dataclass

import numpy as np


@dataclass
class Stability:
    carrier_hz: float       # the carrier's frequency from the block's center (the mean over the block)
    rate: float             # sample rate of the series below [Hz]
    time: np.ndarray        # seconds
    freq: np.ndarray        # the frequency about the carrier's mean at each time [Hz]
    drift: float            # a straight line through the frequency: Hz per second
    tau: np.ndarray         # averaging times of the Allan deviation [s]
    adev: np.ndarray        # the (overlapping) Allan deviation at each tau, a fraction of the carrier's frequency

def strongest(x: np.ndarray, fs: float) -> float:
    """The frequency of the strongest tone of `x` from its center [Hz], refined between bins"""
    n = len(x)
    p = np.abs(np.fft.fft(x * np.hanning(n))) ** 2
    k = int(np.argmax(p))
    a, b, c = p[(k - 1) % n], p[k], p[(k + 1) % n]
    d = a - 2 * b + c
    f = (k + (0.5 * (a - c) / d if d != 0 else 0.0)) * fs / n
    return float(f - fs if f > fs / 2 else f)

def allan(phase_s: np.ndarray, tau0: float, octaves: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """(tau, overlapping Allan deviation) of time-error data `phase_s` [s] taken every `tau0` seconds, at tau = m * tau0 for
    m a power of two (or every m up to a third of the record) while at least two differences remain"""
    x = np.asarray(phase_s, dtype=np.float64)
    n = len(x)
    ms = []
    m = 1
    while n - 2 * m >= 2 and m <= n // 3:
        ms.append(m)
        m = m * 2 if octaves else m + 1
    taus, devs = [], []
    for m in ms:
        d = x[2 * m:] - 2 * x[m:-m] + x[:-2 * m]
        taus.append(m * tau0)
        devs.append(np.sqrt(np.mean(d * d) / (2.0 * (m * tau0) ** 2)))
    return np.asarray(taus), np.asarray(devs)

def analyze(x: np.ndarray, fs: float, bw: float, carrier_abs_hz: float, carrier: float | None = None) -> Stability:
    """The stability of the carrier at `carrier` (Hz from the center, the strongest tone when None) in `x`, seen through a filter
    `bw` wide around it. `carrier_abs_hz` is the carrier's frequency at the radio's tuning plus that offset: the Allan deviation
    is a fraction of it, so it is what turns phase into time"""
    x = np.asarray(x, dtype=np.complex128)
    n = len(x)
    if n < 256:
        raise ValueError("too few samples: stability needs a long block (raise the sweep time)")
    if not 0 < bw <= fs:
        raise ValueError(f"the bandwidth must be over 0 and at most the sample rate {fs:g} Hz")
    f0 = strongest(x, fs) if carrier is None else float(carrier)
    y = x * np.exp(-2j * np.pi * f0 * np.arange(n) / fs)
    spec = np.fft.fft(y)
    spec[np.abs(np.fft.fftfreq(n, 1 / fs)) > bw / 2] = 0.0
    dec = max(1, int(fs // bw))
    y = np.fft.ifft(spec)[::dec]
    rate = fs / dec
    cut = max(8, len(y) // 50)
    y = y[cut:len(y) - cut]
    if np.mean(np.abs(y)) <= 1e-12:
        raise ValueError("no carrier inside the bandwidth")
    t = np.arange(len(y)) / rate
    phase = np.unwrap(np.angle(y))
    slope, icpt = np.polyfit(t, phase, 1) # the carrier's offset from the tuned one, rad/s
    freq = np.gradient(phase, t) / (2 * np.pi)
    mean = float(np.mean(freq))
    drift = float(np.polyfit(t, freq, 1)[0])
    carrier_hz = f0 + mean
    full = max(abs(carrier_abs_hz) + mean, 1.0)
    tau, adev = allan(phase / (2 * np.pi * full), 1.0 / rate)
    return Stability(carrier_hz=carrier_hz, rate=rate, time=t, freq=freq - mean, drift=drift, tau=tau, adev=adev)
