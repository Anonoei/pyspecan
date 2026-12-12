"""Demodulating a signal to audio, block after block: AM, wide and narrow FM, upper and lower sideband

A `Demodulator` is stateful, so blocks join without clicks: the mixer's phase, the filter's tail, the decimation phase, the
FM discriminator's last sample and the resampler's position all carry over. It is for listening (a monitor), not for
measuring: levels are normalised by a slow gain control, and the filters are short.
"""
import numpy as np
from numpy.typing import NDArray

MODES = ("AM", "FM", "NFM", "USB", "LSB")
DEFAULT_BW = {"AM": 10e3, "FM": 180e3, "NFM": 12.5e3, "USB": 2.8e3, "LSB": 2.8e3}
DEVIATION = {"FM": 75e3, "NFM": 5e3}
AUDIO_RATE = 48_000

def lowpass(cutoff: float, rate: float, taps: int = 129) -> np.ndarray:
    """A windowed sinc low pass with `cutoff` Hz (-6 dB) at `rate`, unit gain at DC"""
    if not 0 < cutoff < rate / 2:
        raise ValueError(f"the cutoff {cutoff:g} Hz must be under half the rate {rate / 2:g} Hz")
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * cutoff / rate * n) * np.hamming(taps)
    return h / h.sum()

class Demodulator:
    def __init__(self, mode: str, fs: float, offset: float = 0.0, bw: float | None = None, audio_rate: int = AUDIO_RATE):
        mode = mode.upper()
        if mode not in MODES:
            raise ValueError(f"unknown mode {mode!r}, one of {', '.join(MODES)}")
        bw = bw or DEFAULT_BW[mode]
        if not 0 < bw < fs:
            raise ValueError(f"the bandwidth {bw:g} Hz must be over 0 and under the sample rate {fs:g} Hz")
        if abs(offset) + bw / 2 > fs / 2:
            raise ValueError(f"{offset:g} Hz offset with a {bw:g} Hz bandwidth is outside the {fs:g} Hz span")
        self.mode, self.fs, self.offset, self.bw, self.audio_rate = mode, float(fs), float(offset), float(bw), audio_rate
        # the rate after filtering: at least twice what the filter passes (and the audio, for the narrow modes)
        self.decim = max(1, int(fs // max(2.2 * bw if mode in ("FM", "NFM", "AM") else 2.2 * bw, 2.2 * audio_rate / 4)))
        self.rate = fs / self.decim
        side = {"USB": 1.0, "LSB": -1.0}.get(mode, 0.0)
        cut = bw / 2 if not side else bw / 2
        lp = lowpass(min(cut * 1.1, self.rate / 2 * 0.95), fs)
        n = np.arange(len(lp)) - (len(lp) - 1) / 2
        self.taps = lp * np.exp(2j * np.pi * side * (bw / 2) * n / fs) if side else lp.astype(complex)
        self.side = side
        self.phase = 0.0                      # mixer
        self.tail = np.zeros(len(self.taps) - 1, complex)
        self.skip = 0                         # decimation phase
        self.last = 1.0 + 0j                  # FM discriminator
        self.dc = 0.0                         # AM carrier level
        self.gain = 1.0                       # slow gain control
        self.pos = 0.0                        # resampler: fractional position into the filtered stream
        self.carry = np.zeros(1)              # its last sample
        self.lp_audio = lowpass(min(audio_rate / 2 * 0.9, self.rate / 2 * 0.9, 15e3), self.rate, 65)
        self.atail = np.zeros(len(self.lp_audio) - 1)

    def process(self, x: np.ndarray) -> np.ndarray:
        """Audio (float32, `audio_rate`, -1..1) for the next block of complex samples at `fs`"""
        x = np.asarray(x, dtype=np.complex64)
        if not len(x):
            return np.zeros(0, np.float32)
        step = -2 * np.pi * self.offset / self.fs
        n = np.arange(len(x))
        y = x * np.exp(1j * (self.phase + step * n)).astype(np.complex64)
        self.phase = float((self.phase + step * len(x)) % (2 * np.pi))
        buf = np.concatenate((self.tail, y))
        filt = np.convolve(buf, self.taps, mode="valid")  # len(x) samples
        self.tail = buf[len(buf) - len(self.tail):] if len(self.tail) else buf[:0]
        z = filt[self.skip::self.decim]
        self.skip = (self.skip - len(filt)) % self.decim
        if not len(z):
            return np.zeros(0, np.float32)
        a = self._demod(z)
        # audio band limit, then resample to the audio rate by linear interpolation
        buf = np.concatenate((self.atail, a))
        a = np.convolve(buf, self.lp_audio, mode="valid")
        self.atail = buf[len(buf) - len(self.atail):]
        a = np.concatenate((self.carry, a))
        ratio = self.rate / self.audio_rate
        idx = self.pos + np.arange(0, (len(a) - 1 - self.pos) / ratio) * ratio
        idx = idx[idx <= len(a) - 1]
        lo = np.floor(idx).astype(int)
        frac = idx - lo
        out = a[lo] * (1 - frac) + a[np.minimum(lo + 1, len(a) - 1)] * frac
        self.pos = (idx[-1] + ratio - (len(a) - 1)) if len(idx) else self.pos - (len(a) - 1)
        self.carry = a[-1:]
        return self._level(out).astype(np.float32)

    def _demod(self, z: NDArray[np.complexfloating]) -> np.ndarray:
        if self.mode == "AM":
            env = np.abs(z)
            self.dc = float(np.mean(env)) if self.dc == 0.0 else 0.995 * self.dc + 0.005 * float(np.mean(env))
            return env - self.dc
        if self.mode in ("FM", "NFM"):
            d = np.concatenate(([self.last], z))
            self.last = z[-1] if abs(z[-1]) > 0 else self.last
            return np.angle(d[1:] * np.conj(d[:-1])) * self.rate / (2 * np.pi * DEVIATION[self.mode])
        return z.real

    def _level(self, a: np.ndarray) -> np.ndarray:
        """A slow gain control that brings the loudest part towards 0.7 of full scale, rising slowly and falling fast"""
        if not len(a):
            return a
        peak = float(np.max(np.abs(a))) + 1e-12
        want = 0.7 / peak if self.mode not in ("FM", "NFM") else 1.0 # FM is already scaled by its deviation
        self.gain = want if want < self.gain else 0.98 * self.gain + 0.02 * want
        return np.clip(a * self.gain, -1.0, 1.0)
