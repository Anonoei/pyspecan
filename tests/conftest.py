import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "src"))


def with_band(x, fs, f0, bw, level=0.5, seed=1):
    """`x` plus noise `bw` wide at `f0` (rpps' finder takes a bare tone for a spur, not a signal: a band is what it boxes)"""
    import numpy as np
    n = len(x)
    rng = np.random.default_rng(seed)
    z = np.fft.fft(rng.standard_normal(n) + 1j * rng.standard_normal(n))
    z[np.abs(np.fft.fftfreq(n, 1 / fs)) > bw / 2] = 0
    z = np.fft.ifft(z)
    return x + level * z / np.sqrt(np.mean(np.abs(z) ** 2)) * np.exp(2j * np.pi * f0 * np.arange(n) / fs)


class FakeModel:
    """The parts of Model plots read: a rate, an FFT size, an overlap and the block the test puts in `samples`"""
    def __init__(self, fs=1000.0, nfft=64, overlap=0.5):
        import numpy as np
        self.fs, self.nfft, self.overlap = fs, nfft, overlap
        self.samples = np.zeros(0, dtype=np.complex64)
    def get_fs(self):
        from pyspecan.obj import Frequency
        return Frequency.get(self.fs)
    def get_cf(self):
        from pyspecan.obj import Frequency
        return Frequency.get(0)
    def get_nfft(self): return self.nfft
    def get_overlap(self): return self.overlap
    def get_block(self): return self.samples
