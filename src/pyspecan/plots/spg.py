import math
import re
from collections import deque

import numpy as np

from ..measure.dual import mean_db
from .base import About, plot
from .frame import BLUE, GREEN, IMAGE, LINE, RED, THREE_D, YELLOW, Axis, Frame, Image, Levels, Surface, Trace, fmt_time
from .freq import FreqPlot
from .parse import ref_level
from .settings import SETTING_CAMERA, SETTING_CMAP, Setting, parse_time
from .source import MODES, RT, SWEPT

MAX_ROWS = 4096 # the most rows a spectrogram keeps
HIST_STEP = 0.5  # dB: the bins of the level histogram a spectrogram keeps of its history
HIST_LO, HIST_HI = -400.0, 400.0 # the levels it counts, the ones past held at the ends


class LevelHistogram:
    """How many bins of a spectrogram's history are at each level, kept row by row (a row in, the oldest out)"""
    def __init__(self):
        self.counts = np.zeros(int((HIST_HI - HIST_LO) / HIST_STEP), dtype=np.int64)

    def _bins(self, rows) -> np.ndarray:
        v = np.asarray(rows, dtype=np.float32).ravel()
        v = v[np.isfinite(v)]
        return np.bincount(np.clip(((v - HIST_LO) / HIST_STEP).astype(np.int64), 0, len(self.counts) - 1),
                           minlength=len(self.counts))

    def add(self, rows):
        self.counts += self._bins(rows)

    def remove(self, rows):
        self.counts -= self._bins(rows)

    def refill(self, rows):
        self.counts[:] = self._bins(rows) if len(rows) else 0

    def levels(self, lo: float, hi: float, edit) -> Levels:
        """The scale to draw: the bins that hold anything (between the first and the last)"""
        nz = np.flatnonzero(self.counts)
        if not len(nz):
            return Levels(lo, hi, edit=edit)
        a, b = nz[0], nz[-1] + 1
        return Levels(lo, hi, start=HIST_LO + a * HIST_STEP, step=HIST_STEP, counts=self.counts[a:b], edit=edit)


def history_value(value) -> int | str:
    """coerce for a spectrogram's History: a number of rows (int), or the time they span (text: 10s, 500ms)"""
    s = str(value).strip()
    if re.fullmatch(r"\d+", s):
        n = int(s)
        if not 1 <= n <= MAX_ROWS:
            raise ValueError(f"History is 1 to {MAX_ROWS} rows, or a time like 10s")
        return n
    if parse_time(s) <= 0:
        raise ValueError(f"{value!r} is not a History: rows (256) or a time (10s, 500ms)")
    return s


def ref_level_or_blank(value) -> str:
    """coerce for a text setting holding a level, or nothing"""
    s = str(value).strip()
    if s:
        float(s)
    return s

