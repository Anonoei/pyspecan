"""Sweep: a span wider than the radio's sample rate, by stepping its tuning across it (pysdrlib's Device.sweep)"""
import dataclasses
import math
import re
import time
from dataclasses import dataclass

import numpy as np
from pysdrlib import units as hzunits

from .. import settings
from ..measure import cispr, units, windows
from ..utils import fft
from .base import About, plot
from .frame import IMAGE, LINE, Axis, Frame, Image, Trace
from .freq import FreqPlot
from .parse import fmt_hz, freq_text, hz
from .settings import SETTING_CMAP, Setting
from .spg import LevelRange, _Spectrogram, encode, history_value
from .traces import TraceMixin


def plan(start: float, stop: float, fs: float, nfft: int) -> tuple[np.ndarray, int]:
    """(the frequencies to tune to, bins kept around each) so the kept bins cover start..stop on one grid of fs / nfft. None
    of the frequencies is beyond stop (a radio refuses what it can't tune): the last step's bins then overlap the one before"""
    if not stop > start:
        raise ValueError(f"the sweep stops ({fmt_hz(stop)}) where it starts ({fmt_hz(start)}) or below")
    keep = max(2, int(nfft * settings.sweep.KEEP) // 2 * 2) # even: a step's bins sit symmetric about its center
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
    Setting("steps", "Steps a turn", "int", default=0, min=0, max=256, group="Sweep", advanced=True,
            help="how many steps of the sweep are taken before the other plots of the layout are drawn: the radio is retuned for "
                 "a sweep, so the plots that read what it is tuned to wait for it. 0: as many as take about 0.3 s. Fewer is "
                 "more responsive, and slower (the radio is tuned back after each turn)"),
    Setting("aside", "Sweep on", "select", default="auto", options=("auto", "streaming channel"), group="Sweep", advanced=True,
            help="auto: on another channel of the radio when it tunes on its own (most radios' channels share a tuner), so the "
                 "channel the other plots read is not retuned (that channel has its own connector: it needs an antenna too, "
                 "and streams from the first sweep on); streaming channel: always on that one"),
    Setting("alternate", "Alternate", "check", default=True, group="Sweep", advanced=True,
            help="with other plots in the layout, sweep a turn on every other block and leave the one between to them; off, a "
                 "turn on every block"),
    Setting("segments", "Segments", "text", default="", coerce=segments_text, group="Sweep", reset=True,
            hint="start-stop[:rbw[:frames]];...",
            help="ranges with a resolution bandwidth and frames of their own, like 150k-30M:9k;30M-1G:cispr;1G-3G:1M (cispr: the "
                 "CISPR band's 6 dB filter). Blank: one sweep from Start to Stop. The gaps between segments are not measured"),
)

