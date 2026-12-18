"""Zero span: the level at one frequency against time, through an RBW filter, with a video or RF power trigger"""
from dataclasses import replace

import numpy as np

from ..measure import detector, trigger, units, zerospan
from .base import About, plot
from .frame import RED, Axis, Frame, Marker, Trace, fmt_time
from .freq import FreqPlot
from .parse import fmt_hz, freq_text, hz, ref_level
from .settings import Setting, override, parse_time, time_text, without

TRIGGERS = ("free run", "video", "rf power", "external")

@plot("Zero Span")
class ZeroSpan(FreqPlot):
    """The level at one frequency against time: a block mixed down to the frequency, filtered with a Gaussian of the
    resolution bandwidth, its power drawn through a detector. Triggered on the level of that trace (video), or on the
    power of the whole block's samples before the filter (rf power), the screen starting `trig_pos` percent before it"""
    TITLE = "Zero Span"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="Each block of samples, mixed to a frequency and filtered to the RBW, its power against time",
        shows="A level in the plot's unit against time, with the trigger level a line to drag",
        use=("Watch a burst's envelope or a transmitter's keying at one frequency",
             "Measure a pulse's width and level through a chosen RBW",
             "Trigger on a level of the signal (video) or on any power in the band (rf power)"),
        cost=3.1,
    )
    MARKERS = False # a time axis: the markers measure frequency traces
    LINK_DOMAIN = None
    SETTINGS = override(without(FreqPlot.SETTINGS, "vbw", "window"),
        unit={"default": "dBFS", "scope": "plot"}, ref_level={"scope": "plot"}, scale_div={"scope": "plot"},
        rbw={"help": "resolution bandwidth of the filter (-3 dB, Gaussian): 'auto' is 1% of the sample rate"},
    ) + (
        Setting("freq", "Frequency", "text", default="", coerce=freq_text, hint="center", group="Span",
                help="the frequency to measure at, blank for the selected band's center, or the center of the span"),
        Setting("sweep", "Sweep time", "text", default="auto", coerce=time_text, hint="auto, 2m", group="Span",
                help="time across the screen: 'auto' is the block read (the filter's settling is not shown)"),
        Setting("detector", "Detector", "select", default="peak", options=detector.MODES, group="Span",
                help="how the samples in a pixel column are reduced"),
        Setting("points", "Points", "int", default=1001, min=0, max=65536, step=100, hint="0 = all samples", group="Span",
                advanced=True, help="display points, 0 for every sample"),
        Setting("trig_mode", "Trigger", "select", default="free run", options=TRIGGERS, group="Trigger", reset=True,
                help="free run: the start of the block; video: a level crossing of the detected trace; rf power: of the "
                     "power of the samples before the filter; external: the block read after a trigger event "
                     "(*TRG, the Trigger button, `trigger`)"),
        Setting("trig_level", "Trig level", "text", default="auto", coerce=ref_level, hint="auto", group="Trigger",
                help="trigger level in the plot's unit ('auto': between the floor and the peaks)"),
        Setting("trig_edge", "Trig edge", "select", default="rising", options=trigger.EDGES, group="Trigger"),
        Setting("trig_pos", "Pre-trigger %", "number", default=10.0, min=0, max=100, step=5, group="Trigger",
                help="how much of the screen is before the trigger"),
    )

    def reset(self):
        super().reset()
        self.shown: Frame | None = None # the last triggered screen, held while the trigger waits

    def level_key(self):
        return None # one level scale of its own

    def span_rbw(self) -> float:
        auto = self.source.fs / 100.0
        return auto if self.rbw == "auto" else hz(self.rbw, auto) # type: ignore

    def render(self):
        src = self.source
        x, fs = np.asarray(src.samples), src.fs
        if not len(x):
            return None
        sel = None if self.freq else self.selected_band() # type: ignore
        f = sel[0] if sel else hz(self.freq, src.cf) # type: ignore
        rbw = self.span_rbw()
        if abs(f - src.cf) + rbw / 2 > fs / 2:
            raise ValueError(f"{fmt_hz(f)} with an RBW of {fmt_hz(rbw)} is outside the {fmt_hz(fs)} span around {fmt_hz(src.cf)}")
        level = zerospan.detect(x, fs, f - src.cf, rbw)
        if not len(level):
            raise ValueError(f"an RBW of {fmt_hz(rbw)} settles over more than the block of {fmt_time(len(x) / fs)}: "
                             "widen it or raise the sweep time (-st)")
        cal, ext = self.calibration()
        enbw = zerospan.enbw(rbw)
        off = units.level_offset(self.unit, cal, ext, enbw) # type: ignore
        level = level + off + self.factor(f)
        n = len(level)
        want = parse_time(self.sweep) # type: ignore
        if want > 0:
            n = min(n, max(2, int(round(want * fs))))
        pre = int(round(n * self.trig_pos / 100.0)) # type: ignore
        start, thr, note = 0, None, ""
        self.fired = False
        if self.trig_mode == "external": # type: ignore
            if not self.source.external:
                return self._waiting(None, fs)
            note = "external"
        elif self.trig_mode != "free run": # type: ignore
            sig, thr = self._trigger_signal(x, level, off, cal, ext, rbw)
            pos = trigger.find(sig, thr, self.trig_edge) # type: ignore
            ok = [p for p in pos if p - pre >= 0 and p - pre + n <= len(level)]
            if not ok:
                return self._waiting(thr, fs)
            start, note = int(round(ok[0])) - pre, f"{self.trig_mode} at {thr:.1f} {self.unit}"
        self.fired = self.trig_mode != "free run" # type: ignore
        seg = level[start:start + n]
        t0 = (-pre / fs) if thr is not None else 0.0
        idx, y = detector.reduce(seg, self.points, self.detector) # type: ignore
        t = t0 + idx / fs
        btm, top = self.y_range(seg)
        marks = [] if thr is None else [Marker(0.0, thr, "trigger", RED, kind="hline", edit="trig_level")]
        frame = Frame([Axis(xmin=t0, xmax=t0 + n / fs, ymin=btm, ymax=top, xfmt="time", xlabel="Time", ylabel=self.unit,
                            offscale=self.offscale(seg, btm, top), traces=[Trace(y, t, name="level")], markers=marks)],
                      title=self.TITLE, readout=[
            ("Frequency", fmt_hz(f)), ("RBW", fmt_hz(rbw)), ("Sweep", fmt_time(n / fs)),
            ("Trigger", note or "free run"), ("Peak", f"{seg.max():.2f} {self.unit}"), ("Min", f"{seg.min():.2f} {self.unit}"),
        ] + self.cal_readout())
        self.shown = frame
        return frame

    def _trigger_signal(self, x, level, off, cal, ext, rbw):
        """(the signal a trigger watches, in the plot's unit, and its level)"""
        if self.trig_mode == "video": # type: ignore
            sig = level
        else: # the power of the samples before the filter, lined up with the filtered ones
            half = len(zerospan.taps(self.source.fs, rbw)) // 2
            raw = trigger.power_db(x, max(1, int(self.source.fs / rbw / 8)))
            sig = (raw[half:half + len(level)] + units.level_offset(self.unit, cal, ext, 1.0) # type: ignore
                   + self.factor(hz(self.freq, self.source.cf))) # type: ignore
        thr = trigger.auto_level(sig) if self.trig_level == "auto" else float(self.trig_level) # type: ignore
        return sig, thr

    def _waiting(self, thr, fs):
        """No crossing with room for a screen: the last screen stays, and says it is waiting"""
        if self.shown is None:
            return Frame([Axis(xfmt="time", xlabel="Time", ylabel=self.unit)], title=self.TITLE,
                         readout=[("Trigger", "waiting for the external trigger" if thr is None else
                                  f"waiting for {self.trig_mode} at {thr:.1f} {self.unit}")]) # type: ignore
        held = replace(self.shown)
        held.readout = [(k, "waiting" if k == "Trigger" else v) for k, v in held.readout]
        return held
