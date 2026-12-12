"""Bearing of a signal from two antennas: the phase between two receivers' spectra, scanned over angles

Two receivers on one clock and one local oscillator (two channels of a radio, or two radios on a shared reference) hear a plane wave
from `angle` degrees off broadside with the second `spacing * sin(angle) / c` seconds after the first. At the frequency `f` that is
a phase `2 pi f spacing sin(angle) / c` between them, which `pattern` scans: for each angle the cross spectrum of the two channels
is turned back by the phase that angle would give at each bin and summed (a delay-and-sum beamformer, Bartlett's), so it is largest
at the angle the signal comes from. Unlike `crossdelay`, which finds the delay of the envelope (a sample is metres), this uses the
carrier's phase, so a short baseline gives a bearing.

What limits it: the receivers' own phase offset (`phase_offset`, measured once from a signal at a known bearing: `calibrate`); a
spacing over half a wavelength, where more than one angle gives the same phase (`ambiguous`); and a signal that is not alone on its
frequency (two signals make one wide peak between them). Two antennas can not tell a signal in front from one behind: the bearing is
from -90 to 90 degrees about the line at right angles to the baseline."""
from dataclasses import dataclass

import numpy as np

C = 299_792_458.0


@dataclass
class Cross:
    """The averaged spectra of two channels: their powers and their cross spectrum `s12 = mean(conj(a) * b)` at each bin, and the
    absolute frequency of each bin"""
    s11: np.ndarray
    s22: np.ndarray
    s12: np.ndarray
    freqs: np.ndarray

    def select(self, mask: np.ndarray) -> "Cross":
        return Cross(self.s11[mask], self.s22[mask], self.s12[mask], self.freqs[mask])

    def coherence(self) -> float:
        """How much of what the channels hear is common to both, 0 to 1 (power weighted): 1 for one signal heard cleanly by both,
        near 0 for noise that is each receiver's own"""
        tot = float(np.sum(np.sqrt(self.s11 * self.s22)))
        return 0.0 if tot <= 0 else float(np.clip(np.sum(np.abs(self.s12)) / tot, 0.0, 1.0))


def cross_spectrum(a: np.ndarray, b: np.ndarray, freqs: np.ndarray) -> Cross:
    """`a`, `b`: (frames, bins) complex spectra of the two channels, centered, at the absolute frequencies `freqs`"""
    a, b = np.atleast_2d(a), np.atleast_2d(b)
    if a.shape != b.shape:
        raise ValueError("the channels' spectra are of different sizes")
    return Cross(np.mean(np.abs(a) ** 2, axis=0), np.mean(np.abs(b) ** 2, axis=0), np.mean(np.conj(a) * b, axis=0), np.asarray(freqs, float))

def in_signal(c: Cross, snr_db: float) -> np.ndarray:
    """The bins that stand `snr_db` over the floor (the median of the channels' powers): where there is something to take a phase of"""
    p = c.s11 + c.s22
    return p >= np.median(p) * 10 ** (snr_db / 10)

def pattern(c: Cross, spacing: float, angles: np.ndarray, phase_offset: float = 0.0) -> np.ndarray:
    """The power (linear, summed over the bins of `c`) the delay-and-sum beamformer gets at each of `angles` (degrees off
    broadside), for antennas `spacing` metres apart. `phase_offset` (radians) is the second receiver's own phase ahead of the first's"""
    if spacing <= 0:
        raise ValueError("the antenna spacing is over 0")
    th = np.radians(np.asarray(angles, float))
    k = 2 * np.pi * spacing / C
    out = np.empty(len(th))
    s12 = c.s12 * np.exp(-1j * phase_offset)
    base = float(np.sum(c.s11 + c.s22))
    for i, t in enumerate(th):
        out[i] = base + 2 * float(np.sum(np.real(s12 * np.exp(1j * k * c.freqs * np.sin(t)))))
    return np.maximum(out, 0.0)

def peak(angles: np.ndarray, power: np.ndarray) -> tuple[float, float]:
    """(the angle of the strongest point refined by a parabola, the pattern's -3 dB width in degrees): the width is how finely two
    antennas can tell bearings apart, at best"""
    p = np.asarray(power, float)
    angles = np.asarray(angles, float)
    i = int(np.argmax(p))
    ang = float(angles[i])
    if 0 < i < len(p) - 1:
        a, b, d = p[i - 1], p[i], p[i + 1]
        den = a - 2 * b + d
        if den != 0:
            ang += 0.5 * (a - d) / den * float(angles[1] - angles[0])
    half = p[i] / 2.0
    lo = i
    while lo > 0 and p[lo - 1] >= half:
        lo -= 1
    hi = i
    while hi < len(p) - 1 and p[hi + 1] >= half:
        hi += 1
    width = float(angles[hi] - angles[lo]) + float(angles[1] - angles[0])
    return ang, width

def calibrate(c: Cross, spacing: float, angle: float) -> float:
    """The `phase_offset` (radians) that puts the strongest bearing at `angle`: for a signal known to come from there"""
    k = 2 * np.pi * spacing / C
    return float(np.angle(np.sum(c.s12 * np.exp(1j * k * c.freqs * np.sin(np.radians(angle))))))

def ambiguous(freq: float, spacing: float) -> bool:
    """Whether a spacing over half a wavelength at `freq` gives the same phase at more than one angle in -90 to 90"""
    return spacing > C / freq / 2 * (1 + 1e-9)
