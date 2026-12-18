"""Traces of a spectrum plot: hold traces, the analyzer style trace modes (write, average, holds, view) and a stored
reference to compare against"""

import numpy as np

from ..measure import Averager, detector, quasipeak
from .frame import BLUE, GREEN, RED, YELLOW, Axis, Frame, Marker, Trace
from .freq import FreqPlot
from .parse import fmt_hz
from .settings import Setting
from .zoom import ZoomMixin


class HoldMixin:
    """Min / max hold traces"""
    SETTINGS = (
        Setting("show_max", "Max hold", "check", default=True, group="Trace"),
        Setting("show_min", "Min hold", "check", default=True, group="Trace"),
    )

    def reset_hold(self):
        self._max = self._min = None

    def changed(self, key):
        super().changed(key) # type: ignore
        if key == "show_max":
            self._max = None # restart the hold when toggled
        elif key == "show_min":
            self._min = None

    def hold(self, rows: np.ndarray):
        """Fold (k, n) rows into the holds"""
        if not len(rows):
            return
        hi, lo = rows.max(axis=0), rows.min(axis=0)
        if self._max is None or len(self._max) != len(hi):
            self._max = hi.copy()
        else:
            np.maximum(self._max, hi, out=self._max)
        if self._min is None or len(self._min) != len(lo):
            self._min = lo.copy()
        else:
            np.minimum(self._min, lo, out=self._min)

    def hold_traces(self, x=None) -> list[Trace]:
        out = []
        if self.show_max and self._max is not None: # type: ignore
            out.append(Trace(self._max, x, color=RED, name="max"))
        if self.show_min and self._min is not None: # type: ignore
            out.append(Trace(self._min, x, color=BLUE, name="min"))
        return out


WRITE, AVERAGE, MAX_HOLD, MIN_HOLD, VIEW, BLANK = "clear/write", "average", "max hold", "min hold", "view", "blank"
QUASI_PEAK, CISPR_AVG = "quasi-peak", "cispr average"
TRACE_MODES = (WRITE, AVERAGE, MAX_HOLD, MIN_HOLD, VIEW, BLANK, QUASI_PEAK, CISPR_AVG)
WEIGHTED = {QUASI_PEAK: "quasi-peak", CISPR_AVG: "average"} # the modes that weigh the rows over time (measure.quasipeak)
TRACE_COLORS = (YELLOW, RED, BLUE, GREEN)
TRACE_DEFAULTS = (WRITE, MAX_HOLD, MIN_HOLD, BLANK) # what the PSD had before traces: live, max hold, min hold

class _TraceState:
    """What one trace holds: `data` full resolution, `smoothed` when it went through the vbw already (the holds fold
    smoothed rows, as an analyzer's video filter sits ahead of its trace detector)"""
    def __init__(self):
        self.data: np.ndarray | None = None
        self.smoothed = False
        self.avg: Averager | None = None
        self.weight: quasipeak.Weighting | None = None

