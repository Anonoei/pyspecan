"""Loopback: tones sent from the radio's transmitter to its receiver to measure the path between them"""
import numpy as np

from ..measure import iqquality, loopback
from .base import About, Plot, plot
from .frame import BLUE, GREEN, YELLOW, Axis, Frame, Marker, Trace
from .parse import fmt_hz
from .settings import Setting

TESTS = ("response", "linearity", "image")


@plot("Loopback")
class Loopback(Plot):
    """Self tests of a radio on its own transmitter and receiver, run with **Run**: **response** steps a tone across the band
    and plots the path's gain against frequency (its flatness); **linearity** steps a tone's level and plots the gain and SINAD
    against it, with the small signal gain, the input level the gain falls 1 dB at and the best SINAD (the dynamic range);
    **image** sends one tone and reads the image (its mirror about the centre) and the LO leakage (at the centre) in dB below it.
    It **transmits**, a tone at a time: only with --allow-tx and `Transmit` on, with the transmitter cabled to the receiver
    through an attenuator (a tone at full scale into the receiver can damage it), the transmit gain set (a radio's own controls)
    and the amplitude low. What is measured is the transmitter and receiver together and the cable, not the receiver alone"""
    TITLE = "Loopback"
    CATEGORY = "Measurements"
    NEEDS_RADIO = True
    ACTIONS = ("run",)
    ABOUT = About(
        data="An active measurement: tones transmitted one at a time at the radio's sample rate and received back (needs --allow-tx and a "
             "cabled path), each fitted at its known frequency; the gain, and the SINAD of what is left of the capture",
        shows="Response: gain against frequency. Linearity: gain and SINAD against the input level. Image: the spectrum's image and leakage "
              "levels in the readout",
        use=("See how flat the path is across the band", "Find the compression point and the dynamic range of the radio in loopback",
             "Measure image rejection and LO leakage against a known tone"),
        cost=1.0,
    )
    SETTINGS = (
        Setting("transmit", "Transmit", "check", default=False, group="Stimulus", saved=False,
                help="allow the radio to transmit the tones (it also needs --allow-tx): the transmitter must be cabled to the receiver through an attenuator. Not saved in layouts or presets"),
        Setting("clean", "Clean transmit", "check", default=False, group="Stimulus", advanced=True,
                help="calibrate the transmitter before sending, where the radio can (its image and LO leakage drop), at the price of a short carrier pulse before the first sample"),
        Setting("test", "Test", "select", default=TESTS[0], options=TESTS, group="Stimulus", reset=True),
        Setting("amplitude", "Amplitude", "number", default=0.1, min=0.001, max=1.0, step=0.01, group="Stimulus",
                help="the tone's level, a fraction of full scale (the highest level of the linearity test): keep it low"),
        Setting("offset", "Tone offset", "number", default=0.1, min=-0.45, max=0.45, step=0.01, group="Stimulus",
                help="the tone's frequency from the centre, a share of the sample rate (image)"),
        Setting("steps", "Steps", "int", default=15, min=3, max=64, group="Stimulus", help="tones sent: frequencies (response) or levels (linearity)"),
        Setting("range", "Level range", "number", default=50.0, min=10.0, max=90.0, step=5, group="Stimulus", help="linearity: dB from the amplitude down to the lowest tone"),
        Setting("duration", "Duration", "number", default=2.0, min=0.2, max=50.0, step=0.5, group="Stimulus", advanced=True, help="each tone's length [ms]"),
        Setting("tail", "Capture after", "number", default=20.0, min=1.0, max=2000.0, step=10, group="Stimulus", advanced=True,
                help="how long to keep receiving after each tone [ms]: it must cover the radio's own delay (a simulated radio on the air hears it 100 ms late)"),
    )

    def reset(self):
        self._res: dict | None = None
        self._error = ""

    def act(self, action):
        if action != "run":
            return super().act(action)
        src = self.source
        if why := src.why_not_transmit(bool(self.transmit)): # type: ignore
            raise ValueError(why)
        fs, test, steps = src.fs, str(self.test), int(self.steps) # type: ignore
        n = max(512, int(float(self.duration) * 1e-3 * fs)) # type: ignore
        amp, tail = float(self.amplitude), float(self.tail) * 1e-3 # type: ignore
        off = float(self.offset) * fs # type: ignore
        if test == "response":
            points = [(f, amp) for f in np.linspace(-0.4 * fs, 0.4 * fs, steps) if abs(f) > 1e-6 * fs] # not at the center: DC and LO leakage are there
        elif test == "linearity":
            points = [(off, amp * 10 ** (-d / 20)) for d in np.linspace(float(self.range), 0.0, steps)] # type: ignore
        else:
            if not off:
                raise ValueError("the image of a tone at the center is the tone itself: set Tone offset away from 0")
            points = [(off, amp)]
        rows = []
        for f, a in points:
            x, _ = src.stimulate(loopback.tone_burst(n, f, fs, a), tail, clean=bool(self.clean)) # type: ignore
            x = np.asarray(x)
            t = loopback.read_tone(x, f, fs, a)
            row = {"f": f, "amp": a, "tone": t}
            if test == "image" and t is not None:
                seg = x[t.start:t.start + t.n]
                row["quality"] = iqquality.tone(seg[: 1 << (len(seg).bit_length() - 1)])
            rows.append(row)
        self._res = {"test": test, "rows": rows, "cf": src.cf, "fs": fs}

    def _empty(self, why: str):
        return Frame([Axis()], title=self.TITLE, readout=[("Loopback", why)])

    def render(self):
        if not self.source.can_transmit():
            return self._empty("needs a live radio that transmits, and --allow-tx")
        r = self._res
        if r is None:
            return self._empty("cable the transmitter to the receiver through an attenuator, turn Transmit on, choose a test and press Run")
        rows = [x for x in r["rows"] if x["tone"] is not None]
        if not rows:
            return self._empty("no tone was found in what was received: check the cabling, raise the transmit or receive gain, or lengthen 'Capture after'")
        cf = r["cf"]
        gain = np.array([20 * np.log10(max(abs(x["tone"].gain), 1e-12)) for x in rows])
        sinad = np.array([x["tone"].sinad_db for x in rows])
        if r["test"] == "response":
            f = np.array([cf + x["f"] for x in rows])
            axis = Axis(xmin=float(f[0]), xmax=float(f[-1]), ymin=float(gain.min()) - 2, ymax=float(gain.max()) + 2, xfmt="freq", xlabel="Frequency",
                        ylabel="Path gain (dB)", traces=[Trace(gain, f, color=GREEN, name="gain")])
            return Frame([axis], title=self.TITLE, readout=[("Tones", f"{len(rows)} of {len(r['rows'])} found"),
                         ("Gain", f"{float(gain.mean()):.2f} dB mean"), ("Flatness", f"{float(np.ptp(gain)):.2f} dB peak to peak, {fmt_hz(f[0])} to {fmt_hz(f[-1])}"),
                         ("SINAD", f"{float(sinad.min()):.1f} dB lowest")])
        if r["test"] == "linearity":
            level = np.array([20 * np.log10(x["amp"]) for x in rows])
            ok = sinad >= 15 # a tone near the noise reads its own noise as gain: not the small signal gain
            lv, gn = (level[ok], gain[ok]) if ok.sum() >= 3 else (level, gain)
            p1 = loopback.compression(lv, gn)
            small = float(np.median(gn[np.argsort(lv)][: max(1, len(gn) // 3)]))
            axes = [Axis(xmin=float(level[0]), xmax=float(level[-1]), ymin=float(gain.min()) - 2, ymax=float(gain.max()) + 2, ylabel="Path gain (dB)",
                         traces=[Trace(gain, level, color=GREEN, name="gain")], markers=[Marker(p1, small - 1, "1 dB", YELLOW)] if p1 is not None else []),
                    Axis(xmin=float(level[0]), xmax=float(level[-1]), ymin=float(sinad.min()) - 3, ymax=float(sinad.max()) + 3, xlabel="Tone level (dBFS sent)",
                         ylabel="SINAD (dB)", traces=[Trace(sinad, level, color=BLUE, name="SINAD")])]
            return Frame(axes, title=self.TITLE, readout=[("Small signal gain", f"{small:.2f} dB"),
                         ("1 dB compression", f"{p1:.1f} dBFS sent" if p1 is not None else "not reached: raise the amplitude"),
                         ("Best SINAD", f"{float(sinad.max()):.1f} dB at {float(level[int(np.argmax(sinad))]):.1f} dBFS sent"),
                         ("Tones", f"{len(rows)} of {len(r['rows'])} found")])
        t, q = rows[0]["tone"], rows[0].get("quality")
        readout = [("Tone", f"{fmt_hz(cf + rows[0]['f'])}, {t.power_db:.1f} dBFS received"), ("SINAD", f"{t.sinad_db:.1f} dB")]
        if q is not None and not np.isnan(q.image_dbc):
            readout += [("Image", f"{q.image_dbc:.1f} dBc at {fmt_hz(cf - rows[0]['f'])}"), ("LO leakage", f"{q.leakage_dbc:.1f} dBc"),
                        ("DC offset", f"{abs(q.dc):.4f} FS"), ("Note", "the transmitter's own image and leakage are in these too")]
        return Frame([Axis()], title=self.TITLE, readout=readout)
