import dataclasses
from typing import TYPE_CHECKING

import numpy as np

from .. import settings
from ..measure import detector, trigger, units, windows
from ..measure.dual import mean_db
from ..measure.flatness import Flatness
from ..utils import fft
from .base import About, plot
from .frame import BLUE, GREEN, RED, Axis, Band, Frame, Marker, Trace, fmt_time
from .freq import FreqPlot, to_psd
from .parse import fmt_hz, limit_points, limit_text, ref_level
from .reduce import envelope
from .settings import Setting, parse_time, time_text
from .source import SWEPT
from .traces import BLANK, TRACE_COLORS, WRITE, NoiseMixin, RefMixin, TraceMixin
from .triggers import FREE_RUN, GATED, MASK, TRIGGERS, TriggerMixin
from .zoom import ZOOM_SETTINGS, ZoomMixin

ZOOM_COLOR = "#4dd0e1" # the trace of a zoom window's own, finer FFT

if TYPE_CHECKING: # mixed into a FreqPlot
    _GateHost = FreqPlot
else:
    _GateHost = object

class GateMixin(TriggerMixin, _GateHost):
    """A gated spectrum: only the frames inside the gate count, so a bursty signal's spectrum is not diluted by the
    time it is off (and the off time's noise is not averaged in). The gate opens on the samples' power (dBFS, smoothed
    over nfft / 16) reaching a level: `gate_delay` after it rises, for `gate_length` (blank: until it falls). The frames
    are the back to back FFT frames that fit inside each opening of this block; a block with none leaves the traces as
    they were, like an analyzer waiting for its trigger. A time axis under the spectrum shows the power, the level (a
    line to drag) and the open spans"""
    SETTINGS = (
        Setting("trig_mode", "Trigger", "select", default=FREE_RUN, options=TRIGGERS, reset=True, group="Trigger",
                help="free run: every frame; gated: only the frames while the power is over the gate level; mask: only the "
                     "frames that break the frequency mask; periodic: a frame every period; edge: the frames where the level at a "
                     "frequency crosses a level; density: when the traces pass through a box of frequency and level often enough"),
        Setting("mask", "Mask", "text", default="", coerce=limit_text, hint="freq:level, 1M:-40, 2M:-50", group="Trigger", when=("trig_mode", "mask"),
                help="the frequency mask a frame has to break to trigger, as freq:level points in the plot's unit (the same "
                     "frequency twice makes a step), tested between the first and last point"),
        Setting("mask_side", "Mask side", "select", default="above", options=("above", "below"), group="Trigger", when=("trig_mode", "mask"),
                help="above: a frame triggers when any bin is over the mask; below: when any is under it"),
        Setting("gate_level", "Gate level", "text", default="auto", coerce=ref_level, hint="auto, dBFS", group="Trigger", when=("trig_mode", "gated"),
                help="power (dBFS) that opens the gate, 'auto' halfway between the floor and the peaks of each block"),
        Setting("gate_delay", "Gate delay", "text", default="", coerce=time_text, hint="0, 10u, 2m", group="Trigger", when=("trig_mode", "gated"),
                help="the gate opens this long after the power rises (skip a burst's ramp or preamble)"),
        Setting("gate_length", "Gate length", "text", default="", coerce=time_text, hint="while over", group="Trigger", when=("trig_mode", "gated"),
                help="how long it stays open, blank while the power is over the level"),
        Setting("gate_view", "Show gate", "check", default=True, group="Trigger", when=("trig_mode", "gated"), help="the power against time under the spectrum"),
    )

    @property
    def gated(self) -> bool:
        return self.trig_mode == GATED # type: ignore

    @property
    def masked(self) -> bool:
        return self.trig_mode == MASK # type: ignore

    def mask_rows(self) -> np.ndarray:
        """(k, nfft) unsmoothed psd rows of the frames of this block that break the frequency mask; `self._mask` says how
        many of the block's frames there were, and how far the worst one went"""
        rows = self.psd_rows(SWEPT, smooth=False)
        pts = limit_points(self.mask) # type: ignore
        self._mask = (len(rows), 0, None, None)
        if not pts or not len(rows):
            return rows[:0]
        fx, fy = np.array([a for a, _ in pts]), np.array([b for _, b in pts])
        freqs = self.bin_freqs(rows.shape[-1])
        sel = (freqs >= fx[0]) & (freqs <= fx[-1])
        over = rows[:, sel] - np.interp(freqs[sel], fx, fy) # a positive number: over the mask
        if self.mask_side == "below": # type: ignore
            over = -over
        hit = self.qualified((over > 0).any(axis=1), rows.shape[-1]) # the frames last a frame each
        if hit.any():
            col = int(np.argmax(over[hit].max(axis=0)))
            self._mask = (len(rows), int(hit.sum()), float(over[hit][:, col].max()), float(freqs[sel][col]))
        return rows[hit]

    def mask_readout(self) -> list[tuple[str, str]]:
        if not limit_points(self.mask): # type: ignore
            return [("Mask", "set the mask: freq:level points")]
        total, hit, worst, f = self._mask
        if not hit or f is None: # (a hit always has its frequency)
            return [("Mask", f"waiting: none of {total} frames breaks it" if total else "waiting for samples")] + self.qual_note()
        return [("Mask", f"{hit} of {total} frames break it, by {worst:.2f} dB at {fmt_hz(f)}")] + self.qual_note()

    def mask_trace(self) -> list[Trace]:
        pts = limit_points(self.mask) # type: ignore
        if not pts:
            return []
        return [Trace(np.array([b for _, b in pts]), np.array([a for a, _ in pts]), color=RED, name="mask")]

    def gate_rows(self) -> np.ndarray:
        """(k, nfft) unsmoothed psd rows of the frames inside the gate in this block; the gate's state for gate_axis"""
        src = self.source # type: ignore
        x = np.asarray(src.samples)
        n, fs = self.plot_nfft(), src.fs # type: ignore
        self._gate = None
        if len(x) < n:
            return np.empty((0, n))
        p = trigger.power_db(x, max(1, n // 16))
        level = trigger.auto_level(p) if self.gate_level == "auto" else float(self.gate_level) # type: ignore
        spans = trigger.gate_spans(p, level, int(round(parse_time(self.gate_delay) * fs)), # type: ignore
                                   int(round(parse_time(self.gate_length) * fs))) # type: ignore
        starts = trigger.frame_starts(spans, n)
        self._gate = (p, level, spans, len(starts))
        if not len(starts):
            return np.empty((0, n))
        return self.rows_at(starts)

    def rows_at(self, starts: np.ndarray) -> np.ndarray:
        """(k, nfft) unsmoothed psd rows of the frames starting at the samples `starts` of the block"""
        src = self.source # type: ignore
        x, n, fs = np.asarray(src.samples), self.plot_nfft(), src.fs # type: ignore
        win = windows.window(self.window, n) # type: ignore
        spectra = fft.framed(x, starts, n, win)
        psd = to_psd(spectra, fs, self.window, self.unit, *self.calibration()) + self.factor(self.bin_freqs(n)) # type: ignore
        gain = src.flat_gain(fs, n) if self.flat_corr else None # type: ignore
        return psd if gain is None else psd - gain

    def gate_readout(self) -> list[tuple[str, str]]:
        if self._gate is None:
            return [("Gate", "waiting for samples")]
        _, level, spans, frames = self._gate
        state = f"{frames} frames in {len(spans)} openings" if frames else (
            "waiting: open shorter than an FFT" if spans else "waiting: never over the level")
        return [("Gate", state), ("Gate level", f"{level:.1f} dBFS")]

    def gate_axis(self) -> Axis | None:
        """The block's power against time, the level to drag and the open spans"""
        if not self.gate_view or self._gate is None: # type: ignore
            return None
        p, level, spans, _ = self._gate
        fs = self.source.fs # type: ignore
        t = np.arange(len(p)) / fs
        xs, ys = envelope(t, p)
        top = max(float(np.max(p)), level) + 5.0
        btm = min(float(np.percentile(p, 1)), level) - 5.0
        return Axis(xmin=0.0, xmax=len(p) / fs, ymin=btm, ymax=top, xfmt="time", xlabel="Time", ylabel="dBFS",
                    traces=[Trace(ys, xs, color=BLUE, name="gate power", width=1.0)],
                    markers=[Marker(0.0, level, "gate", RED, kind="hline", edit="gate_level")],
                    bands=[Band(a / fs, b / fs, GREEN, 0.2) for a, b in spans[:200]])

    def gate_title(self) -> str:
        return f" (gated, {fmt_time(len(self._gate[0]) / self.source.fs)} block)" if self._gate is not None else " (gated)" # type: ignore


@plot("PSD")
class PSD(ZoomMixin, GateMixin, NoiseMixin, RefMixin, TraceMixin, FreqPlot):
    """Power spectral density as an analyzer's traces: each of them clear/write, average, max / min hold, view or
    blank (see TraceMixin), every one sees every frame of the block (the persistence plot is the realtime view).
    Markers and measurements read the marker trace at full resolution, only the drawn traces go through the detector.
    Gated (see GateMixin), only the frames while a burst is on count"""
    TITLE = "PSD"
    CATEGORY = "Spectrum"
    ABOUT = About(
        data='The block cut into frames (FFT size, window), each transformed and scaled to power per Hz '
             '(or dBm, dBFS) and smoothed by the VBW; four traces fold every frame in, each its own way '
             '(clear/write, average, max hold, min hold, view, blank); the detector reduces the bins to the display points. '
             'Gated: only the frames while the power is over the gate level',
        shows='Level against frequency across the tuned span: trace 1 (yellow, clear/write), 2 (red, max hold), '
              '3 (blue, min hold) and 4 (green, blank) by default, a stored reference (grey), markers and their '
              'table; with trace math, marker trace - ref on an axis of its own; gated, the power against time with '
              'the gate level and the open spans',
        use=(
            'Find and measure signals: peak, channel power, ACPR, occupied bandwidth, harmonics, TOI',
            'Average a noisy trace while a max hold catches what comes and goes',
            'Compare against a stored reference before and after a change (store ref, trace math)',
            "Check a limit (the limit marker's pass / fail)",
            "Gated: a burst's spectrum alone (TDMA, radar, packet radio), without the noise between bursts",
            "Trigger on a mask, an edge at a frequency, a periodic timer or a density box, qualified by a minimum duration",
        ),
        cost=1.0,
    )
    ACTIONS = RefMixin.ACTIONS + NoiseMixin.ACTIONS + ("store flat", "clear flat")
    SETTINGS = FreqPlot.SETTINGS + TraceMixin.SETTINGS + RefMixin.SETTINGS + NoiseMixin.SETTINGS + GateMixin.SETTINGS + TriggerMixin.SETTINGS + ZOOM_SETTINGS

    def reset(self):
        super().reset()
        self.reset_traces()
        self.last_shown = None
        self._frame: Frame | None = None   # the last whole frame, what a block still arriving is painted over
        self._gate = None
        self._mask = (0, 0, None, None)
        self.reset_trigger()
        self._folded: tuple | None = None  # the block the traces last took in

    def changed(self, key):
        super().changed(key)
        self._rezoomed = key == "view"

    def act(self, action):
        if action == "store flat": # the receiver's response, from the marker trace of a quiet (best terminated) input
            if self.last is None:
                raise ValueError("nothing to store yet: step or play first")
            src = self.source
            base = src.flatness if self.flat_corr and src.flat_here() else None # type: ignore # the trace went through it
            trace = self.last - self.factor(self.bin_freqs(len(self.last))) # the tables are not the receiver's response
            src.store_flatness(Flatness.measure(src.fs, trace, base))
            self.reset_traces() # the holds and averages were of the old levels
        elif action == "clear flat":
            self.source.store_flatness(None)
            self.reset_traces()
        else:
            super().act(action)

    def flat_readout(self) -> list[tuple[str, str]]:
        """What the flatness correction does: how deep the roll-off it takes out, or why it does nothing"""
        flat = self.source.flatness
        if not self.flat_corr or flat is None: # type: ignore
            return []
        if not flat.matches(self.source.fs):
            return [("Flatness", f"stored at {fmt_hz(flat.fs)}, not applied at this rate")]
        if not self.source.flat_here():
            return [("Flatness", "stored through another radio, channel, filter or file: not applied")]
        return [("Flatness", f"{flat.edge_db():.1f} dB at the edges")]

    def spectrum_rows(self) -> np.ndarray:
        """The block's unsmoothed psd rows: every swept frame, or gated the frames inside the gate"""
        if self.trigger_source:
            return self.trigger_rows()
        return self.gate_rows() if self.gated else self.psd_rows(SWEPT, smooth=False)

    def trigger_overlay(self) -> tuple[list, list[tuple[str, str]]]:
        """What the trigger source draws over the spectrum (the mask, the edge level, the density box) and its readout"""
        if self.masked:
            return self.mask_trace(), self.mask_readout()
        return self._lines, self._info

    def render(self):
        raw = self.spectrum_rows()
        self.fired = bool(len(raw)) and (self.gated or self.trigger_source)
        block = (self.source.epoch, self.source.seq)
        again = self.__dict__.pop("_rezoomed", False) and block == self._folded # drawn again for a zoom: averages have it
        if len(raw):
            if not again:
                self.fold(raw)
            self._folded = block
        elif not (self.gated or self.trigger_source) or self.last is None:
            if self.trigger_source:
                fmin, fmax = self.source.freq_range()
                lines, info = self.trigger_overlay()
                return Frame([Axis(xmin=fmin, xmax=fmax, xfmt="freq", traces=lines)], title=f"{self.TITLE} ({self.trig_mode})",
                             readout=info)
            if self.gated and self._gate is not None: # nothing through the gate yet: show why
                fmin, fmax = self.source.freq_range()
                ax = Axis(xmin=fmin, xmax=fmax, xfmt="freq")
                g = self.gate_axis()
                return Frame([ax] + ([g] if g else []), title=self.TITLE + self.gate_title(), readout=self.gate_readout())
            return None
        mk = self.marker_index()
        # markers and measurements read the marker trace unsmoothed (the vbw only shapes what is drawn)
        self.last = self.trace_data(mk)
        self.last_shown = self.trace_shown(mk)
        level = self.last if self.last is not None else raw[-1] # the marker trace, or the block's with it blank
        traces = self.trace_list()
        btm, top = self.y_range(np.concatenate([level] + [t.y for t in traces])) # every shown trace must fit: a max hold too
        fmin, fmax = self.source.freq_range()
        n = len(level)
        frame = Frame([Axis(
            xmin=fmin, xmax=fmax, xfmt="freq", ymin=btm, ymax=top, offscale=self.offscale(level, btm, top),
            traces=self.shrink(traces),
        )], title=self.TITLE + (self.gate_title() if self.gated else ""), readout=self.rbw_readout(n) + self.avg_readout() + self.weight_readout() + self.noise_readout() + self.flat_readout())
        if self.last_shown is not None:
            self.ref_frame(frame, self.last_shown)
        self.apply_markers(frame)
        self.add_fine(frame, n)
        if self.trigger_source:
            lines, info = self.trigger_overlay()
            frame.axes[0].traces += lines
            frame.readout += info
        if self.gated:
            frame.readout += self.gate_readout()
            g = self.gate_axis()
            if g is not None:
                frame.axes.append(g)
        self._frame = frame
        return frame

    def add_fine(self, frame: Frame, n: int):
        """Zoomed past the FFT's bins: the window again from a longer FFT of the newest samples, a trace of its own over
        the others (which stay what markers and holds read)"""
        if self.gated or self.trigger_source or all(self.mode(i) == BLANK for i in range(self.N_TRACES)):
            return
        size = self.zoom_nfft(n)
        if size is None:
            return
        got = self.fine_samples(size, settings.zoom.FRAMES, size // 2)
        if got is None:
            frame.readout.append(("Zoom RBW", "waiting for more samples"))
            return
        x, size = got
        freqs, rows = self.fine_rows(x, size, size // 2)
        y = mean_db(rows) # (not through the vbw: it would blur away the bins this is for)
        points = self.points or len(y) # type: ignore
        idx, y = detector.reduce(y, points, self.detector) # type: ignore
        frame.axes[0].traces.append(Trace(y, freqs[0] + idx * (self.source.fs / size), color=ZOOM_COLOR, name="zoom", width=1.0))
        frame.readout.append(self.zoom_readout(size))

    def preview(self, samples, fraction: float):
        """While a long block arrives (a sweep time of a second or more) the trace is painted from the left, as a swept analyzer
        does: the frames read so far, averaged in power, replace what the clear/write traces held up to where it has got"""
        if not self.enabled or self.gated or self.trigger_source:
            return None
        n = self.plot_nfft()
        k = len(samples) // n
        if k < 1:
            return None
        cal, ext = self.calibration()
        win = windows.window(self.window, n)
        power = fft.mean_power(np.asarray(samples[:k * n]), n, n, win)
        row = self.flatten(units.scale_power(power, self.source.fs, win, self.unit, cal, ext), self.source.fs)
        if self.has_factor(): # (corrections per bin: the same after averaging as before)
            row = row + np.asarray(self.factor(self.bin_freqs(n)))
        rx, ry = self.reduced(row, self.points, self.detector) # (whole span, evenly: `fraction` is cut out of it)
        fmin, fmax = self.source.freq_range()
        cut = max(1, int(fraction * len(ry)))
        base = self._frame
        if base is not None and base.axes and base.axes[0].image is None and base.axes[0].projection == "2d":
            ax = base.axes[0]
            traces = []
            for t in ax.traces:
                i = int(t.name[1:]) - 1 if t.name[:1] == "t" and t.name[1:].isdigit() else -1
                if i >= 0 and self.mode(i) == WRITE and len(t.y) == len(ry):
                    y = np.array(t.y, copy=True)
                    y[:cut] = ry[:cut]
                    t = dataclasses.replace(t, y=y)
                traces.append(t)
            ax = dataclasses.replace(ax, traces=traces, markers=[*ax.markers])
        else:
            btm, top = self.y_range(ry[:cut])
            xs = rx[:cut] if rx is not None else self.bin_freqs(n)[:cut] # (None would stretch the part over the axis)
            ax = Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=btm, ymax=top,
                      traces=[Trace(ry[:cut], x=xs, color=TRACE_COLORS[0], name="t1")])
        ax.markers = [*ax.markers, Marker(fmin + fraction * (fmax - fmin), 0.0, "", "#ffffff", kind="vline")]
        readout = [r for r in (base.readout if base is not None else []) if r[0] != "Progress"]
        readout.append(("Progress", f"{int(100 * fraction)}% of the sweep time"))
        return Frame([ax, *(base.axes[1:] if base is not None else [])], title=self.TITLE, readout=readout, table=base.table if base is not None else None)
