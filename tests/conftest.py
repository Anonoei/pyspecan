import pathlib
import sys

TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "src"))
sys.path += [str(d) for d in sorted((TESTS / "unit").iterdir()) if d.is_dir()] # a test imports helpers from another area's


def pytest_configure(config):
    """With xdist (-n), keep the tests of an `xdist_group` together on one worker"""
    if getattr(config.option, "dist", "no") == "load":
        config.option.dist = "loadgroup"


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
        self.samples_b, self.gain_offset_b = None, None # one channel
    def get_fs(self):
        return float(self.fs)
    def get_cf(self):
        return 0.0
    def get_nfft(self): return self.nfft
    def get_overlap(self): return self.overlap
    def get_block(self): return self.samples
