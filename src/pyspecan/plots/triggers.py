"""The PSD's triggers beyond the gate and the mask, and the density box the Persistence plot and the density trigger share

A trigger decides which of a block's frames reach the traces (a block with none leaves them as they were, like an
analyzer waiting for its trigger). `TriggerMixin` has the sources a real-time analyzer offers besides the power gate and
the frequency mask (`plots.psd.GateMixin`): **periodic** (one frame every period, a timer), **edge** (the level at a
frequency crossing a threshold, rising or falling) and **density** (how often the traces pass through a box of frequency
and level, the density trigger). `Min duration` qualifies the mask, edge and density triggers: the condition has to
last that long, over blocks too, before its frames count (an analyzer's time qualified trigger)
"""
import math
from typing import TYPE_CHECKING

import numpy as np

from ..measure import density as measure_density
from ..measure import trigger
from .frame import RED, Trace, fmt_time
from .parse import fmt_hz, freq_text, hz
from .settings import Setting, parse_time, time_text
from .source import RT, SWEPT

if TYPE_CHECKING: # mixed into a FreqPlot
    from .freq import FreqPlot
    _Host = FreqPlot
else:
    _Host = object

FREE_RUN, GATED, MASK, PERIODIC, EDGE, DENSITY = "free run", "gated", "mask", "periodic", "edge", "density"
TRIGGERS = (FREE_RUN, GATED, MASK, PERIODIC, EDGE, DENSITY)
SOURCES = (MASK, PERIODIC, EDGE, DENSITY) # the ones that choose frames by what they hold, other than the gate

class DensityMixin(_Host):
    """A box of frequency and level, and how often a spectrum's frames pass through it (a trace passes through when a bin
    is inside it or the line to the next bin crosses it). The frequency is centered, blank is no box"""
    BOX_SETTINGS = (
        Setting("dens_freq", "Box freq", "text", default="", coerce=freq_text, hint="off", group="Density",
                help="the centre of the density box, like 1.2M; blank is no box"),
        Setting("dens_bw", "Box width", "text", default="", coerce=freq_text, hint="one bin", group="Density",
                help="the width of the density box"),
        Setting("dens_lo", "Box low", "number", default=-80.0, min=-400.0, max=400.0, step=1, group="Density",
                help="the bottom of the box, in the plot's unit"),
        Setting("dens_hi", "Box high", "number", default=-40.0, min=-400.0, max=400.0, step=1, group="Density",
                help="the top of the box, in the plot's unit"),
    )

    def box(self, n: int) -> tuple[float, float, float, float] | None:
        """(f_lo, f_hi, level_lo, level_hi) of the density box for an n point spectrum, None without one"""
        if not str(self.dens_freq).strip(): # type: ignore
            return None
        c, w = hz(self.dens_freq, 0.0), hz(self.dens_bw, self.source.fs / n) # type: ignore
        lo, hi = sorted((float(self.dens_lo), float(self.dens_hi))) # type: ignore
        return c - w / 2, c + w / 2, lo, hi

    def box_density(self, rows: np.ndarray) -> tuple[float, np.ndarray] | None:
        """(the share of `rows` passing through the box, which do), None without a box"""
        box = self.box(rows.shape[-1])
        if box is None:
            return None
        return measure_density.density(rows, self.bin_freqs(rows.shape[-1]), *box) # type: ignore

    def box_trace(self, n: int) -> list[Trace]:
        box = self.box(n)
        if box is None:
            return []
        a, b, lo, hi = box
        return [Trace(np.array([lo, lo, hi, hi, lo]), np.array([a, b, b, a, a]), color=RED, name="density box", width=1.0)]

    def box_readout(self, got: tuple[float, np.ndarray] | None, total: int) -> list[tuple[str, str]]:
        if got is None:
            return [("Density", "set the box: Box freq")]
        share, hit = got
        return [("Density", f"{100 * share:.1f}% of {total} frames pass through the box")]


