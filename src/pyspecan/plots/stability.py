"""Frequency stability of a carrier: its drift and the Allan deviation"""
import numpy as np

from ..measure import stability
from .base import About, Plot, plot
from .frame import GREEN, Axis, Frame, Trace, fmt_time
from .parse import fmt_hz, freq_text, hz
from .settings import Setting


@plot("Frequency Stability")
class FrequencyStability(Plot):
    """A carrier's frequency through the block (about its mean), the drift as a line through it, and the Allan deviation
    against the averaging time on log axes. The block is mixed to the carrier, filtered to `bw` and its phase followed, so the
    longest averaging time is a third of the block: raise the sweep time (-st) to reach longer ones. It sees the radio's own
    reference as well as the source's: a free-running radio's clock shows up as the carrier's offset and drift"""
    TITLE = "Frequency Stability"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="Each block's samples, mixed to the carrier and filtered; its phase unwrapped, differenced to frequency, and the "
             "Allan deviation of the time error at octave averaging times",
        shows="The carrier's frequency about its mean against time with the drift rate, and the Allan deviation against averaging time",
        use=("Measure an oscillator's or a transmitter's drift and short-term stability",
             "Check a radio's reference clock against a stable source (a GPSDO, a calibrated carrier)",
             "Find the averaging time where a signal's frequency is steadiest"),
        cost=3.5,
    )
    SETTINGS = (
        Setting("freq", "Carrier", "text", default="", coerce=freq_text, hint="strongest", group="Measurement",
                help="the carrier's frequency, blank for the strongest tone"),
        Setting("bw", "Bandwidth", "text", default="", coerce=freq_text, hint="auto", group="Measurement",
                help="filter around the carrier, wide enough for its modulation or wander (auto: a tenth of the sample rate)"),
        Setting("points", "Points", "int", default=1500, min=0, max=65536, step=100, hint="0 = all", group="Display", advanced=True,
                help="frequency points drawn, 0 for every one"),
    )

    def render(self):
        src = self.source
        x, fs = np.asarray(src.samples), src.fs
        if len(x) < 256:
            return None
        carrier = hz(self.freq, 0.0) - src.cf if self.freq else None # type: ignore
        s = stability.analyze(x, fs, hz(self.bw, fs / 10), src.cf + (carrier or 0.0), carrier) # type: ignore
        n = len(s.freq)
        step = max(1, n // int(self.points)) if self.points else 1 # type: ignore
        f, t = s.freq[::step], s.time[::step]
        lo, hi = float(f.min()), float(f.max())
        pad = max((hi - lo) * 0.1, 1e-3)
        axes = [Axis(xmin=0.0, xmax=float(t[-1]), ymin=lo - pad, ymax=hi + pad, xfmt="time", xlabel="Time",
                     ylabel=f"Frequency about {fmt_hz(src.cf + s.carrier_hz)} (Hz)", traces=[Trace(f, t, color=GREEN, name="freq")])]
        readout = [("Carrier", fmt_hz(src.cf + s.carrier_hz)), ("Drift", f"{s.drift:+.3g} Hz/s"),
                   ("RMS deviation", f"{np.std(s.freq):.3g} Hz"), ("Block", fmt_time(float(s.time[-1])))]
        if len(s.tau):
            good = s.adev > 0
            la = np.log10(s.adev[good])
            if len(la):
                axes.append(Axis(xmin=float(s.tau[good][0]), xmax=float(s.tau[good][-1]) * 1.0001, ymin=float(la.min()) - 0.3,
                                 ymax=float(la.max()) + 0.3, xlog=True, yfmt="log10", xlabel="Averaging time (s)",
                                 ylabel="Allan deviation", traces=[Trace(la, s.tau[good], name="adev")]))
                k = int(np.argmin(la))
                readout.append(("Best", f"{10 ** la[k]:.3g} at {fmt_time(float(s.tau[good][k]))}"))
        else:
            readout.append(("Allan deviation", "block too short: raise the sweep time"))
        return Frame(axes, title=self.TITLE, readout=readout)
