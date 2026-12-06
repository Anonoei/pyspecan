"""Zero span: the level at one frequency against time, through a resolution bandwidth filter

The block is mixed down by the offset of the frequency from the center, filtered with a Gaussian of the resolution
bandwidth (the -3 dB width of its power response, as an analyzer's Gaussian filter is), and its power is the level. A
tone at the frequency reads its true level: the filter has unity gain at 0 Hz. The filter's edges ring out over its
length, so that much of each end of the block is dropped."""
import numpy as np

SIGMAS = 4.0                # the filter reaches this many time-domain standard deviations each side
ENBW_PER_RBW = float(np.sqrt(np.pi / (4.0 * np.log(2.0))))  # a Gaussian's noise bandwidth over its -3 dB width, 1.064

def sigma_t(rbw: float) -> float:
    """The time-domain standard deviation [s] of the Gaussian filter with `rbw` Hz at -3 dB (power)"""
    if not rbw > 0:
        raise ValueError("the RBW is above 0 Hz")
    return 1.0 / (2.0 * np.pi * rbw / (2.0 * np.sqrt(np.log(2.0))))

def taps(fs: float, rbw: float) -> np.ndarray:
    """The Gaussian filter's samples at rate `fs`, unity gain at 0 Hz"""
    half = max(1, int(np.ceil(SIGMAS * sigma_t(rbw) * fs)))
    t = np.arange(-half, half + 1) / fs
    h = np.exp(-0.5 * (t / sigma_t(rbw)) ** 2)
    return h / h.sum()

def enbw(rbw: float) -> float:
    """The noise bandwidth [Hz] of the Gaussian filter: what a density unit divides the power by"""
    return rbw * ENBW_PER_RBW

def _fftconvolve(x: np.ndarray, h: np.ndarray) -> np.ndarray:
    n = len(x) + len(h) - 1
    size = 1 << max(n - 1, 1).bit_length()
    return np.fft.ifft(np.fft.fft(x, size) * np.fft.fft(h, size))[:n]

def detect(x: np.ndarray, fs: float, offset: float, rbw: float) -> np.ndarray:
    """The power in dBFS (a full scale tone at `offset` Hz from the block's center reads 0) of each sample of `x` through
    the filter, without the `len(taps) - 1` samples at the ends the filter had not settled over. Empty when the block
    is not longer than the filter"""
    h = taps(fs, rbw)
    if len(x) <= len(h):
        return np.empty(0)
    mixed = np.asarray(x, dtype=np.complex128) * np.exp(-2j * np.pi * offset / fs * np.arange(len(x)))
    y = _fftconvolve(mixed, h)
    keep = y[len(h) - 1:len(x)] # fully overlapped: the settled samples
    return 10.0 * np.log10(np.maximum(np.abs(keep) ** 2, 1e-30))