class TriggerMixin(DensityMixin):
    """Periodic, edge and density triggers and the time qualification, see the module"""
    SETTINGS = (
        Setting("trig_min", "Min duration", "text", default="", coerce=time_text, hint="any", group="Trigger", when=("trig_mode", "mask", "edge", "density"),
                help="the mask, edge or density condition has to last this long (over blocks too) before its frames count"),
        Setting("trig_period", "Period", "text", default="", coerce=time_text, hint="10m", group="Trigger", when=("trig_mode", "periodic"),
                help="periodic: a frame is taken every period (from the start of each block's first)"),
        Setting("edge_freq", "Edge freq", "text", default="", coerce=freq_text, hint="center", group="Trigger", when=("trig_mode", "edge"),
                help="edge: the frequency whose level is watched"),
        Setting("edge_bw", "Edge width", "text", default="", coerce=freq_text, hint="one bin", group="Trigger", when=("trig_mode", "edge"),
                help="edge: the width around it (the highest level in it is the level)"),
        Setting("edge_level", "Edge level", "number", default=-60.0, min=-400.0, max=400.0, step=1, group="Trigger", when=("trig_mode", "edge"),
                help="edge: the level it crosses, in the plot's unit"),
        Setting("edge_slope", "Edge slope", "select", default="rising", options=("rising", "falling", "either"), group="Trigger", when=("trig_mode", "edge"),
                help="edge: which way it crosses"),
    ) + DensityMixin.BOX_SETTINGS + (
        Setting("dens_pct", "Density %", "number", default=50.0, min=0.0, max=100.0, step=1, group="Trigger", when=("trig_mode", "density"),
                help="density: the share of frames passing through the box"),
        Setting("dens_when", "Density when", "select", default="at least", options=("at least", "under"), group="Trigger", when=("trig_mode", "density"),
                help="density: trigger when the share is at least that, or under it"),
    )

    @property
    def trigger_source(self) -> bool:
        return self.trig_mode in SOURCES # type: ignore

    def reset_trigger(self):
        self._run = 0         # frames the condition has held up to the block's start (time qualification)
        self._wait = 0        # samples before the periodic trigger's next frame
        self._wait_at: tuple = (None, 0) # (block, the wait it started with): drawn again, it starts the same
        self._over: bool | None = None  # whether the edge's level was over its threshold at the last frame
        self._info: list[tuple[str, str]] = []  # what the trigger says, shown in the readout
        self._lines: list[Trace] = []           # what the trigger draws over the spectrum
        self._done: tuple | None = None         # (block, rows) once the block is worked out
        self._q_seen = -2     # the last block counted
        self._qualify = (0, 0, 1) # (frames meeting the condition, frames kept, frames it has to last)

    def changed(self, key):
        super().changed(key) # type: ignore
        self._done = None

    def qualified(self, hit: np.ndarray, frame: int) -> np.ndarray:
        """`hit` (a frame each) with the time qualification applied: a frame of `frame` samples lasts that long"""
        need = math.ceil(parse_time(self.trig_min) * self.source.fs / frame - 1e-9) # type: ignore
        seq = self.source.seq # type: ignore
        run = self._run if seq == self._q_seen + 1 else 0 # a block missed: the run is not known to go on
        keep, self._run = trigger.qualify(hit, need, run)
        self._q_seen = seq
        self._qualify = (int(hit.sum()), int(keep.sum()), need)
        return keep

    def qual_note(self) -> list[tuple[str, str]]:
        if parse_time(self.trig_min) <= 0: # type: ignore
            return []
        seen, kept, need = self._qualify
        return [("Min duration", f"{kept} of {seen} frames last {fmt_time(parse_time(self.trig_min))}" if kept else # type: ignore
                 f"waiting: {seen} frames, none for {fmt_time(parse_time(self.trig_min))} yet" if seen else
                 f"waiting: no frame meets it for {fmt_time(parse_time(self.trig_min))}")] # type: ignore

    def rows_at(self, starts: np.ndarray) -> np.ndarray:
        """(k, nfft) unsmoothed psd rows of the frames starting at the samples `starts` of the block"""
        raise NotImplementedError

    def trigger_rows(self) -> np.ndarray:
        """The rows of this block the trigger source lets through. Worked out once a block (the time qualification and the
        edge keep what came before it)"""
        seq = self.source.seq # type: ignore
        if self._done is not None and self._done[0] == seq:
            return self._done[1]
        rows = {MASK: self.mask_rows, PERIODIC: self.periodic_rows, EDGE: self.edge_rows, # type: ignore
                DENSITY: self.density_rows}[self.trig_mode]()
        self._done = (seq, rows)
        return rows

    def periodic_rows(self) -> np.ndarray:
        n, fs = self.plot_nfft(), self.source.fs # type: ignore
        period = parse_time(self.trig_period) # type: ignore
        self._lines = []
        if period <= 0:
            self._info = [("Periodic", "set the period")]
            return np.empty((0, n))
        x = np.asarray(self.source.samples) # type: ignore
        block = (self.source.epoch, self.source.seq) # type: ignore
        if block != self._wait_at[0]:
            self._wait_at = (block, self._wait)
        starts, self._wait = trigger.periodic_starts(len(x), n, max(1, int(round(period * fs))), self._wait_at[1])
        self._info = [("Periodic", f"{len(starts)} frames, one every {fmt_time(period)}" if len(starts) else
                       f"waiting: no period starts in this block (every {fmt_time(period)})")]
        return self.rows_at(starts) if len(starts) else np.empty((0, n))

    def edge_rows(self) -> np.ndarray:
        rows = self.psd_rows(SWEPT, smooth=False) # type: ignore
        n = rows.shape[-1]
        c = hz(self.edge_freq, self.source.cf) # type: ignore
        w = hz(self.edge_bw, self.source.fs / n) # type: ignore
        level = float(self.edge_level) # type: ignore
        freqs = self.bin_freqs(n) # type: ignore
        sel = (freqs >= c - w / 2) & (freqs <= c + w / 2)
        if not sel.any():
            sel = np.zeros(n, bool)
            sel[int(np.argmin(np.abs(freqs - c)))] = True # a band narrower than a bin: the bin it is in
        self._lines = [Trace(np.array([level, level]), np.array([c - w / 2, c + w / 2]), color=RED, name="edge", width=2.0)]
        if not len(rows):
            self._info = [("Edge", "waiting for samples")]
            return rows
        at = rows[:, sel].max(axis=1)
        need = math.ceil(parse_time(self.trig_min) * self.source.fs / n - 1e-9) # type: ignore
        if need <= 1:
            hit, self._over = trigger.edge_hits(at, level, self.edge_slope, self._over) # type: ignore
            self._qualify = (int(hit.sum()), int(hit.sum()), need)
        else: # not `qualified`: a crossing is one frame, what has to last is the level on the side it went to
            seq = self.source.seq # type: ignore
            run = self._run if seq == self._q_seen + 1 else 0
            hit, crossed, self._over, self._run = trigger.held_edges(at, level, need, self.edge_slope, self._over, run) # type: ignore
            self._q_seen = seq
            self._qualify = (crossed, int(hit.sum()), need)
        self._info = [("Edge", f"{int(hit.sum())} of {len(rows)} frames cross {level:g} {self.unit} {self.edge_slope} at {fmt_hz(c)}" # type: ignore
                       if hit.any() else f"waiting: none of {len(rows)} frames crosses {level:g} {self.unit} {self.edge_slope} at {fmt_hz(c)}")] # type: ignore
        self._info += self.qual_note()
        return rows[hit]

    def density_rows(self) -> np.ndarray:
        rows = self.psd_rows(RT, smooth=False) # type: ignore
        n = self.plot_nfft() # type: ignore
        self._lines = self.box_trace(n)
        got = self.box_density(rows)
        self._info = self.box_readout(got, len(rows))
        if got is None or not len(rows):
            return rows[:0]
        share, passing = got
        pct = float(self.dens_pct) # type: ignore
        ok = 100 * share >= pct if self.dens_when == "at least" else 100 * share < pct # type: ignore
        # the block is one stretch of time: its length counts towards the qualification, and it may be on a block's end
        keep = bool(self.qualified(np.array([ok]), len(self.source.samples))[0]) # type: ignore
        self._info += [("Trigger", f"density {self.dens_when} {pct:g}%: " + ("on" if keep else "waiting"))] + self.qual_note() # type: ignore
        if not keep:
            return rows[:0]
        return rows[passing] if self.dens_when == "at least" and passing.any() else rows # type: ignore
