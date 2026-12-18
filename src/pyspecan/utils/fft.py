"""The windowed, centered FFT of frames: the one place pyspecan transforms them

Every spectrum plot does the same thing: take frames of a block, multiply by a window, transform, put DC in the middle. They
call `spectra` (frames already cut), `blocks` (frames at a fixed hop through a one dimensional block), `framed` (frames at
given starts), or `block_power` / `mean_power` when the magnitude is all they need. The work is pysdrlib's (`pysdrlib.fft`:
plans kept, batches, threads, a framed transform that reads the frames where they lie, numpy's own where it has no kernel).
Nothing else in pyspecan calls an FFT on frames.

`fft`, `ifft` and `rfft` are the single transforms (a whole block, a convolution), numpy's arguments: the same kernels, several
times numpy's speed at the sizes they take.
"""
import numpy as np
from pysdrlib import fft as _fft

fft, ifft, rfft = _fft.fft, _fft.ifft, _fft.rfft


def _complex(x) -> np.ndarray:
    """A block as pysdrlib's framed transform takes it: contiguous complex, in the precision it came in"""
    x = np.asarray(x)
    if not np.iscomplexobj(x):
        x = x.astype(np.complex64 if x.dtype == np.float32 else np.complex128)
    return np.ascontiguousarray(x)

def _window(window, x: np.ndarray):
    """A window in the precision of the samples, contiguous so it is not converted on each call (None stays None)"""
    return None if window is None else np.ascontiguousarray(window, dtype=x.real.dtype)

def spectra(frames: np.ndarray, window: np.ndarray | None = None, center: bool = True) -> np.ndarray:
    """The FFT along the last axis of `frames` times `window` (none: as they are), DC in the middle unless `center` is False.
    Single precision in stays single precision out"""
    out = _fft.fft(frames if window is None else frames * window)
    return np.fft.fftshift(out, axes=-1) if center else out

def _framed(x, nfft: int, hop: int, window, center: bool, output: str) -> np.ndarray:
    x = np.asarray(x)
    if x.ndim != 1:
        raise ValueError("blocks transforms a one dimensional block")
    x = _complex(x)
    return _fft.framed_psd(x, nfft, hop, _window(window, x), shift=center, output=output)

def blocks(x: np.ndarray, nfft: int, hop: int, window: np.ndarray | None = None, center: bool = True) -> np.ndarray:
    """`spectra` of the frames of `nfft` samples of the one dimensional `x`, a new one every `hop` samples from its start (as
    many as fit: none when `x` is shorter than a frame)"""
    return _framed(x, nfft, hop, window, center, "complex")

def framed(x: np.ndarray, starts: np.ndarray, n: int, window: np.ndarray | None = None, center: bool = True) -> np.ndarray:
    """`spectra` of the frames of `n` samples of `x` that begin at `starts` (frames may overlap). Starts a fixed hop apart are
    transformed in place (`blocks`), any others are gathered first"""
    starts = np.asarray(starts)
    x = np.asarray(x)
    if len(starts) == 0:
        return np.empty((0, n), dtype=_complex(x[:0]).dtype)
    if len(starts) == 1 or (np.diff(starts) == np.diff(starts)[0]).all() and np.diff(starts)[0] > 0:
        hop = int(np.diff(starts)[0]) if len(starts) > 1 else n
        first = int(starts[0])
        return blocks(x[first:first + (len(starts) - 1) * hop + n], n, hop, window, center)
    return spectra(x[starts[:, None] + np.arange(n)], window, center)

def block_power(x: np.ndarray, nfft: int, hop: int, window: np.ndarray | None = None, center: bool = True) -> np.ndarray:
    """|X|^2 of `blocks`, made as the frames are transformed: no complex spectra and no pass that takes their magnitude"""
    return _framed(x, nfft, hop, window, center, "power")

def mean_power(x: np.ndarray, nfft: int, hop: int, window: np.ndarray | None = None, center: bool = True) -> np.ndarray:
    """The mean of `block_power` over its frames, (nfft,) in double precision, added up as they are transformed; zeros when
    `x` is shorter than a frame"""
    count = (len(x) - nfft) // hop + 1 if len(x) >= nfft else 0
    if not count:
        return np.zeros(nfft)
    return _framed(x, nfft, hop, window, center, "sum") / count
