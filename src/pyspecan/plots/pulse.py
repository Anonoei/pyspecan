"""Pulse measurements: the envelope of a block, its pulses and their timing and levels"""
import numpy as np

from .. import settings
from ..measure import detector, pulse, trigger, units
from .base import About, plot
from .frame import BLUE, GREEN, Axis, Band, Frame, Marker, Table, TableRow, Trace, fmt_time
from .freq import FreqPlot
from .parse import fmt_hz
from .settings import Setting, override, without


@plot("Pulse")
class Pulse(FreqPlot):
    """The power envelope of each block (the samples' power through a short average), the pulses in it found by the
    50% crossings between its base and top levels, and each one's width, rise and fall (10 to 90%), period, duty,
    level, droop and overshoot"""
    TITLE = "Pulse"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="Each block's power against time (every sample, through a short moving average)",
        shows="The envelope in dB with the base and top levels, the pulses in it shaded, and a table of each pulse's timing and level",
        use=("Measure a radar or burst transmitter's pulse width, rise time and repetition interval",
             "Check a pulse's top level, droop and overshoot",
             "Time a keyed or gated carrier"),
        cost=1.2,
    )
    MARKERS = False
    LINK_DOMAIN = None
    SETTINGS = override(without(FreqPlot.SETTINGS, "vbw", "window", "rbw"),
        unit={"default": "dBFS", "scope": "plot", "options": tuple(u for u in units.UNITS if not units.is_density(u) and u != "dBuV/m")},
        ref_level={"scope": "plot"}, scale_div={"scope": "plot", "default": 10.0},
    ) + (
        Setting("average", "Average", "int", default=0, min=0, max=100000, step=1, hint="0 = auto", group="Measurement",
                help="samples the power is averaged over before the edges are measured; 0: a two-thousandth of the block"),
        Setting("points", "Points", "int", default=1001, min=0, max=65536, step=100, hint="0 = all samples", group="Measurement",
                advanced=True, help="display points, 0 for every sample"),
        Setting("min_depth", "Min depth", "number", default=6.0, min=1, max=100, step=1, group="Measurement",
                help="dB between the base and the top below which there is no pulse (a steady carrier or noise)"),
    )

    def level_key(self):
        return None

    def render(self):
        src = self.source
        x, fs = np.asarray(src.samples), src.fs
        if len(x) < 16:
            return None
        n = int(self.average) or max(1, len(x) // 2000) # type: ignore
        db = trigger.power_db(x, n)
        cal, ext = self.calibration()
        off = units.level_offset(self.unit, cal, ext, 1.0) + float(self.factor(src.cf)) # type: ignore
        env = 10.0 ** (db / 20.0) # amplitude: the edges are the 10, 50 and 90% of it
        depth = float(self.min_depth) # type: ignore
        pulses, base, top = pulse.measure(env, fs, min_amplitude=1.0 - 10.0 ** (-depth / 20.0))
        y = db + off
        idx, yd = detector.reduce(y, self.points, "peak") # type: ignore
        t = idx / fs
        btm, hi = self.y_range(y)
        marks, bands = [], []
        readout = [("Samples averaged", str(n))]
        if top > base:
            marks = [Marker(0.0, _db(top) + off, "top", GREEN, kind="hline"), Marker(0.0, _db(base) + off, "base", BLUE, kind="hline")]
            readout += [("Top", f"{_db(top) + off:.2f} {self.unit}"), ("Base", f"{_db(base) + off:.2f} {self.unit}")]
        rows = []
        for i, p in enumerate(pulses):
            if i < settings.pulse.MAX_ROWS:
                bands.append(Band(p.start, p.start + p.width, GREEN, 0.15, owner=""))
                rows.append(TableRow(f"P{i + 1}", [fmt_time(p.start), fmt_time(p.width), fmt_time(p.rise), fmt_time(p.fall),
                                                  "" if p.period is None else fmt_time(p.period),
                                                  "" if p.duty is None else f"{100 * p.duty:.1f}%",
                                                  f"{_db(p.top) + off:.2f}", f"{_db(p.peak) + off:.2f}",
                                                  f"{100 * p.droop:.1f}%", f"{100 * p.overshoot:.1f}%"]))
        if pulses:
            periods = [p.period for p in pulses if p.period is not None]
            readout += [("Pulses", str(len(pulses))), ("Width", fmt_time(float(np.mean([p.width for p in pulses])))),
                        ("Rise", fmt_time(float(np.mean([p.rise for p in pulses])))), ("Fall", fmt_time(float(np.mean([p.fall for p in pulses]))))]
            if periods:
                mean = float(np.mean(periods))
                readout += [("Period", fmt_time(mean)), ("Rate", fmt_hz(1.0 / mean) if mean > 0 else "")]
                if len(periods) > 1:
                    readout.append(("Jitter", fmt_time(float(np.std(periods)))))
        else:
            readout.append(("Pulses", "none: no step of " + f"{depth:g} dB between a base and a top"))
        frame = Frame([Axis(xmin=0.0, xmax=len(x) / fs, ymin=btm, ymax=hi, xfmt="time", xlabel="Time", ylabel=self.unit,
                            offscale=self.offscale(y, btm, hi), traces=[Trace(yd, t, name="envelope")],
                            markers=marks, bands=bands)],
                      title=self.TITLE, readout=readout + self.cal_readout())
        if rows:
            frame.table = Table(["Start", "Width", "Rise", "Fall", "Period", "Duty", f"Top ({self.unit})", f"Peak ({self.unit})",
                                 "Droop", "Overshoot"], rows)
        return frame

def _db(a: float) -> float:
    return float(20.0 * np.log10(max(a, 1e-15)))
