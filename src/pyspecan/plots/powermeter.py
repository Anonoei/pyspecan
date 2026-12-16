"""Power Meter: the power in a band as a sensor reads it, average and peak with a statement of what it is good to"""
from collections import deque

import numpy as np

from ..measure import powermeter, units
from .base import About, plot
from .frame import GREEN, Axis, Frame, Trace, fmt_time
from .freq import FreqPlot
from .parse import fmt_hz, freq_text, hz, quantity
from .settings import Setting, override, parse_time, time_text, without


@quantity("dB")
def accuracy_text(value) -> str:
    """coerce for an accuracy in dB: blank (not stated) or a number of 0 or more"""
    text = str(value).strip()
    if text and not float(text) >= 0:
        raise ValueError(f"an accuracy is 0 dB or more, not {text!r}")
    return text

@plot("Power Meter")
class PowerMeter(FreqPlot):
    """The power of each block in a band (the whole span by default, or `Bandwidth` around `Frequency`), in the plot's unit
    with the level calibration: average, peak through the aperture, minimum and crest factor, and the last readings against
    time. The uncertainty is the part of it a block of samples can state: how much the average of a noise-like signal scatters
    in that band and time. The radio's own accuracy (its calibration's, when it gives one, or `Accuracy` stated here) is
    added and named. A file, a TCP stream or an uncalibrated radio has no levels at an input: set `Cal`, or read dBFS (a ratio);
    in dBm with neither, the readout says the numbers are not calibrated"""
    TITLE = "Power Meter"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="Each block, filtered to the band; its mean and peak power through the aperture, with the level calibration",
        shows="The average, peak, minimum and crest factor, the uncertainty it supports, and the average against time",
        use=("Read the power of a transmitter or a channel as a power meter does, with a stated uncertainty",
             "Measure a pulse's peak power through an aperture of your choosing",
             "Compare the average of a burst and its peak: the crest factor"),
        cost=0.24,
    )
    MARKERS = False
    LINK_DOMAIN = None
    SETTINGS = override(without(FreqPlot.SETTINGS, "vbw", "window", "rbw"),
        unit={"default": "dBm", "scope": "plot", "options": ("dBFS", "dBm", "dBmV", "dBuV")}, ref_level={"scope": "plot"}, scale_div={"scope": "plot"},
    ) + (
        Setting("freq", "Frequency", "text", default="", coerce=freq_text, hint="center", group="Measurement", reset=True,
                help="the center of the band measured, blank for the selected band, or the center of the span"),
        Setting("bw", "Bandwidth", "text", default="", coerce=freq_text, hint="whole span", group="Measurement", reset=True,
                help="the width of the band measured, blank for the selected band's, or the whole sample rate"),
        Setting("aperture", "Aperture", "text", default="auto", coerce=time_text, hint="auto, 10u", group="Measurement",
                help="the averaging time of the peak and minimum readings: 'auto' is one over the bandwidth"),
        Setting("accuracy", "Accuracy", "text", default="", coerce=accuracy_text, hint="not stated", group="Measurement",
                help="the sensor's accuracy in dB (one standard deviation) when the radio does not give one: it is added "
                     "to the block's own scatter"),
        Setting("history", "Readings", "int", default=200, min=2, max=10000, step=10, group="Display",
                help="readings kept for the trace"),
    )

    def reset(self):
        super().reset()
        self.readings: deque = deque(maxlen=int(self.history)) # type: ignore
        self._key = None # the block of the newest reading

    def level_key(self):
        return None

    def render(self):
        src = self.source
        x, fs = np.asarray(src.samples), src.fs
        if len(x) < 16:
            return None
        sel = self.selected_band() if not (self.freq or self.bw) else None # type: ignore
        f = sel[0] if sel else hz(self.freq, src.cf) # type: ignore
        bw = sel[1] if sel else hz(self.bw, fs) # type: ignore
        if abs(f - src.cf) + bw / 2 > fs / 2 + 1e-6:
            raise ValueError(f"{fmt_hz(bw)} around {fmt_hz(f)} is outside the {fmt_hz(fs)} span around {fmt_hz(src.cf)}")
        ap = parse_time(self.aperture) or 1.0 / bw # type: ignore
        p = powermeter.power(x, fs, f - src.cf, bw, ap)
        cal, ext = self.calibration()
        unit = self.unit # type: ignore
        off = units.level_offset(unit, cal, ext, 1.0) + float(self.factor(f))
        avg, pk, lo = p.average + off, p.peak + off, p.minimum + off
        if self.readings.maxlen != int(self.history): # type: ignore
            self.readings = deque(self.readings, maxlen=int(self.history)) # type: ignore
        key = (src.epoch, src.seq)
        if key == self._key and self.readings: # the block drawn again: its reading, not another
            self.readings[-1] = avg
        else:
            self.readings.append(avg)
        self._key = key
        r = np.asarray(self.readings)
        btm, top = self.y_range(r)
        axes = [Axis(xmin=0.0, xmax=float(max(len(r) - 1, 1)), ymin=btm, ymax=top, xlabel="Reading", ylabel=unit,
                     offscale=self.offscale(r, btm, top), traces=[Trace(r, np.arange(len(r), dtype=np.float64), color=GREEN, name="average")])]
        own = self.source.level_calibration() if self.cal_source == "auto" else None # type: ignore
        radio_acc = None if not own or own.get("accuracy") is None else float(own["accuracy"])
        stated = float(self.accuracy) if str(self.accuracy).strip() else radio_acc # type: ignore
        readout = [("Average", f"{avg:.2f} {unit}"), ("Peak", f"{pk:.2f} {unit}"), ("Minimum", f"{lo:.2f} {unit}"),
                   ("Crest", f"{p.crest:.2f} dB"), ("Band", f"{fmt_hz(bw)} at {fmt_hz(f)}"), ("Aperture", fmt_time(ap)),
                   ("Block", fmt_time(p.duration)), ("Scatter", f"{p.scatter_db:.3g} dB (1 sigma, noise-like signal)")]
        if unit not in units.LEVEL_OFFSET:
            readout.append(("Level", "dBFS: a ratio to full scale, not a power at an input"))
        elif (own is None or own.get("offset") is None) and not float(self.cal_db): # type: ignore
            readout.append(("Level", f"not calibrated: no calibration from the radio and Cal is 0, so these are not true {unit}"))
        elif stated is None:
            readout.append(("Accuracy", "not stated: the uncertainty is the block's scatter alone"))
        else:
            readout.append(("Uncertainty", f"{float(np.hypot(p.scatter_db, stated)):.3g} dB (1 sigma, with {stated:.3g} dB sensor)"))
        return Frame(axes, title=self.TITLE, readout=readout + self.cal_readout())
