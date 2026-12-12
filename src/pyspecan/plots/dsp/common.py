"""What the DSP plots share: their base class (the selection, its lock, why there is none), the symbols' errors,
the matched filter's waveform, the ideal waveform of the decided symbols and the link's response from it, and `Job`:
an analysis too slow for a render (a second or more) on a thread of its own"""
import threading
import time

import numpy as np
from numpy.typing import NDArray

from ..base import Plot
from ..frame import (
    Axis,
    Frame,
)
from ..parse import fmt_hz
from ..settings import Setting
from .analyzer import SPAN, Lock, NoLock, Selection, analyzer, fmt_baud

SETTING_DECAY = Setting("decay", "Decay", "number", default=0.6, min=0.0, max=1.0, step=0.05, group="Display",
                        help="how much of the earlier blocks stays each refresh, 0 shows only the latest")


class DSPPlot(Plot):
    """A plot of the selected signal's symbols: finds the selection and its lock, says why when there is none.

    A subclass gives `empty_axes()` (the axes shown without a lock) and `compute(sel, lk)` (the frame of a lock)"""

    def reset(self):
        self.sel_key = None # the selection / lock the accumulated state belongs to

    def analyse(self) -> tuple[Selection | None, Lock | None, str]:
        """(selection, lock, why there is no lock)"""
        if not len(self.source.samples):
            return None, None, "no samples"
        an = analyzer(self.source)
        sel = an.selection(self.dsp_freq, self.dsp_bw) # type: ignore
        if sel is None:
            return None, None, "no signal found"
        try:
            lk = an.lock(sel, self.dsp_mod, self.dsp_baud) # type: ignore
        except NoLock as e: # nothing that looks like symbols, with why
            return sel, None, str(e)
        if lk is None:
            return sel, None, "too few samples"
        key = (sel.key, lk.mod, round(lk.baud), lk.Fs)
        if key != self.sel_key:
            self.sel_key = key
            self.changed_lock()
        return sel, lk, ""

    def empty_axes(self) -> list[Axis]:
        """The axes drawn while there is no lock"""
        return [Axis()]

    def compute(self, sel: Selection, lk: Lock) -> Frame:
        """The frame of the selection's lock"""
        raise NotImplementedError

    def render(self) -> Frame | None:
        sel, lk, why = self.analyse()
        if lk is None:
            return self.empty(self.empty_axes(), sel, why)
        return self.compute(sel, lk) # type: ignore

    def changed_lock(self):
        """The selection or what was locked changed: drop accumulated state"""

    @staticmethod
    def sel_readout(sel: Selection | None) -> list[tuple[str, str]]:
        if sel is None:
            return []
        return [("Signal", f"{fmt_hz(sel.freq)}, {fmt_hz(sel.width)}" + (" (auto)" if sel.auto else ""))]

    @staticmethod
    def lock_readout(lk: Lock) -> list[tuple[str, str]]:
        return [("Mod", lk.mod), ("Baud", fmt_baud(lk.baud)), ("Roll-off", f"{lk.beta:g}"),
                ("Es/N0", f"{lk.esn0:.1f} dB"), ("EVM", f"{lk.evm:.1f}%"), ("CFO", fmt_hz(lk.cfo))]

    def empty(self, axes: list[Axis], sel, why: str) -> Frame:
        return Frame(axes, title=self.TITLE, readout=[*self.sel_readout(sel), ("Lock", why)])


def error_summary(lk: Lock) -> list[tuple[str, str]]:
    """What a VSA's error summary shows (rpps' Lock.summary()): peak EVM (and where), MER, magnitude / phase error, IQ
    offset, and for a two dimensional constellation gain imbalance and quadrature error"""
    s = lk.rpps.summary() # type: ignore
    out = [("EVM pk", f"{s.evm_peak_pct:.1f}% (symbol {s.evm_peak_at} of {s.n})"), ("MER", f"{s.mer_db:.1f} dB"),
           ("Mag err", f"{s.mag_err_rms_pct:.2f}% rms"), ("Phase err", f"{s.phase_err_rms_deg:.2f}° rms"),
           ("IQ offset", f"{s.iq_offset_db:.1f} dBc")]
    if s.gain_imbalance_db is not None:
        out.append(("Gain imb", f"{s.gain_imbalance_db:+.2f} dB"))
    if s.quad_error_deg is not None:
        out.append(("Quad err", f"{s.quad_error_deg:+.2f}°"))
    out.append(("Symbols", str(s.n)))
    return out


