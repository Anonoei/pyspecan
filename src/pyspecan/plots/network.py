"""Network: a stimulus sent through what is cabled between the transmitter and the receiver, and what comes back: the transfer
function (S21) or the reflection against distance (a TDR, S11)"""
import numpy as np

from ..measure import network
from .base import About, Plot, plot
from .frame import GREEN, YELLOW, Axis, Band, Frame, Marker, Trace, fmt_time
from .parse import fmt_hz
from .settings import Setting

STANDARDS = ("measure", "short", "open", "load", "clear")
MODES = ("S21 transfer", "S21 polar", "S11 reflection", "S11 Smith chart")


@plot("Network")
class Network(Plot):
    """A network analyzer and time domain reflectometer on the radio's own transmitter and receiver. Each update transmits one
    chirp across `Span` of the sample rate and receives it back: through a device from the transmit port to the receive port
    (S21: gain and group delay, with the coherence that says how much of what came back is the stimulus), or off a device on a
    cable through a coupler (S11): the reflection against frequency, calibrated with a short, an open and a load (choose each
    in `Standard`, then Measure), and turned into the reflection against distance, so a peak is an impedance change at that
    length of cable (`Velocity factor`). It **transmits**: only with --allow-tx and its `Transmit` setting on, with the
    transmitter cabled to the receiver or a load and the transmit gain set (a radio's own controls); keep the amplitude low.
    Transmit and receive must share a clock (one radio). Not tried on hardware: the numbers are as good as the cabling and the
    calibration"""
    TITLE = "Network"
    CATEGORY = "Measurements"
    NEEDS_RADIO = True
    ABOUT = About(
        data="An active measurement: one chirp transmitted at the radio's sample rate and received back (needs --allow-tx and a "
             "cabled path), aligned by its delay; the transfer function by Welch cross and power spectra, and for a reflection the "
             "one-port calibration and an inverse FFT",
        shows="S21: gain (dB) and group delay against frequency, or its locus in the complex plane (polar), the coherence in the readout. "
              "S11: the reflection against distance with its peaks, or on a Smith chart with the impedance, return loss and VSWR",
        use=("Measure a filter, an amplifier or a cable's loss between the transmit and receive ports",
             "Find a fault or a mismatch along a cable from where it reflects (TDR)",
             "Measure the delay of a path, as the radio's own latency is measured"),
        cost=1.0,
    )
    ACTIONS = ("capture",)
    _shot = None        # the last capture, analysed again as the settings change (a mode change resets a plot, not this)
    _shot_new = False   # a reflection capture not yet kept as a standard
    _seen = None        # the block of the last transmission: stopped, drawing it again does not transmit again
    _got = None         # what the last transmission gave
    _stored = None      # the standard kept since `Standard` was chosen: the updates after it leave it alone
    SETTINGS = (
        Setting("transmit", "Transmit", "check", default=False, group="Stimulus", saved=False,
                help="allow the radio to transmit the stimulus (it also needs --allow-tx): the transmitter must be cabled to the receiver or a load. Not saved in layouts or presets"),
        Setting("clean", "Clean transmit", "check", default=False, group="Stimulus", advanced=True,
                help="calibrate the transmitter before sending, where the radio can (its image and LO leakage drop), at the price of a short carrier pulse before the first sample"),
        Setting("continuous", "Continuous", "check", default=True, group="Stimulus",
                help="transmit on every update; off, the stimulus is sent only by the Capture action and the last capture is analysed again as the settings change (one capture for each short, open and load)"),
        Setting("mode", "Measurement", "select", default=MODES[0], options=MODES, group="Stimulus", reset=True),
        Setting("span", "Span", "number", default=0.8, min=0.1, max=0.95, step=0.05, group="Stimulus",
                help="the share of the sample rate the chirp covers (the edges roll off in the radio's filters)"),
        Setting("duration", "Duration", "number", default=2.0, min=0.1, max=100.0, step=0.5, group="Stimulus",
                help="the chirp's length [ms]: longer carries more energy, so a better coherence"),
        Setting("amplitude", "Amplitude", "number", default=0.1, min=0.001, max=1.0, step=0.01, group="Stimulus",
                help="the chirp's level, a fraction of full scale: keep it low (the transmit gain adds to it)"),
        Setting("tail", "Capture after", "number", default=20.0, min=1.0, max=2000.0, step=10, group="Stimulus", advanced=True,
                help="how long to keep receiving after the chirp is sent [ms]: it must cover the path's delay and the radio's own (a simulated radio on the air hears it 100 ms late)"),
        Setting("nfft", "FFT size", "int", default=512, min=64, max=8192, group="Analysis", advanced=True,
                help="the points of each segment of the transfer function: the frequency resolution"),
        Setting("standard", "Standard", "select", default=STANDARDS[0], options=STANDARDS, group="Reflection",
                help="S11: connect a short, an open or a load where the device goes and choose it: the next transmission (or "
                     "Capture, which also takes it again) is kept as that standard. Then Measure; clear forgets all three"),
        Setting("vf", "Velocity factor", "number", default=0.66, min=0.1, max=1.0, step=0.01, group="Reflection",
                help="the speed of the signal in the cable as a fraction of light's (polyethylene coax: 0.66)"),
        Setting("z0", "Line impedance", "number", default=50.0, min=1.0, max=1000.0, step=1, group="Reflection",
                help="the impedance [ohm] the Smith chart is normalised to and the readout's impedance is of"),
        Setting("window", "Window", "select", default="hann", options=tuple(network.WINDOWS), group="Reflection", advanced=True,
                help="against the band's edges, which ring: hann (little ringing), hamming, blackman (least), none (narrowest peaks, most ringing)"),
        Setting("gate_start", "Gate start", "number", default=0.0, min=0.0, max=10000.0, step=0.1, group="Reflection", advanced=True,
                help="gating: keep only the reflections from this distance [m] (the response of what is farther is what S11 then shows); both 0 is no gate"),
        Setting("gate_stop", "Gate stop", "number", default=0.0, min=0.0, max=10000.0, step=0.1, group="Reflection", advanced=True,
                help="gating: ... to this distance [m]"),
        Setting("threshold", "Peak threshold", "number", default=0.1, min=0.001, max=1.0, step=0.01, group="Reflection", advanced=True,
                help="reflections smaller than this (|reflection coefficient|) are not listed"),
    )

    def _empty(self, why: str):
        return Frame([Axis()], title=self.TITLE, readout=[("Network", why)])

    def _measure(self):
        """One stimulus sent and received: (tf, lag, peak, n, half, burst) or a Frame saying why not"""
        src = self.source
        if why := src.why_not_transmit(bool(self.transmit)): # type: ignore
            return self._empty(why)
        fs = src.fs
        n = max(1024, int(float(self.duration) * 1e-3 * fs)) # type: ignore
        nfft = min(int(self.nfft), n // 2) # type: ignore
        half = float(self.span) * fs / 2 # type: ignore
        try:
            burst = network.chirp(n, -half, half, fs).astype(np.complex64) * np.float32(self.amplitude) # type: ignore
            x, _ = src.stimulate(burst, float(self.tail) * 1e-3, clean=bool(self.clean)) # type: ignore
            x = np.asarray(x)
            lag, peak = network.delay(burst, x, fs)
            k = int(round(lag * fs))
            prev = getattr(self, "_k", None)
            weak = peak < 0.05 # a matched load reflects nothing: the alignment found before holds (the delay is the same each time)
            reflection = self.mode in MODES[2:] # type: ignore
            if prev is not None and (reflection or not weak and abs(k - prev) <= 2): # a reflection keeps the alignment of its standards
                k, lag = prev, prev / fs
            elif weak:
                return self._empty(f"the stimulus was not found in what was received (correlation {peak:.3f}): cable the transmitter to the receiver, raise the transmit or receive gain")
            if not weak and not (reflection and prev is not None):
                self._k = k
            if k < 0 or k + n > len(x):
                return self._empty("the stimulus was cut off by the end of the capture")
            tf = network.transfer(burst, x[k:k + n], fs, nfft)
        except Exception as e: # not allowed, no timed start, a lost stream: say so on the plot
            return self._empty(str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}")
        return tf, lag, peak, n, half

    def act(self, action):
        if action != "capture":
            return super().act(action)
        got = self._measure()
        if isinstance(got, Frame):
            raise ValueError(dict(got.readout)["Network"])
        self._shot, self._shot_at = got, (self.source.cf, self.source.fs)
        if self.mode in MODES[2:]: # type: ignore
            self._shot_new = True # a reflection's capture is kept as the standard chosen now

    def render(self):
        fresh = False # a transmission of this update
        if self.continuous: # type: ignore
            block = (self.source.epoch, self.source.seq)
            if block != self._seen or self.source.playing:
                self._seen, self._got, fresh = block, self._measure(), True
            got = self._got
            if isinstance(got, Frame) and not fresh: # why it did not transmit may not hold any more
                why = self.source.why_not_transmit(bool(self.transmit)) # type: ignore
                got = self._empty(why or "step or play to transmit")
        else:
            got = getattr(self, "_shot", None)
            if got is not None and self._shot_at != (self.source.cf, self.source.fs):
                got = self._shot = None # it was of another band
            if got is None:
                return self._empty("single capture: cable the transmitter, turn Transmit on and press Capture (for S11, once for each short, open and load)")
        if isinstance(got, Frame):
            return got
        src = self.source
        tf, lag, peak, n, half = got
        fs = src.fs
        inside = np.abs(tf.freq) <= half * 0.95 # the chirp's edges and the radio's filters roll off
        f, h, coh = tf.freq[inside], tf.h[inside], tf.coherence[inside]
        absf = src.cf + f
        readout = [("Stimulus", f"chirp {fmt_hz(2 * half)} wide, {n / fs * 1e3:.3g} ms, {float(self.amplitude):.3g} FS"), # type: ignore
                   ("Delay", f"{fmt_time(lag)}, with the radio's own latency ({peak:.2f} correlation)"), ("Coherence", f"{float(np.mean(coh)):.3f} mean, {float(np.min(coh)):.3f} lowest")]
        if self.mode == MODES[1]: # type: ignore
            return self._polar(h, readout)
        if self.mode == MODES[0]: # type: ignore
            mag = 20 * np.log10(np.maximum(np.abs(h), 1e-12))
            gd = -np.gradient(np.unwrap(np.angle(h)), 2 * np.pi * f) * 1e9 # what is left of the delay by frequency: the bulk is aligned out (the readout)
            lo_gd, hi_gd = np.percentile(gd, [2, 98]) # a noisy band edge does not set the scale
            pad = max(1.0, 0.25 * float(hi_gd - lo_gd))
            axes = [Axis(xmin=float(absf[0]), xmax=float(absf[-1]), ymin=float(mag.min()) - 3, ymax=float(mag.max()) + 3, xfmt="freq",
                         xlabel="Frequency", ylabel="S21 (dB)", traces=[Trace(mag, absf, color=GREEN, name="S21")]),
                    Axis(xmin=float(absf[0]), xmax=float(absf[-1]), ymin=float(lo_gd) - pad, ymax=float(hi_gd) + pad, xfmt="freq",
                         xlabel="Frequency", ylabel="Group delay beyond the bulk (ns)", traces=[Trace(gd, absf, name="delay")])]
            readout += [("Gain", f"{float(np.mean(mag)):.2f} dB mean, {float(mag.min()):.2f} to {float(mag.max()):.2f} dB")]
            return Frame(axes, title=self.TITLE, readout=readout)
        return self._reflection(f, h, absf, readout, fresh)

    def _reflection(self, f, h, absf, readout, fresh: bool):
        """S11: the standards kept, the calibration when all three are, the distance trace"""
        cal = getattr(self, "_cal", None)
        key = (self.source.cf, self.source.fs, len(f), float(self.span)) # type: ignore
        if cal is None or getattr(self, "_key", None) != key:
            cal = self._cal = {}
            self._key, self._k, self._stored = key, None, None # another tuning, band or length: what was kept is of another, and the next capture sets the alignment the standards share
        std = str(self.standard) # type: ignore
        if std == "clear":
            cal.clear()
            self._k = None
        elif std != "measure" and (self._shot_new or fresh and std != self._stored): # once: what is connected later is not it
            cal[std], self._stored = h, std
        if std not in ("short", "open", "load"):
            self._stored = None
        self._shot_new = False
        have = [s for s in ("short", "open", "load") if s in cal]
        calibrated = len(have) == 3
        gamma = network.calibrate(h, cal["short"], cal["open"], cal["load"]) if calibrated else h / max(float(np.max(np.abs(h))), 1e-12)
        g0, g1 = float(self.gate_start), float(self.gate_stop) # type: ignore
        gated = g1 > g0
        raw = gamma # the distance trace shows what the gate cuts from, the Smith chart what it leaves
        if gated:
            gamma = network.gate(f, gamma, float(self.vf), g0, g1, str(self.window)) # type: ignore
        have_text = "short, open and load" if calibrated else f"not calibrated (have {', '.join(have) or 'none'}): connect a short, an open and a load and choose each"
        if gated:
            readout = readout + [("Gate", f"{g0:g} to {g1:g} m")]
        if self.mode == MODES[3]: # type: ignore
            return self._smith(f, gamma, absf, readout + [("Calibration", have_text)])
        td = network.time_domain(f, raw, float(self.vf), zeros=16, window=str(self.window)) # type: ignore
        mag = np.abs(td.impulse)
        axes = [Axis(xmin=0.0, xmax=float(td.distance[-1]), ymin=0.0, ymax=float(max(mag.max(), 0.1)) * 1.1, xlabel="Distance (m)",
                     ylabel="|reflection|" if calibrated else "|reflection| (uncalibrated, relative)",
                     traces=[Trace(mag, td.distance, color=GREEN, name="reflection")],
                     bands=[Band(g0, g1, color=YELLOW)] if gated else [])]
        peaks = network.reflections(td, float(self.threshold)) # type: ignore
        axes[0].markers = [Marker(d, m, f"{i + 1}", YELLOW) for i, (d, m) in enumerate(peaks[:5])]
        readout += [("Calibration", have_text),
                    ("Resolution", f"{td.resolution:.3g} m"), ("Range", f"{td.distance[-1]:.3g} m")]
        if std in ("short", "open", "load"):
            readout.append(("Standard", f"the {std} is kept (Capture takes it again): connect the next one and choose it, or the device and choose Measure"
                            if self._stored == std else f"step, play or Capture to measure the {std}"))
        readout += [(f"Reflection {i + 1}", f"{m:.3f} at {d:.3g} m") for i, (d, m) in enumerate(peaks[:5])] or [("Reflection", "none above the threshold")]
        return Frame(axes, title=self.TITLE, readout=readout)

    def _polar(self, h, readout):
        """S21 as a locus in the complex plane, frequency along it"""
        peak = float(max(np.max(np.abs(h)), 1e-12))
        th = np.linspace(0, 2 * np.pi, 181)
        axes = [Axis(xmin=-1.1 * peak, xmax=1.1 * peak, ymin=-1.1 * peak, ymax=1.1 * peak, square=True, xlabel="Re S21", ylabel="Im S21",
                     traces=[Trace(peak * np.sin(th), peak * np.cos(th), color="#555555", name="circle"), Trace(h.imag, h.real, color=GREEN, name="S21")])]
        readout = readout + [("Start", f"{abs(h[0]):.3f} at {np.degrees(np.angle(h[0])):.1f} deg"), ("End", f"{abs(h[-1]):.3f} at {np.degrees(np.angle(h[-1])):.1f} deg"),
                             ("Largest", f"{peak:.3f} (the circle)")]
        return Frame(axes, title=self.TITLE, readout=readout)

    def _smith(self, f, gamma, absf, readout):
        """S11 on a Smith chart: its locus over the grid of constant resistance and reactance, the impedance at the ends"""
        z0 = float(self.z0) # type: ignore
        traces = [Trace(im, re, color="#555555", name=name, width=1.0) for name, re, im in network.smith_grid()]
        traces.append(Trace(gamma.imag, gamma.real, color=GREEN, name="S11", width=2.0))
        axes = [Axis(xmin=-1.1, xmax=1.1, ymin=-1.1, ymax=1.1, square=True, xlabel="Re", ylabel="Im", traces=traces,
                     markers=[Marker(float(gamma[i].real), float(gamma[i].imag), name, GREEN) for i, name in ((0, "start"), (len(gamma) // 2, "mid"), (len(gamma) - 1, "end"))])]
        z = network.impedance(gamma, z0)
        mid = len(gamma) // 2
        fmt = lambda v: "open" if not np.isfinite(v) else f"{v.real:.1f} {v.imag:+.1f}j ohm"
        readout = readout + [("Start", f"{fmt_hz(absf[0])}: {fmt(z[0])}"), ("Middle", f"{fmt_hz(absf[mid])}: {fmt(z[mid])}"), ("End", f"{fmt_hz(absf[-1])}: {fmt(z[-1])}"),
                             ("Return loss", f"{float(-20 * np.log10(max(np.abs(gamma[mid]), 1e-9))):.1f} dB at the middle"),
                             ("VSWR", f"{float((1 + abs(gamma[mid])) / max(1 - abs(gamma[mid]), 1e-9)):.2f} at the middle")]
        return Frame(axes, title=self.TITLE, readout=readout)
