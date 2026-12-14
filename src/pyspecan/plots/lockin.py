"""Lock-in: the magnitude and phase of the signal at a reference frequency, with everything else averaged away"""
import numpy as np

from ..measure import counter, lockin
from .base import About, Plot, plot
from .frame import GREEN, Axis, Frame, Trace, fmt_time
from .parse import fmt_hz, freq_text, hz
from .settings import Setting, parse_time, time_text


@plot("Lock-in")
class LockIn(Plot):
    """The block mixed with a reference at a frequency and averaged over the time constant (a boxcar): the magnitude R and
    the phase of whatever is at the reference, with the noise bandwidth that leaves, 1 / (2 * tc). A signal further from the
    reference than 1 / tc is rejected, so a drifting carrier is lost; leave the reference blank and each block locks to its
    strongest tone, which follows the drift but is not a fixed reference. R is relative to full scale (the radio's units are
    not applied: it reports a ratio to a reference, as a lock-in does)"""
    TITLE = "Lock-in"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="Each block mixed to the reference frequency and averaged over the time constant; magnitude, phase, and the "
             "mean of both over the block",
        shows="R (dB relative to full scale) and the phase against time, with the noise bandwidth of the averaging",
        use=("Recover a tone far under the noise: a longer time constant narrows the bandwidth, 3 dB for each doubling",
             "Measure the phase of a signal against a reference, or watch it move",
             "Reject everything but one frequency without the leakage of an FFT bin"),
        cost=6.3,
    )
    SETTINGS = (
        Setting("ref", "Reference", "text", default="", coerce=freq_text, hint="strongest tone", group="Measurement",
                help="the reference frequency; blank locks each block to its strongest tone"),
        Setting("tc", "Time constant", "text", default="auto", coerce=time_text, hint="auto, 1m", group="Measurement",
                help="the averaging time: 'auto' is a tenth of the block"),
        Setting("phase", "Phase", "number", default=0.0, min=-360, max=360, step=1, group="Measurement",
                help="the reference's phase [degrees], subtracted from the measured phase"),
        Setting("points", "Points", "int", default=1001, min=0, max=65536, step=100, hint="0 = all", group="Display", advanced=True,
                help="points drawn, 0 for every output sample"),
    )

    def render(self):
        src = self.source
        x, fs = np.asarray(src.samples), src.fs
        if len(x) < 64:
            return None
        tc = parse_time(self.tc) or len(x) / fs / 10 # type: ignore
        ref = hz(self.ref, 0.0) - src.cf if self.ref else counter.count(x, fs).freq # type: ignore
        # a reference that is given runs on from block to block (its phase at this block's place in the stream); one
        # locked to each block's strongest tone has nothing to run on from
        at = src.index if self.ref else None
        turns = (ref * (at / fs)) % 1.0 if at is not None else 0.0
        lk = lockin.lockin(x, fs, ref, tc, float(self.phase) + 360.0 * turns) # type: ignore
        n = len(lk.time)
        step = max(1, n // int(self.points)) if self.points else 1 # type: ignore
        t = lk.time[::step]
        rdb = 20 * np.log10(np.maximum(lk.r[::step], 1e-12))
        axes = [Axis(xmin=float(t[0]), xmax=float(max(t[-1], t[0] + 1 / fs)), ymin=float(rdb.min()) - 3, ymax=float(rdb.max()) + 3,
                     xfmt="time", xlabel="Time", ylabel="R (dBFS)", traces=[Trace(rdb, t, color=GREEN, name="R")]),
                Axis(xmin=float(t[0]), xmax=float(max(t[-1], t[0] + 1 / fs)), ymin=-190.0, ymax=190.0, xfmt="time", xlabel="Time",
                     ylabel="Phase (deg)", traces=[Trace(lk.theta[::step], t, name="phase")])]
        mean = complex(np.mean(lk.x) + 1j * np.mean(lk.y))
        readout = [("Reference", fmt_hz(src.cf + ref)), ("Time constant", fmt_time(tc)), ("Noise bandwidth", fmt_hz(lk.enbw)),
                   ("R", f"{20 * np.log10(max(abs(mean), 1e-12)):.2f} dBFS ({abs(mean):.4g} FS)"),
                   ("Phase", f"{np.degrees(np.angle(mean)):.2f} deg" + ("" if at is not None else ", from the block's start")), ("Spread", f"R {np.std(lk.r):.3g} FS, phase {np.std(np.degrees(np.angle((lk.x + 1j * lk.y) * np.conj(mean)))):.3g} deg")]
        return Frame(axes, title=self.TITLE, readout=readout)
