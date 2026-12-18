"""IQ Quality: a receiver's DC offset, gain and phase imbalance, image rejection and LO leakage"""
import numpy as np

from ..measure import iqquality
from ..measure.dual import mean_db
from .base import About, plot
from .frame import GREEN, RED, YELLOW, Axis, Frame, Marker, Trace
from .freq import FreqPlot
from .parse import fmt_hz
from .settings import Setting
from .source import RT

MODES = ("blind", "tone")


@plot("IQ Quality")
class IQQuality(FreqPlot):
    """How good the receiver's IQ is. **blind** needs no test signal: with noise, or a band of many signals, I and Q of a
    perfect receiver are equally strong and uncorrelated, so their difference is the gain and phase imbalance and gives the image
    rejection. **tone** takes a single tone (a generator, or a transmitter in loopback): the image is the tone's mirror about
    the centre, and LO leakage is what sits at the centre, both in dB below the tone. The DC offset is the block's mean either way.
    The plot shows the spectrum with the centre and, in tone mode, the tone and image marked"""
    TITLE = "IQ Quality"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="The block's samples: their mean, the powers and correlation of I and Q (blind), or a Hann windowed spectrum (tone)",
        shows="The spectrum, with the centre and (tone) the tone and its image marked; the DC offset, gain and phase imbalance and image rejection as readout",
        use=("Check a receiver's IQ balance before trusting an image or a spur", "Measure image rejection and LO leakage from a tone",
             "See how the DC offset or the imbalance changes with gain, frequency or temperature"),
        cost=0.45,
    )
    SETTINGS = FreqPlot.SETTINGS + (
        Setting("mode", "Mode", "select", default=MODES[0], options=MODES, group="Measurement", help="blind (noise or many signals), or one tone"),
    )

    def render(self):
        rows = self.psd_rows(RT, smooth=False)
        x = np.asarray(self.source.samples)
        if not len(rows) or len(x) < 64:
            return None
        x = x[: 1 << (len(x).bit_length() - 1)] # a power of two: the spectrum's bins are exact
        tone = self.mode == MODES[1] # type: ignore
        q = iqquality.tone(x) if tone else iqquality.blind(x)
        y = mean_db(rows)
        f = self.bin_freqs(len(y))
        fs, cf = self.source.fs, self.source.cf
        readout = [("DC offset", f"{q.dc.real:+.4f} {q.dc.imag:+.4f}j ({q.dc_dbfs:.1f} dBFS)"),
                   ("Gain imbalance", f"{q.gain_db:+.3f} dB"), ("Phase imbalance", f"{q.phase_deg:+.2f} deg"),
                   ("Image rejection", f"{q.image_rejection_db:.1f} dB (from the imbalance)")]
        marks = [Marker(cf, 0, "DC", RED, "vline")]
        if tone and not np.isnan(q.tone_hz):
            tone_hz = q.tone_hz / len(x) * fs
            readout += [("Tone", fmt_hz(cf + tone_hz)), ("Image", f"{q.image_dbc:.1f} dBc at {fmt_hz(cf - tone_hz)}"),
                        ("LO leakage", f"{q.leakage_dbc:.1f} dBc")]
            marks += [Marker(cf + tone_hz, float(np.interp(cf + tone_hz, f, y)), "tone", GREEN),
                      Marker(cf - tone_hz, float(np.interp(cf - tone_hz, f, y)), "image", YELLOW)]
        lo, hi = float(y.min()), float(y.max())
        return Frame([Axis(xmin=float(f[0]), xmax=float(f[-1]), ymin=lo - 5, ymax=hi + 10, xfmt="freq", xlabel="Frequency",
                           ylabel="Level (dB)", traces=[Trace(y, f, color=YELLOW, name="spectrum")], markers=marks)],
                     title=self.TITLE, readout=readout)
