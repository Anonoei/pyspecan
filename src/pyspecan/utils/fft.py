"""The windowed, centered FFT of frames: the one place pyspecan transforms them

Every spectrum plot does the same thing: take frames of a block, multiply by a window, transform, put DC in the middle. They
call `spectra` (frames already cut), `blocks` (frames at a fixed hop through a one dimensional block) or `framed` (frames at
given starts). With pysdrlib's FFT (`pysdrlib.fft`: plans kept, batches, threads, and a framed transform that reads the frames
where they lie) it is much faster, so it is used when pysdrlib has it; with numpy it is the same numbers, a little slower. Nothing
else in pyspecan calls an FFT on frames.
"""
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from pysdrlib import fft as _native  # pysdrlib 0.10's: numpy's own where it has no plan for a size or a dtype


def _w32(window):
    """A window as pysdrlib's FFT takes it without converting on each call: contiguous float32 (None stays None)"""
    return None if window is None else np.ascontiguousarray(window, dtype=np.float32)

def native() -> bool:
    """Whether pysdrlib's FFT is in use"""
    return _native is not None

def _is_single(x) -> bool:
    return x.dtype == np.complex64

def spectra(frames: np.ndarray, window: np.ndarray | None = None, center: bool = True) -> np.ndarray:
    """The FFT along the last axis of `frames` times `window` (none: as they are), DC in the middle unless `center` is False.
    Single precision in stays single precision out"""
    x = frames if window is None else frames * window
    if _native is not None and x.dtype in (np.complex64, np.complex128, np.float32, np.float64):
        out = _native.fft(x)
    else:
        out = np.fft.fft(x, axis=-1)
    return np.fft.fftshift(out, axes=-1) if center else out

def blocks(x: np.ndarray, nfft: int, hop: int, window: np.ndarray | None = None, center: bool = True) -> np.ndarray:
    """`spectra` of the frames of `nfft` samples of the one dimensional `x`, a new one every `hop` samples from its start (as
    many as fit: none when `x` is shorter than a frame)"""
    x = np.asarray(x)
    if x.ndim != 1:
        raise ValueError("blocks transforms a one dimensional block")
    if _native is not None and _is_single(x):
        return _native.framed_psd(np.ascontiguousarray(x), nfft, hop, _w32(window), shift=center, output="complex")
    if len(x) < nfft:
        return np.empty((0, nfft), dtype=np.complex64 if _is_single(x) else np.complex128)
    frames = sliding_window_view(x, nfft)[::hop]
    if center and nfft % 2 == 0:
        # fft(x * (-1)**n) is fftshift(fft(x)) for an even size: the centering costs no extra pass
        sign = np.where(np.arange(nfft) % 2, -1.0, 1.0).astype(np.float32 if _is_single(x) else np.float64)
        return spectra(frames, sign if window is None else window * sign, False)
    return spectra(frames, window, center)

def framed(x: np.ndarray, starts: np.ndarray, n: int, window: np.ndarray | None = None, center: bool = True) -> np.ndarray:
    """`spectra` of the frames of `n` samples of `x` that begin at `starts` (frames may overlap). Starts a fixed hop apart are
    transformed in place (`blocks`), any others are gathered first"""
    starts = np.asarray(starts)
    x = np.asarray(x)
    if len(starts) == 0:
        return np.empty((0, n), dtype=np.complex64 if _is_single(x) else np.complex128)
    if len(starts) == 1 or (np.diff(starts) == np.diff(starts)[0]).all() and np.diff(starts)[0] > 0:
        hop = int(np.diff(starts)[0]) if len(starts) > 1 else n
        first = int(starts[0])
        return blocks(x[first:first + (len(starts) - 1) * hop + n], n, hop, window, center)
    return spectra(x[starts[:, None] + np.arange(n)], window, center)

def block_power(x: np.ndarray, nfft: int, hop: int, window: np.ndarray | None = None, center: bool = True) -> np.ndarray:
    """|X|^2 of `blocks`, single precision for single precision samples: with pysdrlib's FFT the power is made as the frames are
    transformed, without the complex spectra and the pass that takes their magnitude"""
    x = np.asarray(x)
    if _native is not None and _is_single(x) and x.ndim == 1:
        return _native.framed_psd(np.ascontiguousarray(x), nfft, hop, _w32(window), shift=center, output="power")
    out = blocks(x, nfft, hop, window, center)
    p = out.real * out.real + out.imag * out.imag # type: ignore
    return p