def welch(x: np.ndarray, nfft: int) -> np.ndarray:
    """Mean |X|^2 of hann windowed segments overlapping by half (fftshifted)"""
    win = np.hanning(nfft)
    starts = np.arange(0, len(x) - nfft + 1, nfft // 2)
    if not len(starts):
        return np.zeros(nfft)
    X = np.fft.fftshift(np.fft.fft(x[starts[:, None] + np.arange(nfft)] * win, axis=1), axes=1)
    return np.mean(np.abs(X)**2, axis=0)


PATH_UP = 32 # matched filter points a symbol for the paths between symbols


def eye_points(lk: Lock, cols: int = 128) -> tuple[np.ndarray, NDArray[np.complexfloating]]:
    """(position in [0, 2) symbols, matched filter output) of the selection's waveform, interpolated finer than `cols`
    columns across two symbols (sample spacing would leave stripes). The symbol instants are at 1 (and 0 / 2): the eye
    opens in the middle"""
    t, z = lk.rpps.matched(int(np.ceil(0.75 * cols))) # type: ignore
    return (t + 1.0) % 2.0, z


def pair(lk: Lock) -> tuple[np.ndarray, np.ndarray]:
    """(received, ideal) waveforms without their ends, where the ideal lacks the symbols outside the record"""
    cut = int(np.ceil(2 * SPAN * lk.sps))
    x, r = lk.rpps.derotated(), lk.rpps.reference() # type: ignore
    return (x[cut:-cut], r[cut:-cut]) if len(x) > 4 * cut else (x, r)


def cross_spectra(x: np.ndarray, r: np.ndarray, nfft: int) -> tuple[np.ndarray, np.ndarray]:
    """Welch sums of X R* and |R|^2 (fftshifted), hann windows overlapping by half"""
    win = np.hanning(nfft)
    hop = nfft // 2
    starts = np.arange(0, len(x) - nfft + 1, hop)
    if not len(starts):
        return np.zeros(nfft, complex), np.zeros(nfft)
    seg = lambda a: np.fft.fftshift(np.fft.fft(a[starts[:, None] + np.arange(nfft)] * win, axis=1), axes=1)
    X, R = seg(x), seg(r)
    return np.sum(X * np.conj(R), axis=0), np.sum(np.abs(R)**2, axis=0)


class ResponseMixin:
    """The link's frequency response H = Sxr / Srr, the received over the ideal waveform, averaged over blocks"""
    sxr: np.ndarray | None = None # the averaged spectra, None until a lock
    srr: np.ndarray | None = None

    def changed_lock(self):
        self.sxr = self.srr = None

    def accumulate(self, lk: Lock) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """(f around the signal's center, mask of the bins inside the signal, sxr, srr) after this block; sxr / srr updated"""
        nfft = int(2 ** np.ceil(np.log2(max(16, self.resolution * lk.sps)))) # type: ignore
        sxr, srr = cross_spectra(*pair(lk), nfft)
        if self.sxr is not None and self.srr is not None and len(self.sxr) == nfft:
            sxr = self.sxr * self.decay + sxr # type: ignore
            srr = self.srr * self.decay + srr # type: ignore
        self.sxr, self.srr = sxr, srr
        f = (np.arange(nfft) - nfft // 2) * (lk.Fs / nfft)
        edge = (1 + lk.beta) * lk.baud / 2
        return f, (np.abs(f) <= edge) & (srr > 1e-3 * srr.max()), sxr, srr


class Job:
    """Work too slow to run in a render (rpps' blind searches take seconds) on a thread of its own, one run at a time.
    A plot submits the newest block's inputs whenever the last run is done and draws the latest result meanwhile, so
    the view stays live and the result lags by about one run. The work must only read what it is given (a copy of
    the samples), never the source or the analyzer. A failure is kept as `error` (shown in the plot's readout)"""
    def __init__(self, name: str):
        self.name = name
        self._out: tuple = (None, "", None, 0) # (result, error, seconds the last run took, runs): swapped whole, so a
        self._gen = 0                          # reader never sees half of one run; bumped by clear(): older runs drop
        self._lock = threading.Lock()          # makes "still the current generation" and the swap one step
        self._thread: threading.Thread | None = None

    @classmethod
    def renew(cls, old: "Job | None", name: str) -> "Job":
        """The job for a plot that is starting over: a new one the first time, after that the same one, cleared. A new
        Job beside a run still under way would start a second analysis on top of it"""
        if old is None:
            return cls(name)
        old.clear()
        return old

    @property
    def result(self):
        return self._out[0]

    @property
    def error(self) -> str:
        return self._out[1]

    @property
    def took(self) -> float | None:
        return self._out[2]

    @property
    def runs(self) -> int:
        """Finished runs whose result was kept, counting up"""
        return self._out[3]

    def snapshot(self) -> tuple:
        """(result, error, took, runs) of one moment: read these together when they must agree"""
        return self._out

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def submit(self, fn, *args, copy: bool = False) -> bool:
        """Run fn(*args) on a new thread unless one is running, True when it started. `copy`: the arrays among the
        args are copied for the run, only when it starts (a busy job does not make a copy of a block it will not take)"""
        if self.busy:
            return False
        if copy:
            args = tuple(np.array(a) if isinstance(a, np.ndarray) else a for a in args)
        gen = self._gen
        def run():
            t0 = time.monotonic()
            try:
                out, err = fn(*args), ""
            except ValueError as e: # rpps says why it can't (too few bursts, no frames...)
                out, err = None, str(e)
            except Exception as e: # pylint: disable=broad-exception-caught
                out, err = None, f"{type(e).__name__}: {e}"
            with self._lock:
                if gen == self._gen:
                    self._out = (out, err, time.monotonic() - t0, self._out[3] + 1)
        self._thread = threading.Thread(target=run, name=f"pyspecan {self.name}", daemon=True)
        self._thread.start()
        return True

    def clear(self):
        """Forget the result; a run under way finishes unseen"""
        with self._lock:
            self._gen += 1
            self._out = (None, "", None, self._out[3])

    def wait(self, timeout: float | None = None):
        """Until the run under way (if any) is done"""
        t = self._thread
        if t is not None:
            t.join(timeout)

    def readout(self) -> list[tuple[str, str]]:
        """How far along it is: running, how long the last run took, why it failed"""
        out = []
        if self.error:
            out.append(("Analysis", self.error))
        if self.busy:
            out.append(("Status", "analysing..." if self.result is None and not self.error else "updating"))
        if self.took is not None:
            out.append(("Took", f"{self.took:.2f} s"))
        return out