def encode(rows: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Levels as colors: lo (and under) 0, hi (and over) 255"""
    return (np.clip((np.asarray(rows, dtype=np.float32) - lo) / (hi - lo), 0.0, 1.0) * 255).astype(np.uint8)


class LevelRange:
    """Color min / max of a time-frequency plot: the levels its colors span, clipped past them. "auto" follows the ref
    level (max) and 10 divisions under it (min). "fit levels" sets both from the history: min at the noise floor, max
    at the strongest peak"""
    ACTIONS = ("fit levels",)
    SETTINGS = (
        Setting("color_min", "Color min", "text", default="auto", coerce=ref_level, hint="auto, level", group="Level",
                help="the level the colors start at, anything weaker is the darkest: 'auto' is the ref level less 10 divisions"),
        Setting("color_max", "Color max", "text", default="auto", coerce=ref_level, hint="auto, level", group="Level",
                help="the level the colors end at, anything stronger is the brightest: 'auto' is the ref level"),
    )

    def fresh_block(self) -> bool:
        """The block has not been drawn yet: a redraw (a setting or marker changed while stopped) adds no row"""
        block = (self.source.epoch, self.source.seq) # type: ignore
        fresh, self._block = block != getattr(self, "_block", None), block
        return fresh

    def level_range(self, values) -> tuple[float, float]:
        """The (min, max) levels the colors span"""
        btm, top = self.y_range(values) # type: ignore
        lo = btm if self.color_min == "auto" else float(self.color_min) # type: ignore
        hi = top if self.color_max == "auto" else float(self.color_max) # type: ignore
        if hi <= lo: # one typed past the other: keep the typed one, a division beyond it
            div = float(self.scale_div) # type: ignore
            lo, hi = (hi - div, hi) if self.color_min == "auto" else (lo, lo + div) # type: ignore
        return lo, hi

    def history_levels(self) -> np.ndarray | None:
        """The levels of the rows kept (what "fit levels" fits)"""
        raise NotImplementedError()

    def act(self, action):
        if action == "fit levels":
            rows = self.history_levels()
            v = None if rows is None else np.asarray(rows, dtype=np.float32)
            v = None if v is None else v[np.isfinite(v)]
            if v is None or not v.size:
                raise ValueError("nothing to fit yet: step or play first")
            lo, hi = float(np.floor(np.percentile(v, 2))), float(np.ceil(v.max()))
            self.set("color_min", f"{lo:g}") # type: ignore
            self.set("color_max", f"{max(hi, lo + 1):g}") # type: ignore
        else:
            super().act(action) # type: ignore


class _Spectrogram(LevelRange, FreqPlot):
    """Spectrogram, newest on top. Subclasses pick how the block is reduced. The rows are kept in dB, so a change of
    level range colors the history again instead of clearing it. The y axis is time back from the newest row: a row is
    the time between two renders (a block, or "Update every" of them), measured on the stream when the source says
    where its blocks are. History is a number of rows, or the time they are to span"""
    FEATURES = frozenset({IMAGE})
    ACTIONS = LevelRange.ACTIONS
    SETTINGS = FreqPlot.SETTINGS + LevelRange.SETTINGS + (
        SETTING_CMAP,
        Setting("max_count", "History", "text", default=256, coerce=history_value, group="Display", hint="rows or time",
                help=f"what the spectrogram keeps: a number of rows (up to {MAX_ROWS}), or the time they span, like 10s or 500ms"),
    )

    def reset(self):
        super().reset()
        self._clear = True # tell the view to drop its history
        self._rows: deque = deque(maxlen=self.history_rows()) # the rows shown, in dB, oldest first
        self._hist = LevelHistogram() # of the rows' levels
        self._range = None # the (min, max) levels the view's history is colored for
        self._dt = None   # seconds a row spans (smoothed), and where the last row's block started
        self._at = None
        self._block = None
        self._long = 0    # steps in a row far longer than a row

    def changed(self, key):
        super().changed(key)
        if key == "max_count":
            self._resize()

    def row_time(self) -> float:
        """Seconds between this row and the last: the stream position's step when the source says it, else a block"""
        src = self.source
        fs = src.fs or 1.0
        at = src.index
        step = (at - self._at[0]) / fs if at is not None and self._at is not None and self._at[1] == src.epoch and at > self._at[0] else None
        self._at = (at, src.epoch) if at is not None else None
        if step is None:
            step = len(src.samples) / fs if len(src.samples) else 0.0
        # one long step is a gap (paused, or another tab shown), not a row's time; a few in a row are the new pace
        self._long = self._long + 1 if self._dt and step > 4 * self._dt else 0
        if 0 < self._long < 3:
            step = 0.0
        if step > 0:
            self._dt = step if self._dt is None else 0.8 * self._dt + 0.2 * step # steady against a skipped block
        return self._dt or 0.0

    def history_rows(self) -> int:
        """The rows kept: as many as asked, or the time asked over the time a row spans"""
        h = self.max_count
        if isinstance(h, int):
            return h
        dt = getattr(self, "_dt", None)
        return MAX_ROWS if not dt else int(min(MAX_ROWS, max(1, math.ceil(parse_time(h) / dt))))

    def _resize(self):
        """Keep the history at history_rows(), the newest rows: a change sends the view the whole history again"""
        n = self.history_rows()
        rows = getattr(self, "_rows", None)
        if rows is None or rows.maxlen == n:
            return
        # a History in time moves with the row time: only follow it past 5%, so a jittering source does not resend
        if not isinstance(self.max_count, int) and rows.maxlen and abs(n - rows.maxlen) <= 0.05 * rows.maxlen:
            return
        self._rows = deque(rows, maxlen=n)
        self._hist.refill(np.asarray(self._rows))
        self._clear = True

    def raw_rows(self) -> np.ndarray:
        """The new rows of this tick (k, nfft), in dB, before the vbw"""
        raise NotImplementedError()

    def freq_span(self) -> tuple[float, float]:
        """The frequencies the rows span: the tuned span, a sweep's own"""
        return self.source.freq_range()

    def extra_readout(self) -> list[tuple[str, str]]:
        """What a plot adds to the readout"""
        return []

    def history_levels(self):
        return np.asarray(self._rows) if self._rows else None

    def render(self):
        raw = self.raw_rows()
        if not len(raw):
            return None
        fresh = self.fresh_block() or not self._rows
        dt = (self.row_time() if fresh else self._dt or 0.0) / len(raw)
        self._resize()
        n = self._rows.maxlen or 0 # always set
        raw = raw[-n:]
        self.last = raw[-1] # what markers measure
        rows = self.smooth(raw)
        if self._rows and len(self._rows[0]) != rows.shape[-1]: # the fft size changed
            self._rows.clear()
            self._hist.refill([])
            self._clear = True
        for row in rows.astype(np.float16) if fresh else (): # a tenth of a dB is plenty for a color
            if len(self._rows) == n:
                self._hist.remove(self._rows[0])
            self._rows.append(row)
            self._hist.add(row)
        lo, hi = self.level_range(rows)
        full = self._clear or not fresh or self._range != (lo, hi) # new levels, or a redraw: the whole history again
        self._range = (lo, hi)
        data = encode(np.asarray(self._rows) if full else rows, lo, hi)
        self._clear = False
        fmin, fmax = self.freq_span()
        frame = Frame([Axis(
            xmin=fmin, xmax=fmax, xfmt="freq", ylabel="time", zmin=lo, zmax=hi,
            image=Image(data, cmap=self.cmap, scroll=True, rows=n, clear=full, span=n * dt if dt > 0 else None),
            levels=self._hist.levels(lo, hi, ("color_min", "color_max")),
        )], title=self.TITLE, readout=self.rbw_readout(rows.shape[-1]) + [("History", f"{n} rows, {fmt_time(n * dt)}" if dt > 0 else f"{n} rows")] + self.extra_readout())
        self.apply_markers(frame)
        return frame

@plot("Spectrogram")
class SPG(_Spectrogram):
    """One row per refresh: the last swept frame of the block, the trace the PSD plot draws"""
    TITLE = "Spectrogram"
    CATEGORY = "Time-frequency"
    ABOUT = About(
        data="One PSD row per refresh (the block's last frame), smoothed by the VBW, scaled to the level "
             'range',
        shows='Frequency across, time downward (newest on top), level as color; markers as vertical '
              'lines, found signals boxed',
        use=(
            'Watch signals come and go',
            'Measure burst lengths and repetition',
            'See frequency drift, sweeps and hops',
        ),
        cost=0.21,
    )

    def raw_rows(self):
        return self.psd_rows(SWEPT, smooth=False, last=True)

@plot("RT Spectrogram")
class RTSPG(_Spectrogram):
    """One row per block: the mean of its overlapped (realtime) frames"""
    TITLE = "RT Spectrogram"
    CATEGORY = "Time-frequency"
    ABOUT = About(
        data='One row per block: the mean of all its overlapped (realtime) frames, so nothing between '
             'refreshes is missed',
        shows='Frequency across, time downward (newest on top), level as color',
        use=('Watch activity without gaps between refreshes', 'See short events a swept spectrogram can skip'),
        cost=0.51,
    )

    def raw_rows(self):
        rows = self.psd_rows(RT, smooth=False)
        return mean_db(rows)[None] if len(rows) else rows

@plot("3D Spectrogram")
class SPG3D(LevelRange, FreqPlot):
    """A waterfall in 3d: the last rows as lines over frequency (x), age (y) and level (z), newest in front.
    Markers measure the newest row, channel bands lie on the floor"""
    TITLE = "3D Spectrogram"
    CATEGORY = "Time-frequency"
    ABOUT = About(
        data='The last PSD rows (reduced by a peak detector), kept as a history',
        shows='Each row as a line over frequency (x), age (y) and level (z), newest in front, channel bands on the floor; '
              'optionally the peak ridge (back wall), the track of the strongest bin (floor) and a level plane. Drag to turn it, '
              'double click to go back to the camera',
        use=("See how a spectrum's shape changes over time at a glance", 'Present a classic waterfall',
             'Look along time (side) or frequency (front) from a camera preset', 'Cut the waterfall with a level plane to see what stands over a threshold'),
        cost=0.48,
    )
    FEATURES = frozenset({LINE, THREE_D})
    ACTIONS = LevelRange.ACTIONS
    SETTINGS = FreqPlot.SETTINGS + LevelRange.SETTINGS + (
        Setting("framing", "Rows", "select", default=SWEPT, options=MODES, reset=True, group="Display",
                help="swept: the last frame of each refresh, rt: the mean of the block's overlapped frames"),
        Setting("max_count", "History", "int", default=32, min=2, max=256, reset=True, group="Display", hint="rows"),
        Setting("points", "Points", "int", default=256, min=16, max=4096, step=64, group="Display", advanced=True,
                help="display points per row (peak detector)"),
        SETTING_CAMERA,
        Setting("ridge", "Peak ridge", "check", default=False, group="Guides",
                help="draw each frequency's highest level over the history on the back wall (green)"),
        Setting("shadow", "Peak track", "check", default=False, group="Guides",
                help="draw the frequency of each row's strongest bin against its age on the floor (red): a carrier's drift"),
        Setting("plane", "Level plane", "text", default="", coerce=ref_level_or_blank, hint="level", group="Guides",
                help="a flat grid at this level (dB) cutting the waterfall: what stands above it is over the threshold"),
    )

    def reset(self):
        super().reset()
        self.rows: deque = deque(maxlen=self.max_count) # (x, y) of the reduced rows, newest first

    def history_levels(self):
        return np.array([y for _, y in self.rows]) if self.rows else None

    def guides(self, btm: float, top: float, fmin: float, fmax: float) -> list[Trace]:
        """The ridge (each frequency's maximum over the history, on the back wall), the track of each row's strongest bin on the
        floor, and the level plane (a grid of lines at one level)"""
        out: list[Trace] = []
        grid = np.array([y for _, y in self.rows])
        xs = next((x for x, _ in self.rows if x is not None), None)
        if xs is None:
            xs = fmin + np.arange(grid.shape[1]) * ((fmax - fmin) / grid.shape[1])
        back = float(self.max_count - 1) # type: ignore
        if self.ridge: # type: ignore
            out.append(Trace(np.full(grid.shape[1], back), xs, z=np.clip(grid.max(axis=0), btm, top), name="ridge", color=GREEN, width=2.0))
        if self.shadow: # type: ignore
            ages = np.arange(len(grid), dtype=float)
            out.append(Trace(ages, xs[np.argmax(grid, axis=1)], z=np.full(len(grid), btm), name="track", color=RED, width=2.0))
        if self.plane: # type: ignore
            z = float(np.clip(float(self.plane), btm, top)) # type: ignore
            for k in range(5):
                f = fmin + (fmax - fmin) * k / 4
                a = back * k / 4
                out.append(Trace(np.array([0.0, back]), np.array([f, f]), z=np.array([z, z]), name=f"pf{k}", color=RED, alpha=0.5, width=1.0))
                out.append(Trace(np.array([a, a]), np.array([fmin, fmax]), z=np.array([z, z]), name=f"pa{k}", color=RED, alpha=0.5, width=1.0))
        return out

    def plane_readout(self) -> list[tuple[str, str]]:
        """How much of the newest row stands above the level plane"""
        if not self.plane or not self.rows: # type: ignore
            return []
        y = self.rows[0][1]
        return [("Over plane", f"{float(np.mean(y > float(self.plane))) * 100:.1f}% of the newest row above {float(self.plane):g} dB")] # type: ignore

    def render(self):
        raw = self.psd_rows(self.framing, smooth=False, last=self.framing == SWEPT) # swept uses one frame
        if not len(raw):
            return None
        self.last = last = raw[-1] if self.framing == SWEPT else mean_db(raw)
        x, y = self.reduced(self.smooth(last), self.points)
        if self.rows and len(self.rows[0][1]) != len(y): # the fft size changed
            self.rows.clear()
        if self.fresh_block() or not self.rows:
            self.rows.appendleft((x, y))
        btm, top = self.level_range(last)
        fmin, fmax = self.source.freq_range()
        traces = []
        for age in range(len(self.rows) - 1, -1, -1): # oldest (at the back) first, the newest drawn last
            rx, ry = self.rows[age]
            if rx is None:
                rx = fmin + np.arange(len(ry)) * ((fmax - fmin) / len(ry))
            newest = age == 0
            traces.append(Trace(np.full(len(ry), float(age)), rx, z=np.clip(ry, btm, top), name=f"r{age}",
                                color=YELLOW if newest else BLUE, width=1.5 if newest else 1.0,
                                alpha=1.0 if newest else max(0.15, 0.8 * (1 - age / self.max_count))))
        traces += self.guides(btm, top, fmin, fmax)
        frame = Frame([Axis(
            xmin=fmin, xmax=fmax, xfmt="freq", ymin=0, ymax=self.max_count - 1, zmin=btm, zmax=top,
            ylabel="rows ago", projection="3d", aspect=(2.0, 1.2, 0.7), traces=traces, camera=self.camera, # type: ignore
        )], title=self.TITLE, readout=self.rbw_readout(len(last)) + self.plane_readout())
        self.apply_markers(frame)
        return frame

@plot("Surface Spectrogram")
class SurfaceSpectrogram(LevelRange, FreqPlot):
    """A 3d surface spectrogram: the spectrogram as a solid surface over frequency (x) and age (y), its height and its
    color the level, newest in front. Turn it to look along the time or the frequency axis. Channel bands lie on the
    floor, markers measure the newest row"""
    TITLE = "Surface Spectrogram"
    CATEGORY = "Time-frequency"
    ABOUT = About(
        data='The last PSD rows (reduced by a peak detector) joined into a surface',
        shows='A solid surface over frequency and age, its height and color the level. Pick a camera (top is a spectrogram seen from above) '
              'or drag to turn it',
        use=(
            'See the spectral detail of a changing signal as a landscape',
            'Compare peaks and floor across time from any angle',
        ),
        cost=0.41,
    )
    FEATURES = frozenset({THREE_D})
    ACTIONS = LevelRange.ACTIONS
    SETTINGS = FreqPlot.SETTINGS + LevelRange.SETTINGS + (
        SETTING_CMAP,
        Setting("framing", "Rows", "select", default=SWEPT, options=MODES, reset=True, group="Display",
                help="swept: the last frame of each refresh, rt: the mean of the block's overlapped frames"),
        Setting("max_count", "History", "int", default=64, min=4, max=512, reset=True, group="Display", hint="rows"),
        SETTING_CAMERA,
        Setting("points", "Points", "int", default=192, min=16, max=2048, step=32, reset=True, group="Display", advanced=True,
                help="cells across the frequency axis (peak detector)"),
    )

    def reset(self):
        super().reset()
        self.rows: deque = deque(maxlen=self.max_count) # reduced rows in dB, newest first

    def history_levels(self):
        return np.array(self.rows) if self.rows else None

    def render(self):
        raw = self.psd_rows(self.framing, smooth=False, last=self.framing == SWEPT) # swept uses one frame
        if not len(raw):
            return None
        self.last = last = raw[-1] if self.framing == SWEPT else mean_db(raw)
        _, y = self.reduced(self.smooth(last), self.points)
        if self.rows and len(self.rows[0]) != len(y):
            self.rows.clear()
        if self.fresh_block() or not self.rows:
            self.rows.appendleft(y)
        btm, top = self.level_range(last)
        fmin, fmax = self.source.freq_range()
        grid = np.array(self.rows) # (age, cols), age 0 the newest: row 0 at y = 0, in front
        data = encode(grid, btm, top)
        frame = Frame([Axis(
            xmin=fmin, xmax=fmax, xfmt="freq", ymin=0, ymax=max(len(self.rows) - 1, 1), zmin=btm, zmax=top,
            ylabel="rows ago", projection="3d", aspect=(2.0, 1.4, 0.7), surface=Surface(data, self.cmap), camera=self.camera, # type: ignore
        )], title=self.TITLE, readout=self.rbw_readout(len(last)))
        self.apply_markers(frame)
        return frame
