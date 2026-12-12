"""Sweep: a span wider than the radio's sample rate, by stepping its tuning across it (pysdrlib's Device.sweep)"""
import math
import re
import time
from dataclasses import dataclass

import numpy as np
from pysdrlib import units as hzunits

from ..measure import cispr, units, windows
from ..utils import fft
from .base import About, plot
from .frame import IMAGE, LINE, Axis, Frame
from .freq import FreqPlot, to_psd
from .parse import fmt_hz, freq_text, hz
from .settings import SETTING_CMAP, Setting
from .spg import LevelRange, _Spectrogram, history_value
from .traces import TraceMixin

KEEP = 0.8 # of each step's span is used: the edges roll off in the radio's filters

def plan(start: float, stop: float, fs: float, nfft: int) -> tuple[np.ndarray, int]:
    """(the frequencies to tune to, bins kept around each) so the kept bins cover start..stop on one grid of fs / nfft. None
    of the frequencies is beyond stop (a radio refuses what it can't tune): the last step's bins then overlap the one before"""
    if not stop > start:
        raise ValueError(f"the sweep stops ({fmt_hz(stop)}) where it starts ({fmt_hz(start)}) or below")
    keep = max(2, int(nfft * KEEP) // 2 * 2) # even: a step's bins sit symmetric about its center
    df = fs / nfft
    step = keep * df
    steps = max(1, math.ceil((stop - start) / step))
    last = start + df * math.floor((stop - start) / df) # the highest on the grid within the span
    return np.minimum(start + step / 2 + step * np.arange(steps), last), keep

@dataclass(frozen=True)
class Segment:
    """One range of a segmented sweep, with a resolution bandwidth and a time of its own"""
    start: float
    stop: float
    rbw: float | None = None   # Hz of the window's resolution bandwidth, None: the plot's
    band: str | None = None    # a CISPR band: measured through its 6 dB filter (rbw is then unused)
    frames: int | None = None  # FFTs averaged at each step, None: the plot's

_SEGMENT = re.compile(r"^\s*(\S+?)\s*-\s*(\S+?)\s*(?::(.*))?$")

def parse_segments(text: str) -> list[Segment]:
    """"30M-230M:cispr;230M-1G:cispr:8;1G-2G:1M": `start-stop[:rbw[:frames]]` joined by ";". The RBW is a frequency, `cispr`
    (the CISPR band of the segment's start) or `cispr-a`, `cispr-b`, `cispr-cd`, `cispr-e`; blank or `auto` is the plot's.
    Segments rise in frequency and do not overlap. ValueError for anything else"""
    out: list[Segment] = []
    for part in re.split(r"[;\n]", str(text)):
        if not part.strip():
            continue
        m = _SEGMENT.match(part)
        if m is None:
            raise ValueError(f"a segment is start-stop[:rbw[:frames]], like 30M-230M:120k, not {part.strip()!r}")
        lo, hi = hzunits.parse_hz(m.group(1)), hzunits.parse_hz(m.group(2))
        if not hi > lo:
            raise ValueError(f"the segment {part.strip()!r} stops ({fmt_hz(hi)}) where it starts ({fmt_hz(lo)}) or below")
        if out and lo < out[-1].stop:
            raise ValueError(f"the segment {part.strip()!r} starts below where the one before it stops ({fmt_hz(out[-1].stop)})")
        fields = (m.group(3) or "").split(":")
        if len(fields) > 2:
            raise ValueError(f"a segment is start-stop[:rbw[:frames]], not {part.strip()!r}")
        rbw, band = None, None
        raw = fields[0].strip()
        token = raw.lower()
        if token.startswith("cispr"):
            name = token[5:].lstrip("-").replace("cd", "c/d").upper()
            band = cispr.band_for(lo, name or "auto").name
        elif token and token != "auto":
            rbw = hzunits.parse_hz(raw) # not the lower case: 1M is not 1m
            if not rbw > 0:
                raise ValueError(f"an RBW is above 0 Hz, not {raw!r}")
        frames = None
        if len(fields) == 2 and fields[1].strip():
            try:
                frames = int(fields[1])
            except ValueError:
                raise ValueError(f"frames is a whole number, not {fields[1].strip()!r}") from None
            if frames < 1:
                raise ValueError("a segment averages at least 1 frame")
        out.append(Segment(lo, hi, rbw, band, frames))
    return out

def segments_text(value) -> str:
    """coerce for the segments setting: blank (one sweep from Start to Stop) or segments that parse"""
    text = str(value).strip()
    parse_segments(text)
    return text

# what a sweep is told: where from and to, how long at each step, and in what ranges
SWEEP_SETTINGS = (
    Setting("start", "Start", "text", default="", coerce=freq_text, hint="center - 2.5 x span", group="Sweep",
            reset=True, help="where the sweep starts, e.g. 88M (blank: 2.5 sample rates below the center frequency)"),
    Setting("stop", "Stop", "text", default="", coerce=freq_text, hint="center + 2.5 x span", group="Sweep",
            reset=True, help="where the sweep stops, e.g. 108M (blank: 2.5 sample rates above the center frequency)"),
    Setting("frames", "Frames / step", "int", default=4, min=1, max=1024, group="Sweep",
            help="FFTs averaged at each step: more is smoother, and slower"),
    Setting("segments", "Segments", "text", default="", coerce=segments_text, group="Sweep", reset=True,
            hint="start-stop[:rbw[:frames]];...",
            help="ranges with a resolution bandwidth and frames of their own, like 150k-30M:9k;30M-1G:cispr;1G-3G:1M (cispr: the "
                 "CISPR band's 6 dB filter). Blank: one sweep from Start to Stop. The gaps between segments are not measured"),
)

class SweepBase(FreqPlot):
    """What measuring a sweep takes, for the plots that show one: the ranges (`Start` / `Stop`, or `Segments`), a frequency axis
    that is the sweep's, the resolution bandwidth of each range, and `measure` (the radio retuned across them, the steps
    joined). A plot adds how the levels are shown"""
    LINK_DOMAIN = "sweep" # its frequencies are not the tuned span's
    NEEDS_RADIO = True

    def reset(self):
        super().reset()
        self._freqs = None
        self._widths = None # each bin's width, a segmented sweep's differ
        self._rbws = None   # and its resolution bandwidth
        self._why = ""

    def ranges(self) -> list[Segment]:
        """What is swept: the segments, or the one range from Start to Stop"""
        segs = parse_segments(self.segments) # type: ignore
        if segs:
            return segs
        cf, fs = self.source.cf, self.source.fs
        lo, hi = self.source.tune_range() or (-math.inf, math.inf) # blank ends stop where the radio does
        return [Segment(hz(self.start, max(cf - 2.5 * fs, lo)), hz(self.stop, min(cf + 2.5 * fs, hi)))]

    def span(self) -> tuple[float, float]:
        segs = self.ranges()
        return segs[0].start, segs[-1].stop

    def seg_nfft(self, seg: Segment) -> int:
        """The FFT size a segment is measured with: for a CISPR band bins a quarter of its bandwidth, for an RBW the size nearest it"""
        if seg.band is not None:
            return cispr.nfft(self.source.fs, cispr.band_for(0, seg.band).bw6, self.window)
        if seg.rbw is not None:
            return units.nfft_for_rbw(self.source.fs, seg.rbw, self.window)
        return self.plot_nfft()

    def segmented(self) -> bool:
        return bool(self.segments.strip()) # type: ignore

    # the frequency axis is the sweep's, not the tuned span's
    def bin_freqs(self, n: int) -> np.ndarray:
        if self._freqs is not None and len(self._freqs) == n:
            return self._freqs
        lo, hi = self.span()
        return lo + np.arange(n) * ((hi - lo) / max(n, 1))

    def reduced(self, y, points, mode="peak"):
        from ..measure import detector
        n = len(y)
        x, out = detector.reduce(y, points, mode)
        if len(out) >= n:
            return None, out
        f = self.bin_freqs(n)
        return np.interp(x, np.arange(n), f), out

    def seg_rbw(self, seg: Segment) -> float:
        """The resolution bandwidth a segment reads: the window's at its FFT size, or the CISPR band's 6 dB bandwidth"""
        if seg.band is not None:
            return cispr.band_for(0, seg.band).bw6
        n = self.seg_nfft(seg)
        return units.rbw(self.source.fs, n, windows.window(self.window, n))

    def bin_rbw(self, nfft=None) -> float:
        rbws = {self.seg_rbw(seg) for seg in self.ranges()}
        if len(rbws) > 1:
            raise ValueError("the segments have different RBWs: use a density unit (dBm/Hz) for readings per Hz")
        return rbws.pop()

    def rbw_readout(self, n: int | None = None) -> list[tuple[str, str]]:
        rbws = [self.seg_rbw(seg) for seg in self.ranges()]
        text = fmt_hz(rbws[0]) if len(set(rbws)) == 1 else " / ".join(fmt_hz(r) for r in rbws)
        return [("RBW", text)] + self.cal_readout()

    def density_lin(self, y_db):
        lin = units.db_to_lin(y_db)
        if not units.is_density(self.unit):
            rbws = self._rbws if self._rbws is not None and len(self._rbws) == y_db.shape[-1] else self.bin_rbw()
            lin = lin / rbws
        return lin

    def marker_context(self):
        ctx = super().marker_context()
        if self.segmented() and self._widths is not None and len(self._widths) == len(ctx.trace):
            ctx.widths = self._widths
        return ctx

    def sweep_time(self) -> float:
        """The time the radio listens across all the steps of a sweep"""
        total = 0.0
        for seg in self.ranges():
            n = self.seg_nfft(seg)
            total += len(plan(seg.start, seg.stop, self.source.fs, n)[0]) * (seg.frames or int(self.frames)) * n / self.source.fs # type: ignore
        return total

    def measure_segment(self, seg: Segment) -> tuple[np.ndarray, np.ndarray, float, float]:
        """One range swept: (frequencies, level in the plot's unit, bin width, resolution bandwidth)"""
        fs, nfft = self.source.fs, self.seg_nfft(seg)
        centers, keep = plan(seg.start, seg.stop, fs, nfft)
        frames = seg.frames or int(self.frames) # type: ignore
        lo = nfft // 2 - keep // 2
        freqs, levels = [], []
        swept = self.source.sweep(centers, nfft * frames)
        self._clipped += self.source.swept_clipped()
        for f, x in swept:
            spectra = fft.spectra(x.reshape(frames, nfft), windows.window(self.window, nfft))
            db = self.flatten(to_psd(spectra, fs, self.window, self.unit, *self.calibration()), fs)[:, lo:lo + keep] # corrected for the whole window
            levels.append(10 * np.log10(np.mean(10 ** (db / 10), axis=0))) # the frames averaged in power
            freqs.append(f + (np.arange(lo, lo + keep) - nfft // 2) * (fs / nfft))
        freqs, levels = np.concatenate(freqs), np.concatenate(levels)
        df, rbw = fs / nfft, units.rbw(fs, nfft, windows.window(self.window, nfft))
        new = np.r_[True, freqs[1:] > np.maximum.accumulate(freqs)[:-1] + df / 2] # where steps overlap, the first one's bins
        freqs, levels = freqs[new], levels[new]
        if seg.band is not None: # the window's bins through the CISPR filter
            bw6 = cispr.band_for(0, seg.band).bw6
            levels = cispr.apply(levels, df, bw6, rbw, units.is_density(self.unit))
            rbw = bw6
        inside = (freqs >= seg.start) & (freqs <= seg.stop)
        return freqs[inside], levels[inside], df, rbw

    def measure(self) -> tuple[np.ndarray, np.ndarray]:
        """One sweep: (frequencies, level in the plot's unit), and what each bin's width and RBW are kept as"""
        if not self.source.can_sweep():
            raise ValueError("needs a live radio (-s live)")
        self._clipped = []
        parts = [self.measure_segment(seg) for seg in self.ranges()]
        freqs = np.concatenate([p[0] for p in parts])
        levels = np.concatenate([p[1] for p in parts]) + self.factor(freqs)
        self._widths = np.concatenate([np.full(len(p[0]), p[2]) for p in parts])
        self._rbws = np.concatenate([np.full(len(p[0]), p[3]) for p in parts])
        return freqs, levels

    def clip_readout(self) -> list[tuple[str, str]]:
        """The step of the last sweep that clipped the most, [] when none did: its levels (and what looks like signals) can be
        the receiver's own distortion"""
        if not self._clipped:
            return []
        f, share = max(self._clipped, key=lambda c: c[1])
        more = f", {len(self._clipped) - 1} more" if len(self._clipped) > 1 else ""
        return [("Clipping", f"{share * 100:.2g}% at {fmt_hz(f)}{more}: lower the gain")]

@plot("Sweep")
class Sweep(TraceMixin, SweepBase):
    """A span wider than the sample rate, swept: the radio is tuned across start..stop in steps of 80% of its sample
    rate, the middle of each step's spectrum kept, and the steps joined into one trace. Needs a live radio this program
    controls; the radio goes back to its center frequency after each sweep"""
    TITLE = "Sweep"
    CATEGORY = "Spectrum"
    FEATURES = frozenset({LINE})
    LINK_DOMAIN = "sweep" # its frequencies are not the tuned span's
    NEEDS_RADIO = True
    ABOUT = About(
        data="The radio retuned across start..stop (pysdrlib's sweep: each step after its retune settled, one with lost "
             "samples captured again); at each step FFT size frames averaged to power per Hz, the middle 80% kept",
        shows="Level against frequency across the whole sweep, as the PSD's traces (clear/write, average, max / min hold), "
              "with markers",
        use=(
            "Survey a band wider than the radio's sample rate",
            "Find where signals are before tuning to one",
            "Max hold across a band to catch what comes and goes",
        ),
        # measured with pysdrlib's sim radio (no retune settling) at the defaults, 7 steps: a real radio's settling adds to
        # it. Raise "Update every" to keep the rest of a layout live
        cost=700.0,
    )
    SETTINGS = FreqPlot.SETTINGS + TraceMixin.SETTINGS + SWEEP_SETTINGS

    def reset(self):
        super().reset()
        self.reset_traces()

    def weight_readout(self):
        try:
            return super().weight_readout()
        except ValueError as e:
            return [("CISPR", str(e))]

    def row_dt(self) -> float:
        """A row is a whole sweep: the time the radio listens across all its steps"""
        return self.sweep_time()

    def render(self):
        start, stop = self.span()
        try:
            freqs, row = self.measure()
        except Exception as e: # no radio, not ours to tune, a bad span: say so on the plot
            self._why = f"{type(e).__name__}: {e}" if not isinstance(e, ValueError) else str(e)
            return Frame([Axis(xmin=start, xmax=max(stop, start + 1), xfmt="freq")], title=self.TITLE,
                         readout=[("Sweep", self._why)])
        if self._freqs is None or len(self._freqs) != len(freqs) or self._freqs[0] != freqs[0]:
            self.reset_traces() # another grid: what the traces held is of other frequencies
        self._freqs = freqs
        self.fold(row[None, :])
        mk = self.marker_index()
        self.last = self.trace_data(mk)
        level = self.last if self.last is not None else row
        btm, top = self.y_range(level)
        steps = sum(len(plan(seg.start, seg.stop, self.source.fs, self.seg_nfft(seg))[0]) for seg in self.ranges())
        frame = Frame([Axis(
            xmin=start, xmax=stop, xfmt="freq", ymin=btm, ymax=top, offscale=self.offscale(level, btm, top),
            traces=self.shrink(self.trace_list()),
        )], title=self.TITLE, readout=self.rbw_readout() + [("Steps", str(steps))] + self.clip_readout() + self.avg_readout() + self.weight_readout())
        self.apply_markers(frame)
        return frame


@plot("Sweep Spectrogram")
class SweepSpectrogram(SweepBase, _Spectrogram):
    """A waterfall of sweeps: each row is a whole sweep (the radio retuned across Start..Stop or the Segments, the steps joined),
    newest on top, so a band wider than the radio's sample rate is seen over time. A sweep's bins are resampled to `Columns`
    across the range (the strongest bin of each), and the gaps between segments are the floor. A row takes as long as the
    sweep does, with the radio's retune settling: the time axis is the clock's. Needs a live radio this program controls"""
    TITLE = "Sweep Spectrogram"
    CATEGORY = "Time-frequency"
    FEATURES = frozenset({IMAGE})
    ABOUT = About(
        data="The radio retuned across start..stop in steps (pysdrlib's sweep), each step's middle 80% joined into one row, as the "
             "Sweep plot does; the rows kept as a history and resampled to the columns, the strongest bin of each",
        shows="Frequency across the whole sweep, time downward (newest on top), level as color; markers as vertical lines",
        use=(
            "Watch a band wider than the radio's sample rate over time: what comes and goes across 170 to 800 MHz",
            "Find where and when something transmits before tuning to it",
            "Catch a slow hopper or a burst repeating every few sweeps",
        ),
        cost=700.0,
    )
    SETTINGS = FreqPlot.SETTINGS + LevelRange.SETTINGS + (
        SETTING_CMAP,
        Setting("max_count", "History", "text", default=128, coerce=history_value, group="Display", hint="rows or time",
                help="what the spectrogram keeps: a number of sweeps (up to 4096), or the time they span, like 10m"),
        Setting("cols", "Columns", "int", default=2048, min=64, max=16384, step=256, group="Display", advanced=True,
                help="frequency cells across the sweep (the strongest bin of each is shown)"),
    ) + SWEEP_SETTINGS

    def reset(self):
        super().reset()
        self._swept = None  # (block, the row): the sweep of the block drawn, a redraw of it does not sweep again
        self._wall: float | None = None
        self._clipnote: list[tuple[str, str]] = []

    def freq_span(self):
        return self.span()

    def row_time(self) -> float:
        """Seconds between two sweeps on the clock, smoothed: the radio's retune settling is in it (one long gap, paused or
        another tab shown, is not a row's time)"""
        now = time.monotonic()
        step = self.sweep_time() if self._wall is None else now - self._wall
        self._wall = now
        if self._dt and step > 4 * self._dt:
            return self._dt
        self._dt = step if self._dt is None else 0.8 * self._dt + 0.2 * step
        return self._dt

    def resample(self, freqs: np.ndarray, row: np.ndarray) -> np.ndarray:
        """The sweep's bins on `cols` evenly spaced cells over its range, the strongest bin of each cell, the floor where a
        cell holds none (the gap between segments); a sweep with fewer bins than cells keeps its own"""
        lo, hi = self.span()
        cols = int(self.cols) # type: ignore
        if not self.segmented() and len(freqs) <= cols:
            return row.astype(np.float32)
        idx = np.clip(((freqs - lo) / (hi - lo) * cols).astype(np.int64), 0, cols - 1)
        first = np.r_[0, np.flatnonzero(np.diff(idx)) + 1] # the bins ascend: the cells' first bins
        out = np.full(cols, float(np.percentile(row, 1)), dtype=np.float32)
        out[idx[first]] = np.maximum.reduceat(row, first)
        return out

    def raw_rows(self):
        block = (self.source.epoch, self.source.seq)
        if self._swept is not None and self._swept[0] == block:
            return self._swept[1]
        freqs, row = self.measure()
        self._freqs = freqs
        self._clipnote = self.clip_readout()
        rows = self.resample(freqs, row)[None, :]
        self._swept = (block, rows)
        return rows

    def extra_readout(self):
        steps = sum(len(plan(seg.start, seg.stop, self.source.fs, self.seg_nfft(seg))[0]) for seg in self.ranges())
        return self.rbw_readout() + [("Steps", str(steps))] + self._clipnote

    def render(self):
        start, stop = self.span()
        try:
            return super().render()
        except Exception as e: # no radio, not ours to tune, a bad span: say so on the plot
            self._why = f"{type(e).__name__}: {e}" if not isinstance(e, ValueError) else str(e)
            return Frame([Axis(xmin=start, xmax=max(stop, start + 1), xfmt="freq")], title=self.TITLE, readout=[("Sweep", self._why)])
