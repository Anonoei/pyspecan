"""Frequency Counter: the frequency of the strongest tone, to the digits the block and the reference can support"""
from collections import deque

import numpy as np

from ..measure import counter
from .base import About, Plot, plot
from .frame import GREEN, Axis, Frame, Trace, fmt_time
from .parse import freq_text, hz, quantity
from .settings import Setting


@quantity("ppm")
def ppm_text(value) -> str:
    """coerce for a reference accuracy in ppm: blank (not stated) or a number of 0 or more"""
    text = str(value).strip()
    if text and not float(text) >= 0:
        raise ValueError(f"the reference accuracy is 0 ppm or more, not {text!r}")
    return text

def digits(sigma: float) -> int:
    """Decimals to show of a frequency known to `sigma` Hz: one below its first digit, none under a Hz"""
    if not sigma > 0 or not np.isfinite(sigma):
        return 3
    return int(min(6, max(0, 1 - np.floor(np.log10(sigma)))))

def fmt_freq(v: float, sigma: float) -> str:
    return f"{v:,.{digits(sigma)}f} Hz"

@plot("Frequency Counter")
class FrequencyCounter(Plot):
    """The strongest tone of each block (or the strongest in a range), its frequency from a windowed FFT refined by the slope
    of its phase, and the uncertainty that block supports: the statistical part from the tone's signal to noise ratio and the
    block's length, and the reference clock's, which only you can give (`Reference ppm`: the radio's accuracy, or a GPSDO's).
    Without it the count says its uncertainty is the statistical one and that the reference is not stated. The trace is the
    last readings about their mean: a counter's gate time is the block read (raise the sweep time, -st, to lengthen it)"""
    TITLE = "Frequency Counter"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="Each block's samples; the strongest tone's frequency and the Cramer-Rao uncertainty of that block, the reference "
             "clock's accuracy added when you state it",
        shows="The frequency to the digits its uncertainty allows, the uncertainty, and the last readings about their mean",
        use=("Measure a carrier's frequency, and the radio's reference against a known source",
             "Find out how many digits a block can honestly give: they grow with the gate time and the signal to noise ratio",
             "Watch a drifting oscillator reading by reading"),
        cost=4.4,
    )
    SETTINGS = (
        Setting("lo", "Search from", "text", default="", coerce=freq_text, hint="band edge", group="Measurement", reset=True,
                help="the lowest frequency to look for the tone at, blank for the bottom of the band"),
        Setting("hi", "Search to", "text", default="", coerce=freq_text, hint="band edge", group="Measurement", reset=True,
                help="the highest frequency to look at, blank for the top of the band"),
        Setting("ppm", "Reference ppm", "text", default="", coerce=ppm_text, hint="not stated", group="Measurement",
                help="the radio's reference accuracy, one standard deviation in parts per million (a TCXO is a few, a GPSDO "
                     "0.001): blank leaves it out, and the count says so"),
        Setting("history", "Readings", "int", default=200, min=2, max=10000, step=10, group="Display",
                help="readings kept for the trace and its statistics"),
    )

    def reset(self):
        super().reset()
        self.readings: deque = deque(maxlen=int(self.history))   # type: ignore  # absolute frequencies [Hz]
        self._key = None # the block of the newest reading

    def render(self):
        src = self.source
        x, fs = np.asarray(src.samples), src.fs
        if len(x) < 64:
            return None
        lo = hz(self.lo, 0.0) - src.cf if self.lo else None # type: ignore
        hi = hz(self.hi, 0.0) - src.cf if self.hi else None # type: ignore
        c = counter.count(x, fs, lo, hi)
        if self.readings.maxlen != int(self.history): # type: ignore
            self.readings = deque(self.readings, maxlen=int(self.history)) # type: ignore
        absf = src.cf + c.freq
        key = (src.epoch, src.seq)
        if key == self._key and self.readings: # the block drawn again: its reading, not another
            self.readings[-1] = absf
        else:
            self.readings.append(absf)
        self._key = key
        ppm = float(self.ppm) if str(self.ppm).strip() else None # type: ignore
        total = counter.absolute(c.sigma, absf, ppm)
        r = np.asarray(self.readings)
        dev = r - r.mean()
        span = max(float(np.ptp(dev)), 3 * c.sigma, 1e-3)
        axes = [Axis(xmin=0.0, xmax=float(max(len(r) - 1, 1)), ymin=float(dev.min()) - 0.2 * span, ymax=float(dev.max()) + 0.2 * span,
                     xlabel="Reading", ylabel=f"Frequency about {fmt_freq(float(r.mean()), c.sigma)} (Hz)",
                     traces=[Trace(dev, np.arange(len(r), dtype=np.float64), color=GREEN, name="freq")])]
        readout = [("Frequency", fmt_freq(absf, c.sigma)),
                   ("Statistical", f"{c.sigma:.3g} Hz (1 sigma, from {c.snr_db:.1f} dB signal to noise)")]
        if total is None:
            readout.append(("Reference", "not stated: the uncertainty is the block's alone"))
        else:
            readout += [("Reference", f"{ppm:g} ppm = {abs(absf) * ppm * 1e-6:.3g} Hz"), # type: ignore
                        ("Uncertainty", f"{total:.3g} Hz (1 sigma, {total / absf * 1e6:.3g} ppm)")]
        readout += [("Gate", fmt_time(len(x) / fs)), ("Bin", f"{c.resolution:.3g} Hz")]
        if len(r) > 2:
            readout.append(("Readings", f"{len(r)}, deviation {np.std(r, ddof=1):.3g} Hz"))
        return Frame(axes, title=self.TITLE, readout=readout)
