"""The window a plot is zoomed to

`view` ("lo:hi" in Hz) is what a view shows of a frequency plot. It is a "link" setting, so linked plots zoom together, and
it is in absolute Hz, so it holds across a retune that still reaches it. It only changes what is drawn: markers,
measurements, triggers and holds keep reading the whole span.
"""
import math

import numpy as np

from .. import settings
from ..measure import detector, units, windows
from ..utils import fft
from .frame import fmt_time
from .parse import fmt_hz, hz
from .settings import Setting


def view_text(value) -> str:
    """coerce for `view`: blank for the whole span, else "lo:hi" in Hz (99.5M:100.5M)"""
    s = str(value).strip()
    if not s:
        return ""
    parts = s.split(":")
    if len(parts) != 2:
        raise ValueError(f"{value!r} is not a zoom window, use low:high like 99.5M:100.5M")
    lo, hi = (hz(p, math.nan) for p in parts)
    if not (math.isfinite(lo) and math.isfinite(hi) and hi > lo):
        raise ValueError(f"{value!r} is not a zoom window, use low:high like 99.5M:100.5M")
    return s


ZOOM_SETTINGS = (
    Setting("view", "Zoom", "text", default="", coerce=view_text, hint="whole span", group="Display", scope="link",
            saved=False, hidden=True,
            help="the frequencies shown, low:high (99.5M:100.5M), blank for the whole span. Zooming the plot sets it. "
                 "Only the drawing changes: markers and measurements read the whole span"),
)


class ZoomMixin:
    """A frequency plot that draws its window in more detail"""

    def window_hz(self) -> tuple[float, float] | None:
        """The zoom window inside the span, None for the whole span (no window, one that no longer reaches the span,
        or one as wide as it)"""
        text = getattr(self, "view", "")
        if not text:
            return None
        a, b = (hz(p, 0.0) for p in text.split(":"))
        fmin, fmax = self.source.freq_range() # type: ignore
        lo, hi = max(a, fmin), min(b, fmax)
        if not hi > lo or hi - lo >= 0.999 * (fmax - fmin):
            return None
        return lo, hi

    def window_bins(self, n: int, margin: float = 0.0) -> tuple[int, int] | None:
        """The bins [i, j) of an n point spectrum that the zoom window covers, widened by `margin` of its width on each
        side, None for the whole span"""
        win = self.window_hz()
        if win is None:
            return None
        fmin, fmax = self.source.freq_range() # type: ignore
        per = n / (fmax - fmin)
        pad = margin * (win[1] - win[0])
        i = max(0, math.floor((win[0] - pad - fmin) * per))
        j = min(n, math.ceil((win[1] + pad - fmin) * per) + 1)
        return i, max(j, min(n, i + 2))

    def reduced_view(self, y: np.ndarray, points: int, mode: str = "peak") -> tuple[np.ndarray | None, np.ndarray]:
        """`FreqPlot.reduced`, with `points` spent on the zoom window and a coarse remainder either side of it (for
        zooming out before the next frame comes, and the overview)"""
        n = len(y)
        bins = self.window_bins(n, settings.zoom.MARGIN)
        if bins is None or points <= 0 or points >= n:
            return self.reduced(y, points, mode) # type: ignore
        i, j = bins
        xs, ys = [], []
        outside = max(2, points // settings.zoom.OUTSIDE)
        for a, b, p in ((0, i, outside * i // n + 1), (i, j, points), (j, n, outside * (n - j) // n + 1)):
            if b > a:
                x, out = detector.reduce(y[a:b], p, mode)
                xs.append(x + a)
                ys.append(out)
        fmin, _ = self.source.freq_range() # type: ignore
        return fmin + np.concatenate(xs) * (self.source.fs / n), np.concatenate(ys) # type: ignore

    # --- more bins than the FFT has --- #
    def zoom_nfft(self, nfft: int) -> int | None:
        """The FFT size that gives the zoom window `settings.zoom.BINS` bins, None when `nfft` already does (or nothing
        bigger is allowed). Finer bins take longer samples, so it stops at `settings.zoom.MAX_SECONDS` a frame"""
        win = self.window_hz()
        if win is None:
            return None
        fs = self.source.fs # type: ignore
        bins = nfft * (win[1] - win[0]) / fs
        if bins >= settings.zoom.BINS:
            return None
        want = nfft << math.ceil(math.log2(settings.zoom.BINS / max(bins, 1e-9)))
        most = min(settings.zoom.MAX_NFFT, _pow2(fs * settings.zoom.MAX_SECONDS))
        size = min(want, most)
        return size if size > nfft else None

    def fine_rows(self, samples: np.ndarray, size: int, hop: int) -> tuple[np.ndarray, np.ndarray]:
        """(frequencies, (k, bins) psd): the zoom window's bins of the `size` point frames of `samples`, in the plot's unit
        and with its corrections"""
        n = size
        fs = self.source.fs # type: ignore
        i, j = self.window_bins(n) # type: ignore
        power = fft.block_power(samples, n, hop, windows.window(self.window, n)) # type: ignore
        cal, ext = self.calibration() # type: ignore
        rows = units.scale_power(power, fs, windows.window(self.window, n), self.unit, cal, ext)[:, i:j] # type: ignore
        gain = self.source.flat_gain(fs, n) if self.flat_corr else None # type: ignore
        if gain is not None:
            rows = rows - gain[i:j]
        freqs = self.source.freq_range()[0] + np.arange(i, j) * (fs / n) # type: ignore
        if self.has_factor(): # type: ignore
            rows = rows + np.asarray(self.factor(freqs)) # type: ignore
        return freqs, rows

    def fine_samples(self, size: int, frames: int, hop: int) -> tuple[np.ndarray, int] | None:
        """(samples, frame size): the newest samples for up to `frames` frames of `size` points. A shorter frame when the
        source does not have `size` yet, None when it has no more than the plot's own FFT"""
        src = self.source # type: ignore
        src.want_back(size)
        x = src.back(size + (frames - 1) * hop)
        if len(x) < size:
            size = _pow2(len(x))
        if size <= self.plot_nfft(): # type: ignore
            return None
        return x, size

    def zoom_readout(self, size: int) -> tuple[str, str]:
        fs = self.source.fs # type: ignore
        return ("Zoom RBW", f"{fmt_hz(units.rbw(fs, size, windows.window(self.window, size)))}, {fmt_time(size / fs)} a frame") # type: ignore


def _pow2(n: float) -> int:
    """The largest power of two not over `n` (1 at least)"""
    return 1 << max(0, int(n).bit_length() - 1)