class TraceMixin:
    """Spectrum analyzer style traces: N_TRACES of them, each in a mode of its own and a color of its own

    clear/write: the newest row. average: the rows averaged (the "avg" kind over "avg_count" rows). max / min hold:
    the highest / lowest of every row since the mode was picked. quasi-peak and cispr average: each bin weighed over the
    rows' time with a CISPR band's time constants (`measure.quasipeak`; the band is "cispr_band"). view: frozen, keeps
    showing what it had.
    blank: not shown (what it had is kept, "view" shows it again). Picking a mode other than view / blank starts
    the trace over.

    Markers, measurements, "store ref" and trace math read the "marker_trace". Traces are reduced to display points
    by the detector, only what is drawn: markers read full resolution."""
    N_TRACES = len(TRACE_COLORS)
    SETTINGS = tuple(
        Setting(f"t{i}_mode", f"Trace {i}", "select", default=TRACE_DEFAULTS[i - 1], options=TRACE_MODES, group="Trace",
                help=f"what trace {i} shows: clear/write the newest, average, max / min hold, view (frozen), blank (hidden)")
        for i in range(1, len(TRACE_COLORS) + 1)
    ) + (
        Setting("marker_trace", "Marker trace", "select", default="1", options=tuple(str(i) for i in range(1, len(TRACE_COLORS) + 1)),
                group="Trace", help="the trace markers, measurements, store ref and trace math read"),
        Setting("avg", "Average", "select", default="power", options=("power", "log", "exp"), group="Trace",
                help="how the average traces average: power (mean in linear power), log (mean of dB), exp (exponential)"),
        Setting("avg_count", "Avg count", "int", default=10, min=1, max=10000, help="rows the average traces average", group="Trace"),
        Setting("cispr_band", "CISPR band", "select", default="auto", options=("auto", *quasipeak.NAMES), group="Trace",
                advanced=True, reset=True,
                help="the time constants of the quasi-peak and cispr average traces: A (9-150 kHz), B (0.15-30 MHz), C/D (30 MHz up), "
                     "auto from the center frequency"),
        Setting("detector", "Detector", "select", default="peak", options=detector.MODES, help="how bins are reduced to display points",
                group="Trace", advanced=True),
        Setting("points", "Points", "int", default=1001, min=0, max=65536, step=100, hint="0 = all bins", help="display points, 0 for every bin",
                group="Trace", advanced=True),
    )

    @classmethod
    def migrate(cls, settings: dict) -> dict:
        """The settings of before traces: show_max / show_min (traces 2 and 3) and avg "off" or a kind (trace 1)"""
        out = dict(settings)
        for old, key, mode in (("show_max", "t2_mode", MAX_HOLD), ("show_min", "t3_mode", MIN_HOLD)):
            if old in out:
                on = out.pop(old)
                on = on.strip().lower() in ("1", "true", "yes", "on") if isinstance(on, str) else bool(on)
                out.setdefault(key, mode if on else BLANK)
        if out.get("avg") == "off":
            del out["avg"]
        elif out.get("avg") in ("power", "log", "exp") and "t1_mode" not in out and "marker_trace" not in out:
            out["t1_mode"] = AVERAGE # an average then was of the live trace
        return super().migrate(out) # type: ignore

    def restart_trace(self, i: int):
        """Start trace `i` (from 0) over: a hold or an average begins again with the next row"""
        if not 0 <= i < self.N_TRACES:
            raise ValueError(f"trace is 1 to {self.N_TRACES}")
        self._traces[i] = _TraceState()

    def reset_traces(self):
        self._traces = [_TraceState() for _ in range(self.N_TRACES)]

    def mode(self, i: int) -> str:
        """Trace i's mode, i from 0"""
        return getattr(self, f"t{i + 1}_mode")

    def changed(self, key):
        super().changed(key) # type: ignore
        if key.startswith("t") and key.endswith("_mode") and key[1:-5].isdigit():
            i = int(key[1:-5]) - 1
            if self.mode(i) not in (VIEW, BLANK): # view / blank keep what it had, anything else starts over
                self._traces[i] = _TraceState()
        elif key in ("avg", "avg_count"):
            for i, t in enumerate(self._traces):
                if self.mode(i) == AVERAGE:
                    self._traces[i] = _TraceState()
        elif key == "cispr_band":
            for i, t in enumerate(self._traces):
                if self.mode(i) in WEIGHTED:
                    self._traces[i] = _TraceState()

    def fold(self, raw: np.ndarray):
        """Fold the block's (k, n) unsmoothed rows into the traces"""
        smoothed = None
        n = raw.shape[-1]
        for i, t in enumerate(self._traces):
            mode = self.mode(i)
            if mode in (VIEW, BLANK):
                if t.data is not None and len(t.data) != n: # another FFT size: what it held no longer fits
                    self._traces[i] = _TraceState()
                continue
            if t.data is not None and len(t.data) != n:
                t = self._traces[i] = _TraceState()
            if mode == WRITE:
                t.data, t.smoothed = raw[-1], False
            elif mode == AVERAGE:
                if t.avg is None:
                    t.avg = Averager(self.avg, self.avg_count) # type: ignore
                t.data, t.smoothed = t.avg.update(raw), False
            elif mode in WEIGHTED:
                if t.weight is None or t.weight.dt != self.row_dt() or t.weight.band != self.cispr():
                    t.weight = quasipeak.Weighting(WEIGHTED[mode], self.cispr(), self.row_dt())
                t.data, t.smoothed = t.weight.update(raw), False
            else:
                if smoothed is None:
                    smoothed = self.smooth(raw) # type: ignore
                row = smoothed.max(axis=0) if mode == MAX_HOLD else smoothed.min(axis=0)
                if t.data is None:
                    t.data = row.copy()
                else:
                    (np.maximum if mode == MAX_HOLD else np.minimum)(t.data, row, out=t.data)
                t.smoothed = True

    def row_dt(self) -> float:
        """Seconds between the rows folded into the traces: the frames of a block are back to back"""
        return self.plot_nfft() / self.source.fs # type: ignore

    def cispr(self) -> quasipeak.Band:
        """The CISPR band the weighted traces use (the one the center frequency is in, with "auto")"""
        return quasipeak.band_for(self.source.cf, self.cispr_band) # type: ignore

    def weight_readout(self) -> list[tuple[str, str]]:
        """The band the quasi-peak and cispr average traces use, and a note when the RBW is not the one it asks for"""
        if not any(self.mode(i) in WEIGHTED for i in range(self.N_TRACES)):
            return []
        band = self.cispr()
        ratio = self.bin_rbw() / band.rbw # type: ignore
        note = "" if 0.5 <= ratio <= 2 else f", RBW is {fmt_hz(self.bin_rbw())} not {fmt_hz(band.rbw)}" # type: ignore
        return [("CISPR", f"band {band.name}{note}")]

    def trace_data(self, i: int) -> np.ndarray | None:
        """Trace i at full resolution, as measured (unsmoothed for clear/write and average), None when it has nothing"""
        return self._traces[i].data

    def trace_shown(self, i: int) -> np.ndarray | None:
        """Trace i at full resolution as drawn: through the vbw"""
        t = self._traces[i]
        if t.data is None:
            return None
        return t.data if t.smoothed else self.smooth(t.data) # type: ignore

    def marker_index(self) -> int:
        return int(self.marker_trace) - 1 # type: ignore

    def trace_list(self) -> list[Trace]:
        """The traces to draw, full resolution: the higher numbers under the lower ones, and the marker trace on top
        (last, views read the last trace under the mouse)"""
        mk = self.marker_index()
        order = [i for i in reversed(range(self.N_TRACES)) if i != mk] + [mk]
        out = []
        for i in order:
            y = self.trace_shown(i)
            if y is not None and self.mode(i) != BLANK:
                out.append(Trace(y, color=TRACE_COLORS[i], name=f"t{i + 1}"))
        return out

    def shrink(self, traces: list[Trace]) -> list[Trace]:
        """Pass traces through the detector, only what is displayed is reduced. A reduced trace gets the
        frequency of each group's center as x, so it lines up with the markers (which use bin frequencies)"""
        for t in traces:
            if t.x is None:
                t.x, t.y = self.reduce_drawn(t.y) # type: ignore
        return traces

    def reduce_drawn(self, y: np.ndarray) -> tuple[np.ndarray | None, np.ndarray]:
        """`y` as it is drawn: through the detector, a zoomed plot's points spent on its window"""
        if isinstance(self, ZoomMixin):
            return self.reduced_view(y, self.points, self.detector) # type: ignore
        return self.reduced(y, self.points, self.detector) # type: ignore

    def avg_readout(self) -> list[tuple[str, str]]:
        """How far along the average traces are: "Avg" for one, "T2 avg" ... for several"""
        avgs = [(i, t.avg) for i, t in enumerate(self._traces) if self.mode(i) == AVERAGE and t.avg is not None]
        if self.avg_count <= 1: # type: ignore
            return []
        return [("Avg" if len(avgs) == 1 else f"T{i + 1} avg", f"{a.n}/{self.avg_count} ({self.avg})") for i, a in avgs] # type: ignore


