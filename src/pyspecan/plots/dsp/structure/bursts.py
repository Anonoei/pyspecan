"""Bursts: TDMA bursts demodulated one by one"""
import numpy as np
from numpy.typing import NDArray

from ....measure import trigger
from ...base import About, plot
from ...frame import BLUE, GREEN, LINE, RED, SCATTER, YELLOW, Axis, Band, Frame, Table, TableRow, Trace, fmt_time
from ...parse import fmt_hz
from ...reduce import envelope
from ...settings import Setting
from ..analyzer import analyzer, baud_of, fmt_baud
from ..common import DSPPlot, Job

SLOT_COLORS = (GREEN, BLUE, YELLOW, "#c678dd", "#56b6c2", "#e5a04b")

# --- bursts --- #
def demodulate_bursts(x: np.ndarray, Fs: float, mod: str | None, baud: float | None):
    """(rpps Bursts, the power envelope (t, dB)) of the baseband block. Runs on a Job's thread"""
    from rpps.analysis import burst
    r = burst.demodulate(x, Fs, mod=mod, baud=baud)
    p = trigger.power_db(x, max(1, int(Fs * 2e-6)))
    t, y = envelope(np.arange(len(p)) / Fs, p)
    return r, (t, y)


@plot("Bursts")
class Bursts(DSPPlot):
    """TDMA bursts of the selection, each acquired and demodulated on its own from the preamble the bursts share
    (rpps.analysis.burst): every burst boxed on the power against time, colored by its slot (red: not
    acquired), and their data symbols as one constellation. The table lists each burst's start, symbols, carrier
    offset, EVM, frame and slot. The modulation and rate are the Analysis settings', or found"""
    TITLE = "Bursts"
    CATEGORY = "Channel and signal analysis"
    FEATURES = frozenset({LINE, SCATTER})
    ABOUT = About(
        data="The analysed signal shifted to 0 Hz and filtered, all of the block; the bursts gated, the preamble they "
             "share found, each burst acquired on it and demodulated (rpps.analysis.burst), in the background",
        shows="Power against time with each burst boxed and colored by its slot; the bursts' data symbols; per burst "
              "its start, length, carrier offset, EVM, frame and slot; the frame period and slots",
        use=("Measure a TDMA signal's frame and slots", "Check each burst's carrier offset and EVM (one per transmitter)",
             "Find the preamble a network's bursts share"),
        cost=4, # the demodulation included (on its own thread)
    )
    SETTINGS = DSPPlot.SETTINGS + (
        Setting("rows", "Rows", "int", default=50, min=1, max=1000, group="Display", help="bursts listed"),
    )

    def reset(self):
        super().reset()
        self.job = Job.renew(self.__dict__.get("job"), "bursts")
        self._for = None

    def render(self):
        if not len(self.source.samples):
            return None
        an = analyzer(self.source)
        sel = an.selection(self.dsp_freq, self.dsp_bw) # type: ignore
        if sel is None:
            return Frame([Axis(xfmt="time", ylabel="dB")], title=self.TITLE, readout=[("Signal", "none found")])
        if sel.key != self._for:
            self._for = sel.key
            self.job.clear()
        x, Fs = an.block(sel)
        mod = None if self.dsp_mod == "auto" else self.dsp_mod # type: ignore
        baud = baud_of(self.dsp_baud) # type: ignore
        if len(x) >= 1024:
            self.job.submit(demodulate_bursts, x, Fs, mod, baud, copy=True)
        readout = self.sel_readout(sel)
        res = self.job.result
        if res is None: # the block's power meanwhile (or when rpps finds no bursts: what it looked at)
            p = trigger.power_db(x, max(1, int(Fs * 2e-6)))
            t, y = envelope(np.arange(len(p)) / Fs, p)
            readout += self.job.readout()
            return Frame([Axis(xmin=0.0, xmax=float(t[-1]) if len(t) > 1 else 1.0, xfmt="time", xlabel="Time", ylabel="dB",
                               traces=[Trace(y, t, color=YELLOW, name="power", width=1.0)] if len(t) else []),
                          Axis(xmin=-1.6, xmax=1.6, ymin=-1.6, ymax=1.6, square=True, xlabel="I", ylabel="Q")],
                         title=self.TITLE, readout=readout)
        r, (t, p) = res
        sps = Fs / r.baud
        boxes, rows = [], []
        data: list[NDArray[np.complexfloating]] = []
        pre: list[NDArray[np.complexfloating]] = []
        for k, b in enumerate(r.bursts, 1):
            n = len(b.symbols) if b.symbols is not None else 0
            a, z = b.start / Fs, (b.start + max(n, 1) * sps) / Fs
            color = RED if not b.ok else SLOT_COLORS[(b.slot or 0) % len(SLOT_COLORS)]
            label = f"{b.frame}.{b.slot}" if b.ok and b.slot is not None else f"B{k}"
            boxes.append(Band(a, z, color, 0.22, label))
            syms = b.symbols
            if b.ok and syms is not None: # (a burst is ok with its symbols)
                npre = len(r.preambles[b.kind]) if b.kind is not None else len(r.preamble)
                pre.append(syms[:npre])
                data.append(syms[npre:])
            if len(rows) < self.rows: # type: ignore
                rows.append(TableRow(f"B{k}", [f"B{k}", fmt_time(a), str(n),
                                               fmt_hz(b.cfo) if b.ok else "-", f"{100 * b.evm:.1f}%" if b.ok else "-",
                                               f"{b.frame} / {b.slot}" if b.ok and b.slot is not None else "-",
                                               str(b.kind) if b.ok else f"not acquired (score {b.score:.2f})"]))
        axes = [Axis(xmin=0.0, xmax=float(t[-1]) if len(t) else 1.0, xfmt="time", xlabel="Time", ylabel="dB",
                     traces=[Trace(p, t, color=YELLOW, name="power", width=1.0)], bands=boxes)]
        traces = []
        for name, parts, color in (("data", data, BLUE), ("preamble", pre, GREEN)):
            if parts:
                s = np.concatenate(parts)[-4000:]
                traces.append(Trace(s.imag, s.real, color=color, kind=SCATTER, name=name, alpha=0.5))
        axes.append(Axis(xmin=-1.6, xmax=1.6, ymin=-1.6, ymax=1.6, square=True, xlabel="I", ylabel="Q", traces=traces))
        ok = [b for b in r.bursts if b.ok]
        readout += [("Bursts", f"{len(r.bursts)} ({len(ok)} demodulated)"), ("Mod", r.mod),
                    ("Baud", fmt_baud(r.baud)),
                    ("Preamble", ", ".join(f"{len(q)} symbols" for q in (r.preambles or [r.preamble])))]
        if r.frame:
            readout += [("Frame", fmt_time(r.frame)), ("Slots", str(len(r.slots)))]
        if ok:
            readout.append(("EVM", f"{100 * np.median([b.evm for b in ok]):.1f}% median"))
        readout += self.job.readout()
        return Frame(axes, title=self.TITLE, readout=readout,
                     table=Table(["", "Start", "Symbols", "CFO", "EVM", "Frame / slot", "Kind"], rows))



