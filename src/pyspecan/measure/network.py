"""Network measurements from a known stimulus and what came back: transfer function, delay, one-port calibration and time domain

A vector network analyzer sends a known signal through a device and compares what returns with what was sent. These are the
calculations for that, on samples: they need a transmitter and a receiver whose clocks agree (one radio, or two sharing a
reference), which is the hardware's part. Given the stimulus `tx` and the received `rx`:

- `chirp` makes a stimulus that covers a band evenly (a swept tone in one block, flat in power),
- `delay` finds how late `rx` is, to a fraction of a sample, so the transmit to receive latency of a radio is measured and not guessed,
- `transfer` is H(f) = Sxy / Sxx with its coherence: how much of what was received is the stimulus (1) and not noise (0),
- `calibrate` corrects a one-port (reflection) measurement with its short, open and load,
- `time_domain` turns H(f) into an impulse response against distance, so a reflection is a peak at the length of cable
  that made it (a time domain reflectometer's trace, from a frequency sweep: the way a VNA's does).
"""
from dataclasses import dataclass

import numpy as np

from ..utils import fft
from . import peaks

C = 299_792_458.0   # m/s


def chirp(n: int, f0: float, f1: float, fs: float, taper: float = 0.05) -> np.ndarray:
    """A linear sweep from `f0` to `f1` Hz (from the center) over `n` samples at `fs`, complex with unit amplitude and a raised
    cosine taper on `taper` of each end, so it does not start and stop with a click"""
    if n < 16 or fs <= 0 or abs(f0) > fs / 2 or abs(f1) > fs / 2:
        raise ValueError("a chirp needs at least 16 samples and frequencies inside +-fs/2")
    t = np.arange(n) / fs
    k = (f1 - f0) / (n / fs)
    x = np.exp(2j * np.pi * (f0 * t + 0.5 * k * t * t))
    m = int(n * taper)
    if m:
        ramp = 0.5 - 0.5 * np.cos(np.pi * (np.arange(m) + 0.5) / m)
        x[:m] *= ramp
        x[n - m:] *= ramp[::-1]
    return x.astype(np.complex64)

def delay(tx: np.ndarray, rx: np.ndarray, fs: float) -> tuple[float, float]:
    """(seconds, peak) rx is late by, from the peak of their cross correlation refined to a fraction of a sample (a parabola
    through the three points around it); `peak` is how much of the signals' energy it holds (0 to 1), a poor one meaning no
    delay was found. A negative delay says rx started before tx did"""
    tx, rx = np.asarray(tx, dtype=np.complex128), np.asarray(rx, dtype=np.complex128)
    n = len(tx) + len(rx)
    size = 1 << int(np.ceil(np.log2(n)))
    r = fft.ifft(fft.fft(rx, size) * np.conj(fft.fft(tx, size)))
    mag = np.abs(r)
    k = int(np.argmax(mag))
    lag, b = peaks.interp(mag, k, circular=True)[0], mag[k]
    if lag > size / 2:
        lag -= size
    peak = float(b / (np.linalg.norm(tx) * np.linalg.norm(rx) + 1e-30))
    return float(lag / fs), peak

@dataclass
class Transfer:
    freq: np.ndarray        # Hz from the center, rising
    h: np.ndarray           # complex response
    coherence: np.ndarray   # 0 to 1 at each frequency

    @property
    def magnitude_db(self) -> np.ndarray:
        return 20 * np.log10(np.maximum(np.abs(self.h), 1e-12))

    @property
    def phase(self) -> np.ndarray:
        return np.unwrap(np.angle(self.h))

    def group_delay(self) -> np.ndarray:
        """-d(phase)/d(2 pi f) [s] at each frequency"""
        return -np.gradient(self.phase, 2 * np.pi * self.freq)