REF_COLOR = "#a0a0a0"
FLOOR = -300.0 # where a reference has no value (outside the span it was stored over)

class RefMixin:
    """A stored reference trace drawn under the live one, and trace math against it (live - ref, in dB, on an axis of
    its own). "store ref" keeps the live trace (averaged and smoothed, full resolution) with its frequencies, so a
    retune or another FFT size still lines it up; a change of level unit drops it"""
    ACTIONS = ("store ref", "clear ref")
    SETTINGS = (
        Setting("ref_show", "Show ref", "check", default=True, group="Reference", help="draw the stored reference trace"),
        Setting("math", "Trace math", "select", default="off", options=("off", "live - ref"), group="Reference",
                help="live - ref: the difference in dB under the spectrum"),
    )

    def act(self, action):
        if action == "store ref":
            if self.last is None: # type: ignore
                raise ValueError("nothing to store yet: step or play first")
            n = len(self.last) # type: ignore
            shown = getattr(self, "last_shown", None) # as drawn: a hold went through the vbw already
            shown = self.smooth(self.last) if shown is None else shown # type: ignore
            self.ref = (self.bin_freqs(n), np.array(shown, copy=True), self.unit) # type: ignore
        elif action == "clear ref":
            self.ref = None
        else:
            super().act(action) # type: ignore

    def ref_on(self, n: int) -> np.ndarray | None:
        """The reference on the current n bins (FLOOR where it was not stored), None without one"""
        ref = getattr(self, "ref", None)
        if ref is None:
            return None
        if ref[2] != self.unit: # type: ignore
            self.ref = None
            return None
        return np.interp(self.bin_freqs(n), ref[0], ref[1], left=FLOOR, right=FLOOR) # type: ignore

    def ref_frame(self, frame: Frame, live: np.ndarray):
        """Add the reference trace to the frame's first axis and, with trace math, the difference axis below it"""
        rf = self.ref_on(len(live))
        if rf is None:
            if self.math != "off": # type: ignore
                frame.readout.append(("Trace math", "store a reference first"))
            return
        ax = frame.axes[0]
        xr, yr = self.reduce_drawn(rf) # type: ignore
        xr = self.bin_freqs(len(live)) if xr is None else xr # type: ignore
        keep = yr > FLOOR + 1
        if self.ref_show: # type: ignore
            ax.traces.insert(0, Trace(yr[keep], xr[keep], color=REF_COLOR, name="ref", width=1.0))
        if self.math == "live - ref": # type: ignore
            _, yl = self.reduce_drawn(live) # type: ignore
            d = (yl - yr)[keep]
            lim = max(3.0, float(np.ceil(np.max(np.abs(d)) * 1.2))) if len(d) else 3.0
            frame.axes.append(Axis(xmin=ax.xmin, xmax=ax.xmax, xfmt="freq", ymin=-lim, ymax=lim, ylabel="live - ref (dB)",
                                   traces=[Trace(d, xr[keep], color=GREEN, name="diff")],
                                   markers=[Marker(0.0, 0.0, "", REF_COLOR, kind="hline")]))
            if len(d):
                frame.readout.append(("live - ref", f"mean {d.mean():+.2f}, max {d.max():+.2f}, min {d.min():+.2f} dB"))


