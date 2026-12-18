"""Analog measurements: phase noise of a carrier (AM / FM / PM / SSB demodulation is in plots.dsp.analog, on rpps)"""
import numpy as np

from ..measure import counter, phasenoise, units
from ..measure.windows import WindowLUT
from .base import About, Plot, plot
from .frame import GREEN, YELLOW, Axis, Frame, Trace
from .freq import to_psd
from .parse import fmt_hz, freq_text, hz
from .settings import Setting
from .source import RT


def _db(v: float) -> float:
    return float(10 * np.log10(max(v, units.FLOOR)))

@plot("Phase Noise")
class PhaseNoise(Plot):
    """Single sideband phase noise L(f) of a carrier in dBc/Hz against the offset from it, on a log axis, with the
    integrated phase noise (rms degrees) and jitter. The spectrum method: the noise density at each offset over the
    carrier's power, so the analyzer's own noise and its window's skirt set the floor, and the resolution (the FFT size)
    the closest offset. `Method` **phase** reads the carrier's phase instead (mixed to baseband, unwrapped, its density): no window
    skirt, so closer offsets and lower floors, until the receiver's own noise on the carrier (the readout says where). **cross**
    does that on both channels of a pair (`--pair`) fed the same carrier and keeps what they share, so the receivers' noise
    averages away and the oscillator's is left (a bin can come out negative: it is shown at its size)"""
    TITLE = "Phase Noise"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="Spectrum method: large FFTs (spanning blocks) averaged, the carrier's power from its main lobe, the noise density at each "
             "offset over it. Phase method: the carrier mixed to baseband and its unwrapped phase's density (about six times the cost). "
             "Cross method: that on both channels of a pair, keeping what they share",
        shows='L(f) in dBc/Hz against the offset from the carrier on a log axis; the integrated phase noise and jitter, and with Trend the '
              'integrated noise of each block against time',
        use=('Characterize an oscillator or synthesizer', 'Compare reference sources',
             "Reach closer offsets and lower floors than the spectrum method with the phase method, or below a receiver's own noise with two channels (cross)"),
        cost=0.89, # the spectrum method; the phase and cross methods cost about 6 (the baseband and unwrapped phase of a block)
    )
    SETTINGS = (
        Setting("method", "Method", "select", default="spectrum", options=("spectrum", "phase", "cross"), reset=True, group="Processing",
                help="spectrum: noise beside the carrier in an FFT; phase: the carrier's phase against time; cross: that on both channels of a pair, the receivers' own noise averaged away"),
        Setting("max_offset", "Max offset", "text", default="", coerce=freq_text, hint="an eighth of the rate", group="Processing", reset=True,
                help="phase and cross: the farthest offset kept, the band around the carrier the receiver's noise is let in over"),
        Setting("window", "Window", "select", default="blackman", options=tuple(WindowLUT), reset=True, group="Processing",
                help="FFT window, a narrow main lobe reaches closer offsets"),
        Setting("pn_nfft", "FFT size", "int", default=0, min=0, max=1 << 20, step=1024, hint="0 = analyzer's", reset=True,
                group="Processing", help="larger reaches closer offsets (frames span blocks)"),
        Setting("avg_count", "Averages", "int", default=20, min=1, max=10000, reset=True, group="Processing",
                help="frames averaged (running average)"),
        Setting("carrier", "Carrier", "text", default="", coerce=freq_text, hint="strongest", group="Measurement",
                help="the carrier's frequency, blank for the strongest"),
        Setting("sideband", "Sideband", "select", default="upper", options=("upper", "lower", "both"), group="Measurement",
                help="offsets above, below, or the mean of both"),
        Setting("int_lo", "Integrate from", "text", default="", coerce=freq_text, hint="closest", group="Measurement",
                help="lowest offset integrated"),
        Setting("int_hi", "Integrate to", "text", default="", coerce=freq_text, hint="farthest", group="Measurement",
                help="highest offset integrated"),
        Setting("trend", "Trend", "check", default=False, group="Display",
                help="also draw the integrated phase noise (degrees rms) of each block against time: how the oscillator settles or drifts"),
        Setting("smooth", "Points", "int", default=200, min=0, max=5000, group="Display",
                help="log spaced points drawn (each the mean of its bins), 0 for every bin"),
    )

    LOBE = 4 # bins either side of the carrier that are its main lobe (its power), not noise

    def reset(self):
        self.avg = None
        self.count = 0
        self._trend: list[float] = []
        self._tkey = None

    def phase_render(self):
        """The phase and cross methods: the density of the carrier's phase (of both channels, for cross) in the block"""
        src = self.source
        fs, cross = src.fs, self.method == "cross"
        if cross and not src.paired:
            return Frame([Axis(xlog=True, xfmt="freq", ylabel="dBc/Hz")], title=self.TITLE,
                         readout=[("Cross", "needs a second receiver: a second channel (the Radio controls, or --pair N) or a second radio (--device-b)")])
        xa = np.asarray(src.samples)
        span = 2 * (hz(self.max_offset, fs / 8) if self.max_offset else fs / 8) # type: ignore
        if len(xa) < 256 or span > fs:
            return None
        carrier = hz(self.carrier, 0) - src.cf if self.carrier else counter.count(xa, fs).freq # type: ignore
        try:
            za, rate = phasenoise.baseband(xa, fs, carrier, span)
            pa, slips = phasenoise.phase(za)
            pb = phasenoise.phase(phasenoise.baseband(np.asarray(src.model.samples_b), fs, carrier, span)[0])[0] if cross else None
            nfft = min(int(self.pn_nfft) or src.nfft, len(pa) // 2) # type: ignore
            d = phasenoise.density(pa, rate, nfft, pb)
        except ValueError as e:
            return Frame([Axis(xlog=True, xfmt="freq", ylabel="dBc/Hz")], title=self.TITLE, readout=[("Phase noise", str(e))])
        keep = d.freq <= span / 2
        lin = d.L[keep]
        if self.avg is None or len(self.avg) != len(lin):
            self.avg, self.count = lin, 0
        self.count = min(self.count + 1, self.avg_count) # type: ignore
        a = 1 / self.count
        self.avg = self.avg * (1 - a) + lin * a
        head = [("Method", "phase of the carrier" + (" on two channels (cross)" if cross else "")),
                ("Carrier", fmt_hz(src.cf + carrier)), ("Resolution", fmt_hz(d.df)), ("Segments", f"{d.segments} per block, {self.count} blocks")]
        if not cross: # the noise beside the carrier, all of it taken as the receiver's: a ceiling for the floor
            z = za * np.exp(-1j * (np.unwrap(np.angle(za)) - pa)) # the carrier's turn (its offset from the bin) taken out, so its mean is its size
            pc = abs(np.mean(z)) ** 2
            pn = float(np.mean(np.abs(z - np.mean(z)) ** 2))
            if pc > 0 and pn > 0:
                head.append(("Floor", f"at most {phasenoise.floor(10 * np.log10(pc / pn), span):.1f} dBc/Hz: the noise in the band, oscillator's included; cross removes the receivers' share"))
        if slips:
            head.append(("Phase slips", f"{slips} jumps over 0.8 pi: the carrier is under the noise here, the floor is the noise's"))
        return self.finish(d.freq[keep], self.avg, d.df, src.cf + carrier, head)

    def finish(self, off, rel, df, fc, readout):
        """The frame from L (linear, 1/Hz relative to the carrier, `rel`) at the offsets `off`: its smoothed trace, L at decades,
        the integral and the jitter"""
        x, y = off, rel
        if self.smooth and len(off) > self.smooth:
            edges = np.geomspace(off[0], off[-1] * (1 + 1e-9), self.smooth + 1)
            j = np.digitize(off, edges) - 1
            cnt = np.bincount(j, minlength=self.smooth)
            keep = cnt > 0
            x = (np.bincount(j, off, self.smooth) / np.maximum(cnt, 1))[keep]
            y = (np.bincount(j, rel, self.smooth) / np.maximum(cnt, 1))[keep]
        ydb = 10 * np.log10(np.maximum(np.abs(y), units.FLOOR)) # a cross spectrum can be under zero: drawn at its size
        lo = hz(self.int_lo, off[0]) if self.int_lo else off[0]
        hi = hz(self.int_hi, off[-1]) if self.int_hi else off[-1]
        band = (off >= lo) & (off <= hi)
        var = 2 * float(np.sum(rel[band]) * df) # rad^2: both sidebands of the single sideband density
        rms = np.sqrt(max(var, 0.0))
        readout = list(readout)
        for o in (1e2, 1e3, 1e4, 1e5, 1e6):
            if off[0] <= o <= off[-1]:
                v = float(np.interp(o, off, rel))
                readout.append((f"L({fmt_hz(o).replace(' ', '')})", f"{10 * np.log10(max(abs(v), units.FLOOR)):.1f} dBc/Hz" + (" (negative: under the residual)" if v < 0 else "")))
        readout.append(("Integrated", f"{np.degrees(rms):.3g}° rms ({fmt_hz(lo)} to {fmt_hz(hi)})"))
        if fc > 0:
            readout.append(("Jitter", f"{rms / (2 * np.pi * fc) * 1e12:.3g} ps rms"))
        top, btm = float(np.ceil(ydb.max() / 10) * 10 + 10), float(np.floor(ydb.min() / 10) * 10 - 10)
        axes = [Axis(
            xmin=float(off[0]), xmax=float(off[-1]), xlog=True, xfmt="freq", ymin=btm, ymax=top,
            xlabel="Offset", ylabel="dBc/Hz", traces=[Trace(ydb, x, color=YELLOW, name="pn")],
        )]
        if self.trend: # type: ignore
            key = (self.source.epoch, self.source.seq)
            if key != self._tkey:
                self._tkey = key
                self._trend.append(float(np.degrees(rms)))
                del self._trend[:-500]
            t = np.arange(len(self._trend), dtype=np.float64) - len(self._trend) + 1 # blocks back from the newest
            v = np.array(self._trend)
            axes.append(Axis(xmin=float(min(t[0], -1.0)), xmax=0.0, ymin=float(v.min()) * 0.9, ymax=float(max(v.max() * 1.1, v.min() * 0.9 + 1e-6)),
                             xlabel="Blocks ago", ylabel="Integrated (deg rms)", traces=[Trace(v, t, color=GREEN, name="trend")]))
            if len(v) > 1:
                readout.append(("Trend", f"{v[-1]:.3g}° now, {v.min():.3g}° to {v.max():.3g}° over {len(v)} blocks"))
        return Frame(axes, title=self.TITLE, readout=readout)

    def render(self):
        src = self.source
        if self.method != "spectrum": # type: ignore
            return self.phase_render()
        nfft = self.pn_nfft or src.nfft
        spectra = src.spectra(RT, self.window, nfft)
        if len(spectra):
            lin = units.db_to_lin(to_psd(spectra, src.fs, self.window, "dB/Hz")).mean(axis=0) # power per Hz
            if self.avg is None or len(self.avg) != nfft:
                self.avg, self.count = lin, 0
            self.count = min(self.count + len(spectra), self.avg_count)
            a = len(spectra) / self.count
            self.avg = self.avg * (1 - min(a, 1)) + lin * min(a, 1)
        if self.avg is None:
            return None
        df = src.fs / nfft
        freqs = src.freq_range()[0] + np.arange(nfft) * df
        k = int(np.argmin(np.abs(freqs - hz(self.carrier, 0)))) if self.carrier else int(np.argmax(self.avg))
        L = self.LOBE
        pc = float(np.sum(self.avg[max(0, k - L):k + L + 1]) * df) # the carrier's power: its main lobe
        up = self.avg[k + L + 1:]
        down = self.avg[:max(0, k - L)][::-1]
        if self.sideband == "upper":
            side = up
        elif self.sideband == "lower":
            side = down
        else:
            m = min(len(up), len(down))
            side = (up[:m] + down[:m]) / 2
        title = self.TITLE
        if len(side) < 4:
            return Frame([Axis(xlog=True, xfmt="freq", ylabel="dBc/Hz")], title=title,
                         readout=[("Carrier", fmt_hz(freqs[k])), ("Offsets", "none on this side")])
        off = (np.arange(len(side)) + L + 1) * df
        head = [("Carrier", f"{fmt_hz(freqs[k])}, {_db(pc):.1f} dBFS"), ("RBW", fmt_hz(df * 1.5))]
        return self.finish(off, side / pc, df, freqs[k], head) # dBc/Hz, linear