def peaks_in_groups(freqs: np.ndarray, levels: np.ndarray, count: int) -> tuple[np.ndarray, np.ndarray]:
    """At most about `count` points: the strongest bin of each run of neighbours, at the run's middle frequency"""
    n = len(levels)
    if n <= count:
        return freqs, levels
    size = -(-n // count)
    keep = n - n % size
    f = freqs[:keep].reshape(-1, size).mean(axis=1)
    y = levels[:keep].reshape(-1, size).max(axis=1)
    if keep < n:
        f, y = np.r_[f, freqs[keep:].mean()], np.r_[y, levels[keep:].max()]
    return f, y

class SweepBase(FreqPlot):
    """What measuring a sweep takes, for the plots that show one: the ranges (`Start` / `Stop`, or `Segments`), a frequency axis
    that is the sweep's, the resolution bandwidth of each range, and `measure` (the radio retuned across them, the steps
    joined). A plot adds how the levels are shown"""
    LINK_DOMAIN = "sweep" # its frequencies are not the tuned span's
    NEEDS_RADIO = True

    PARTIAL = False   # draws the steps measured so far while it sweeps (a line; a spectrogram adds its row when it is whole)
    TURN_ASIDE = 0.05  # [s] and on another channel, where nothing is retuned back after a turn
    TURN = 0.3     # [s] about what a turn of a sweep takes when `Steps a turn` is 0
    TURN_ALONE = 1.0 # [s] and with no other plot waiting: a call of the radio's sweep costs a retune back (0.4 s on some),
                     # which one step a turn would pay at every step
    RESTS = True   # PlotSet tells it whether plots that read the radio's tuning share the layout
    company = False
    shared = False # other sweeps on the radio: their turns are the blocks between its own
    mine = True    # PlotSet: with other sweeps on the radio, whether this block is this one's turn

    def update(self) -> Frame | None:
        """The frame of the block. A sweep that shares the layout, or that a controller keeps going (`source.continues`), is
        taken in turns, one a block, so it holds nothing else up: with other plots a turn of `Steps a turn` steps (every
        other block with `Alternate`), the other plots drawing the blocks between; alone, about `TURN_ALONE` seconds of steps.
        While playback is stopped the controller asks for the turns left. The sweep's frame is the one of its last turn.
        With neither, it sweeps whole. "Update every" counts the turns that are this plot's"""
        if not self.enabled:
            return None
        block = (getattr(self.source, "epoch", 0), getattr(self.source, "seq", 0))
        playing, continues = self.source.playing, getattr(self.source, "continues", False)
        company = self.company and playing # other plots that read the radio get the blocks between
        if not self.source.can_sweep() or not (company or continues):
            if self.skips_block():
                return None
            self._job = None
            return self.swept(block)
        if self._job is not None and self.stale(self._job):
            self._job = None
        if self._job is None and self._measured is not None and self._measured[0] == self.measured_key():
            return self.swept(block)    # a block it swept whole, drawn again (a marker moved while stopped): from what it measured
        if playing:
            if block == self._turn_block:   # the block it took a turn on, drawn again: its last frame stays
                return None
            if not self.mine:               # another sweep's turn on the radio
                return None
            if company and self._skip:      # the block it leaves to the others
                self._skip = False
                self._turn_block = block
                return None
            if self.skips_block():          # counted on the blocks offered to it: with another sweep every Nth block could never be one
                self._turn_block = block
                return None
        self._turn_block = block
        aside = self.on_other_channel()
        self._skip = company and bool(self.alternate) and not aside and not self.shared # type: ignore  (not when the stream is not retuned, or another sweep has the blocks between)
        try:
            if self._job is None:
                self._job = self.start_job()
            length = (self.TURN_ASIDE if aside else self.TURN) if company else self.TURN_ALONE
            began = time.monotonic()
            while True:
                self.turn(self._job, length)
                # alone, a turn goes on until it has had its time: a sweep that fits in one is whole in its first block
                if company or self._job["at"] >= len(self._job["work"]) or time.monotonic() - began >= length:
                    break
        except Exception as e: # the radio is not ours, recording, a bad span: the plot says so (not swept again to find out)
            self._job = None
            self._failed = e
            return self.swept(block)
        if self._job["at"] < len(self._job["work"]):
            return self.progress(self._job)
        self._ready = self.finish_job(self._job)
        self._job = None
        return self.swept(block)

    def turn(self, job: dict, length: float):
        """`Steps a turn` steps of the job, or about `length` seconds of them: the steps are found by what the last took,
        not computed (a turn has the radio's retune back to the center in it, whatever its steps)"""
        began = time.monotonic()
        self.advance(job, int(self.steps) or self._turn_steps) # type: ignore
        took = time.monotonic() - began
        if took < 0.7 * length:
            self._turn_steps = min(256, self._turn_steps * 2)
        elif took > 1.5 * length:
            self._turn_steps = max(1, self._turn_steps // 2)

    @property
    def unfinished(self) -> bool:
        """A sweep is half taken: it has turns left"""
        return self._job is not None

    def job_of(self) -> tuple:
        """What a job's steps were planned from: one planned from something else is started over"""
        return (self.source.fs, tuple((seg, self.seg_nfft(seg)) for seg in self.ranges()))

    def stale(self, job: dict) -> bool:
        """Retuned, another rate or FFT size under a sweep half taken: it is started over"""
        try:
            return job["of"] != self.job_of()
        except ValueError: # no longer a sweep there is: starting over says why
            return True

    def measured_key(self) -> tuple:
        return (getattr(self.source, "epoch", 0), getattr(self.source, "seq", 0), repr(self.settings()))

    def readout_calibration(self) -> dict | None:
        if not self.on_other_channel():
            return super().readout_calibration()
        return self.source.aside_level_calibration(self._cals) # type: ignore

    def on_other_channel(self) -> bool:
        """The sweep runs on another channel of the radio: the one that streams is not retuned"""
        return self.aside == "auto" and self.source.sweep_channel() is not None # type: ignore

    def inactive(self) -> dict[str, str]:
        out = super().inactive()
        if self.source.can_sweep() and self.source.sweep_channel() is None:
            out["aside"] = "the channels of this radio share a tuner (or it has one): a sweep retunes the channel that streams"
        return out

    def swept(self, block) -> Frame | None:
        try:
            frame = self.render()
        finally:
            self._ready = self._failed = None # what a job came to is for this render only
        self._swept_block = block
        self._shown = frame
        return frame

    def progress(self, job: dict) -> Frame:
        """The last frame with how far the sweep has got: "23/79 steps (29%)", and on a line plot the steps measured so far drawn
        over it (a spectrogram's row is added when its sweep is whole)"""
        done, total = job["at"], len(job["work"])
        frame = self._shown
        if frame is None:
            start, stop = self.span()
            frame = Frame([Axis(xmin=start, xmax=max(stop, start + 1), xfmt="freq", ylabel="" if self.PARTIAL else "time")], title=self.TITLE)
        axes = frame.axes
        parts = [part for segment in job["parts"].values() for part in segment]
        if axes and axes[0].image is not None: # a history that scrolls: the rows it has already, none added until the sweep is whole
            im = axes[0].image
            axes = [dataclasses.replace(axes[0], image=dataclasses.replace(im, data=im.data[:0], clear=False)), *axes[1:]]
        elif parts and self.PARTIAL and axes and axes[0].projection == "2d":
            freqs = np.concatenate([f for f, _ in parts])
            levels = np.concatenate([lv for _, lv in parts]) + self.factor(freqs)
            lo, hi = float(np.min(levels)), float(np.max(levels))
            freqs, levels = peaks_in_groups(freqs, levels, int(self.points) * 2) # type: ignore  (what is drawn, not every bin of a wide sweep)
            ax = axes[0]
            if ax.ymin is None or ax.ymax is None:
                ax = dataclasses.replace(ax, ymin=lo - 5, ymax=hi + 5)
            ax = dataclasses.replace(ax, traces=[*ax.traces, Trace(levels, x=freqs, color="#ffffff", name="progress", width=1.0)])
            axes = [ax, *axes[1:]]
        readout = [r for r in frame.readout if r[0] != "Progress"]
        readout.append(("Progress", f"{done}/{total} steps ({100 * done // total}%)"))
        return Frame(axes, title=frame.title, readout=readout, table=frame.table)

    def reset(self):
        super().reset()
        self._swept_block = None   # the block last swept
        self._job = None           # the sweep being taken in turns
        self._failed: Exception | None = None # what stopped a job, for `measure`
        self._measured: tuple | None = None # (block and settings, the sweep): what a redraw of the block shows
        self._shown: Frame | None = None  # the frame of the last whole sweep
        self._ready = None         # a finished job's result, for `measure`
        self._turn_block = None    # the block of its last turn
        self._skip = False         # the next block is left to the other plots
        self._turn_steps = 1       # the steps a turn takes when `Steps a turn` is 0, found by what the last ones took
        self._freqs = None
        self._widths = None # each bin's width, a segmented sweep's differ
        self._cals = {}     # the other channel's level calibration at each step of the last sweep on it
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
        aside = [("Swept on", f"channel {self.source.sweep_channel()}")] if self.on_other_channel() else []
        return [("RBW", text)] + aside + self.cal_readout()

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

    def start_job(self) -> dict:
        """A sweep to take: one step for each center of each range"""
        work, parts = [], {}
        for i, seg in enumerate(self.ranges()):
            nfft = self.seg_nfft(seg)
            centers, keep = plan(seg.start, seg.stop, self.source.fs, nfft)
            parts[i] = []
            work += [(i, seg, float(c), nfft, keep) for c in centers]
        return {"work": work, "at": 0, "parts": parts, "clipped": [], "cals": {}, "of": self.job_of()}

    def advance(self, job: dict, steps: int):
        """The next `steps` steps of the job: the radio retuned to each, the frames' spectra kept"""
        fs, work = self.source.fs, job["work"]
        stop = min(len(work), job["at"] + steps)
        while job["at"] < stop:
            first = work[job["at"]]
            group = [w for w in work[job["at"]:stop] if w[0] == first[0]] # a range at a time
            i, seg, _, nfft, keep = first
            frames = seg.frames or int(self.frames) # type: ignore
            lo = nfft // 2 - keep // 2
            win = windows.window(self.window, nfft)
            aside = self.on_other_channel()
            swept = self.source.sweep([w[2] for w in group], nfft * frames, aside=True) if aside else self.source.sweep([w[2] for w in group], nfft * frames)
            job["clipped"] += self.source.swept_clipped()
            if aside:
                job["cals"].update(self.source.swept_cals())
            for f, x in swept:
                cal = self.source.swept_calibration(f, self.cal_db, self.ext_gain, self.cal_source) if aside else self.calibration() # type: ignore
                db = units.scale_power(fft.mean_power(x, nfft, nfft, win), fs, win, self.unit, *cal) # the frames averaged in power
                levels = self.flatten(db, fs)[lo:lo + keep] # corrected for the whole window
                job["parts"][i].append((f + (np.arange(lo, lo + keep) - nfft // 2) * (fs / nfft), levels))
            job["at"] += len(group)

    def finish_job(self, job: dict) -> tuple[np.ndarray, np.ndarray]:
        """The steps of each range joined, and the ranges: (frequencies, level in the plot's unit); what each bin's width and
        RBW are is kept"""
        fs = self.source.fs
        self._clipped = job["clipped"]
        self._cals = job["cals"]
        out = []
        for i, seg in enumerate(self.ranges()):
            nfft = self.seg_nfft(seg)
            freqs = np.concatenate([f for f, _ in job["parts"][i]])
            levels = np.concatenate([lv for _, lv in job["parts"][i]])
            df, rbw = fs / nfft, units.rbw(fs, nfft, windows.window(self.window, nfft))
            new = np.r_[True, freqs[1:] > np.maximum.accumulate(freqs)[:-1] + df / 2] # where steps overlap, the first one's bins
            freqs, levels = freqs[new], levels[new]
            if seg.band is not None: # the window's bins through the CISPR filter
                bw6 = cispr.band_for(0, seg.band).bw6
                levels = cispr.apply(levels, df, bw6, rbw, units.is_density(self.unit))
                rbw = bw6
            inside = (freqs >= seg.start) & (freqs <= seg.stop)
            out.append((freqs[inside], levels[inside], df, rbw))
        freqs = np.concatenate([p[0] for p in out])
        levels = np.concatenate([p[1] for p in out]) + self.factor(freqs)
        self._widths = np.concatenate([np.full(len(p[0]), p[2]) for p in out])
        self._rbws = np.concatenate([np.full(len(p[0]), p[3]) for p in out])
        return freqs, levels

    def measure(self) -> tuple[np.ndarray, np.ndarray]:
        """One sweep: (frequencies, level in the plot's unit), and what each bin's width and RBW are kept as. The one a job
        finished, or a whole one now"""
        key = self.measured_key()
        if self._failed is not None:
            failed, self._failed = self._failed, None
            raise failed
        if self._ready is not None:
            ready, self._ready = self._ready, None
            self._measured = (key, ready)
            return ready
        if self._measured is not None and self._measured[0] == key:   # drawn again (a redraw): not swept again
            return self._measured[1]
        if not self.source.can_sweep():
            raise ValueError("needs a live radio (-s live)")
        job = self.start_job()
        while job["at"] < len(job["work"]):
            self.advance(job, len(job["work"]))
        self._measured = (key, self.finish_job(job))
        return self._measured[1]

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
    PARTIAL = True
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

    def resample(self, freqs: np.ndarray, row: np.ndarray, whole: bool = True, cols: int | None = None) -> np.ndarray:
        """The sweep's bins on `cols` evenly spaced cells over its range, the strongest bin of each cell, the floor where a
        cell holds none (the gap between segments); a sweep with fewer bins than cells keeps its own"""
        lo, hi = self.span()
        cols = cols or int(self.cols) # type: ignore
        if whole and not self.segmented() and len(freqs) <= cols:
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

    def progress(self, job: dict) -> Frame:
        """The history as it is, and on top of it the row the sweep has made so far: the cells not swept yet at the floor. Only that
        row is sent, as a stand-in (`Image.partial`): the next one takes its place, and the real one in the end"""
        frame = super().progress(job)
        parts = [part for segment in job["parts"].values() for part in segment]
        if not parts or not frame.axes:
            return frame
        freqs = np.concatenate([f for f, _ in parts])
        levels = np.concatenate([lv for _, lv in parts]) + self.factor(freqs)
        width = len(self._rows[-1]) if self._rows else None # the rows it has: what the whole one will be as wide as
        row = self.resample(freqs, levels, whole=False, cols=width)[None, :]
        n = self._rows.maxlen or 1
        lo, hi = self._range if self._range is not None else (float(np.min(row)), float(np.max(row)) + 1.0)
        ax = frame.axes[0]
        old = ax.image
        fmin, fmax = self.freq_span()
        image = Image(encode(row, lo, hi), cmap=self.cmap, scroll=True, rows=n, clear=False, partial=True,
                      span=old.span if old is not None else None)
        ax = dataclasses.replace(ax, xmin=fmin, xmax=fmax, ylabel="time", zmin=lo, zmax=hi, image=image)
        return Frame([ax, *frame.axes[1:]], title=frame.title, readout=frame.readout, table=frame.table)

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