class NoiseMixin:
    """Noise correction: "store noise" keeps the marker trace as the analyzer's own noise (terminate the input, average
    trace 1 for a while), and with `noise_corr` on, the measurements that integrate power (channel power, ACPR, OBW, the
    noise density) subtract it bin by bin in linear power first, so a signal near the floor does not read high. The drawn
    traces stay as measured. Where the signal is under the noise it is held 20 dB under what was measured, and the
    readout says how far above the noise the strongest bin is: close to 0 dB means the correction cannot be trusted"""
    ACTIONS = ("store noise", "clear noise")
    noise = None # (frequencies, linear density, unit) once stored
    SETTINGS = (
        Setting("noise_corr", "Noise correction", "check", default=False, group="Reference",
                help="subtract the stored noise from the power measurements (store noise with the input terminated)"),
    )

    def act(self, action):
        if action == "store noise":
            if self.last is None: # type: ignore
                raise ValueError("nothing to store yet: step or play first")
            lin = FreqPlot.density_lin(self, np.asarray(self.last)) # type: ignore
            self.noise = (self.bin_freqs(len(lin)), np.array(lin, copy=True), self.unit) # type: ignore
        elif action == "clear noise":
            self.noise = None
        else:
            super().act(action) # type: ignore

    def noise_on(self, n: int) -> np.ndarray | None:
        """The stored noise density on the current n bins, None without it, with a change of unit (its calibration) or
        correction off"""
        noise = getattr(self, "noise", None)
        if noise is None or not self.noise_corr: # type: ignore
            return None
        if noise[2] != self.unit: # type: ignore
            self.noise = None
            return None
        return np.interp(self.bin_freqs(n), noise[0], noise[1]) # type: ignore

    def density_lin(self, y_db):
        lin = super().density_lin(y_db) # type: ignore
        noise = self.noise_on(np.asarray(y_db).shape[-1])
        if noise is None:
            return lin
        return np.maximum(lin - noise, lin * 0.01)

    def noise_readout(self) -> list[tuple[str, str]]:
        if not self.noise_corr: # type: ignore
            return []
        if getattr(self, "noise", None) is None:
            return [("Noise correction", "on, but no noise stored: terminate the input, then store noise")]
        out = [("Noise correction", "on")]
        noise = self.noise_on(len(self.last)) if self.last is not None else None # type: ignore
        if noise is not None:
            lin = FreqPlot.density_lin(self, np.asarray(self.last)) # type: ignore
            margin = float(10 * np.log10(np.max(lin / np.maximum(noise, 1e-300))))
            out.append(("Over the noise", f"{margin:.1f} dB at most" + (" (the correction is not reliable)" if margin < 3 else "")))
        return out