def transfer(tx: np.ndarray, rx: np.ndarray, fs: float, nfft: int = 1024) -> Transfer:
    """The response of what is between `tx` and `rx` (aligned: apply `delay` first), from Welch averaged cross and power spectra
    of segments of `nfft` samples at half overlap: H = Sxy / Sxx. Coherence is |Sxy|^2 / (Sxx Syy): near 1 where the stimulus
    carries the measurement, low where it does not (outside the band swept, or in noise)"""
    tx, rx = np.asarray(tx, dtype=np.complex128), np.asarray(rx, dtype=np.complex128)
    n = min(len(tx), len(rx))
    if n < nfft:
        raise ValueError(f"{n} samples are fewer than the {nfft} point segments")
    # silence at both ends, so the first and last samples weigh as much as the others and no tail is left out: a chirp's
    # band edges are at its ends
    tx, rx = np.pad(tx[:n], nfft), np.pad(rx[:n], nfft)
    w = np.hanning(nfft)
    starts = np.arange(0, len(tx) - nfft + 1, nfft // 2)
    X = fft.fft(tx[starts[:, None] + np.arange(nfft)] * w, axis=1)
    Y = fft.fft(rx[starts[:, None] + np.arange(nfft)] * w, axis=1)
    sxx, syy, sxy = np.mean(np.abs(X) ** 2, axis=0), np.mean(np.abs(Y) ** 2, axis=0), np.mean(np.conj(X) * Y, axis=0)
    h = sxy / np.maximum(sxx, 1e-30)
    coh = np.abs(sxy) ** 2 / np.maximum(sxx * syy, 1e-60)
    f = np.fft.fftshift(np.fft.fftfreq(nfft, 1 / fs))
    return Transfer(f, np.fft.fftshift(h), np.clip(np.fft.fftshift(coh), 0.0, 1.0))

def calibrate(measured: np.ndarray, short: np.ndarray, open_: np.ndarray, load: np.ndarray) -> np.ndarray:
    """The reflection coefficient of a device from its raw `measured` response and the raw responses of a short, an open and a
    load (a matched termination) at the same plane and frequencies: the one-port error model (directivity, source match,
    reflection tracking), solved from the three standards, which are taken as ideal (-1, +1, 0). A device whose raw response is
    one of the three comes out as it: -1, 1 or 0"""
    m, s, o, l = (np.asarray(a, dtype=np.complex128) for a in (measured, short, open_, load))
    # raw = e00 + e01e10 * G / (1 - e11 * G): the load gives e00, the short and the open the other two
    e00 = l
    a, b = s - e00, o - e00             # = t * (-1) / (1 + e11) and t * 1 / (1 - e11), t = e01e10
    # solve: a (1 + e11) = -t ; b (1 - e11) = t  ->  a + a e11 = -b + b e11  ->  e11 = (a + b) / (b - a)
    e11 = (a + b) / (b - a)
    t = b * (1 - e11)
    d = m - e00
    return d / (t + e11 * d)

@dataclass
class TimeDomain:
    distance: np.ndarray    # m along the line (one way: the round trip halved)
    impulse: np.ndarray     # the reflection coefficient against distance
    resolution: float       # m: the finest two reflections are told apart at

WINDOWS = {"hann": np.hanning, "hamming": np.hamming, "blackman": np.blackman, "none": np.ones}

def time_domain(freq: np.ndarray, gamma: np.ndarray, velocity_factor: float = 0.66, zeros: int = 4, window: str = "hann") -> TimeDomain:
    """The impulse response of the reflection coefficient `gamma` measured at `freq` (evenly spaced, from the center,
    covering a band of width B): the inverse FFT with a Hann window against the band (its edges would ring) and `zeros` times
    the points (padding, to draw the peaks smoothly). A reflection at distance d returns after 2 d / (vf c); a band B resolves
    vf c / (2 B)"""
    f = np.asarray(freq, dtype=np.float64)
    g = np.asarray(gamma, dtype=np.complex128)
    if len(f) < 8 or len(f) != len(g):
        raise ValueError("a time domain needs at least eight frequency points, as many reflections as frequencies")
    df = float(np.mean(np.diff(f)))
    if not df > 0:
        raise ValueError("the frequencies rise")
    n = len(f) * max(1, zeros)
    w = WINDOWS[window](len(g))
    gw = g * w
    spec = np.zeros(n, dtype=np.complex128)
    spec[:len(g)] = gw
    # the band sits at f[0]..f[-1]: a phase ramp puts its first point at frequency zero of the baseband response
    h = fft.ifft(spec) * n / np.sum(w)
    t = np.arange(n) / (n * df)
    dist = t * velocity_factor * C / 2.0
    keep = n // 2
    return TimeDomain(dist[:keep], h[:keep], velocity_factor * C / (2.0 * len(f) * df))

def gate(freq: np.ndarray, gamma: np.ndarray, velocity_factor: float, start: float, stop: float, window: str = "hann", zeros: int = 16) -> np.ndarray:
    """`gamma` with only the reflections from `start` to `stop` metres kept: its time domain (as `time_domain`), everything outside
    the gate set to zero with a short taper at the edges, and back to the frequencies. What is left is the response of
    what is in the gate, with its own band's window taken out again. The window is kept off zero at the band's edges (a
    Hann becomes a Hamming), since dividing by nothing would blow the edges up: they are still the least accurate"""
    f = np.asarray(freq, dtype=np.float64)
    g = np.asarray(gamma, dtype=np.complex128)
    if not stop > start >= 0:
        raise ValueError("the gate runs from a distance to a farther one")
    df = float(np.mean(np.diff(f)))
    n = len(f) * zeros
    w = 0.08 + 0.92 * WINDOWS[window](len(g))
    spec = np.zeros(n, dtype=np.complex128)
    spec[:len(g)] = g * w
    h = fft.ifft(spec)
    dist = np.arange(n) / (n * df) * velocity_factor * C / 2.0
    total = velocity_factor * C / (2.0 * df)
    dist[n // 2:] -= total # past half the time wraps: distances before zero
    taper = max(1e-9, 0.1 * (stop - start))
    # a pulse at distance zero has half of itself before zero: a gate from zero keeps that half too
    low = start if start > 0 else -8 * velocity_factor * C / (2.0 * len(f) * df)
    mask = np.clip((dist - low) / taper + 1, 0, 1) * np.clip((stop - dist) / taper + 1, 0, 1)
    return fft.fft(h * mask)[:len(g)] / w

def reflections(td: TimeDomain, threshold: float = 0.1) -> list[tuple[float, float]]:
    """(distance m, magnitude) of every local peak of |impulse| above `threshold`, nearest first"""
    m = np.abs(td.impulse)
    idx = [i for i in range(len(m) - 1) if m[i] >= threshold and (i == 0 or m[i] >= m[i - 1]) and m[i] > m[i + 1]]
    return [(float(td.distance[i]), float(m[i])) for i in idx]

def impedance(gamma: np.ndarray, z0: float = 50.0) -> np.ndarray:
    """The impedance [ohm] a reflection coefficient `gamma` is of, in a line of `z0`: z0 (1 + gamma) / (1 - gamma)"""
    g = np.asarray(gamma, dtype=np.complex128)
    return z0 * (1 + g) / np.where(g == 1, np.nan, 1 - g)

def smith_grid(points: int = 181) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """The curves of a Smith chart as (name, re, im) of the reflection coefficient: the unit circle, the real axis, the circles
    of constant resistance (0.2, 0.5, 1, 2, 5 times the line's) and the arcs of constant reactance (+-0.2, 0.5, 1, 2, 5) inside it"""
    th = np.linspace(0, 2 * np.pi, points)
    out = [("unit", np.cos(th), np.sin(th)), ("real", np.array([-1.0, 1.0]), np.zeros(2))]
    for r in (0.2, 0.5, 1.0, 2.0, 5.0):   # |g - r/(1+r)| = 1/(1+r)
        out.append((f"r{r:g}", r / (1 + r) + np.cos(th) / (1 + r), np.sin(th) / (1 + r)))
    for x in (0.2, 0.5, 1.0, 2.0, 5.0):   # |g - (1 + j/x)| = 1/x, kept inside the unit circle
        for sign in (1, -1):
            re, im = 1 + np.cos(th) / x, sign / x + np.sin(th) / x
            keep = re ** 2 + im ** 2 <= 1 + 1e-9
            if keep.any():
                out.append((f"x{sign * x:+g}", np.where(keep, re, np.nan), np.where(keep, im, np.nan)))
    return out
