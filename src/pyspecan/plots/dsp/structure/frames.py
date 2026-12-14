"""Frame Raster: the period the symbols repeat with, and its unique word"""
import numpy as np

from .... import settings
from ...base import About, plot
from ...frame import GREEN, IMAGE, LINE, RED, YELLOW, Axis, Band, Frame, Image, Marker, Table, TableRow, Trace, fmt_time
from ...settings import SETTING_CMAP, Setting
from ..analyzer import analyzer, fmt_baud
from ..common import DSPPlot, Job


class Confirmer:
    """Which period to draw: one search's chance period does not flash a raster up, nor one miss take it away"""
    def __init__(self):
        self.clear()

    def clear(self):
        self.shown = None  # the result drawn: a confirmed period
        self.streak = []   # periods (None: none found) of the latest searches

    def feed(self, res):
        """Take a new search's result: draw its period once CONFIRM searches in a row found it, drop the one drawn
        once DROP in a row did not"""
        P = res[0].period if res is not None and res[0] is not None else None
        self.streak = (self.streak + [P])[-max(settings.dsp_structure_frames.CONFIRM, settings.dsp_structure_frames.DROP):]
        same = lambda a, b: a is not None and b is not None and abs(a - b) <= max(1, 2e-3 * b)
        last = self.streak[-settings.dsp_structure_frames.CONFIRM:]
        if len(last) == settings.dsp_structure_frames.CONFIRM and all(same(q, P) for q in last):
            self.shown = res
        elif self.shown is not None:
            if same(P, self.shown[0].period):
                self.shown = res # still there: the newest frames
            elif len(self.streak) >= settings.dsp_structure_frames.DROP and not any(same(q, self.shown[0].period) for q in self.streak[-settings.dsp_structure_frames.DROP:]):
                self.shown = None

# --- frames --- #
def find_frames(y: np.ndarray, mod: str, points: np.ndarray):
    """Of locked symbols y: (rpps Frame or None, the decided frames (rows x period, symbol indices, each row starting at
    the unique word), the coherence per position (from the unique word on), rpps' candidate periods, len(y)). Runs on a
    Job's thread"""
    from rpps.analysis.framing import frames
    fr = frames.find(y, mod, max_lag=max(16, len(y) // 8))
    if fr is None:
        return None, None, None, frames.periods(y, max_lag=max(16, len(y) // 8), top=5), len(y)
    cut = frames.cut(y, fr)
    cut = cut / np.sqrt(np.mean(np.abs(cut) ** 2))
    idx = np.argmin(np.abs(cut[..., None] - points[None, None, :]), axis=-1)
    return fr, idx, np.roll(frames.coherence(y, fr.period), -fr.uw_start), [], len(y)


@plot("Frame Raster")
class FrameRaster(DSPPlot):
    """The selection's symbols wrapped at the period they repeat with (rpps.analysis.framing.frames): one frame a row
    starting at its unique word, each symbol colored by its decided value, so the unique word that marks each frame
    stands as a band of fixed columns and fixed fields show as stripes. Below, how coherent each position is from frame
    to frame (1: the same symbol every frame). The lock is followed block by block (rpps' Lock.follow: each block's
    symbols join the last's with none dropped or repeated, on the same rotation), and the last `symbols` of them kept,
    so periods longer than a block show. A gap between blocks, or a follow rpps calls stale (a slip is likely), starts
    the symbols over. A period is drawn once CONFIRM searches in a row find it, and kept until DROP in a row do not:
    one search's chance match does not flash a raster up, nor one miss take a real one away"""
    TITLE = "Frame Raster"
    CATEGORY = "Decoding"
    FEATURES = frozenset({LINE, IMAGE})
    ABOUT = About(
        data="The analysed signal's lock (rpps.sync.Lock) followed block by block, its symbols kept over contiguous "
             "blocks; the lag their products y[n] y*[n+P] are coherent at, the unique word, and the frames cut on it "
             "and turned to match it (rpps.analysis.framing.frames), in the background",
        shows="Frames (rows) by symbol position (columns), colored by the decided symbol, the unique word boxed; the "
              "coherence of each position; the period, the unique word's place and length",
        use=("Find a modem's frame length and unique word", "See fixed header fields and where the payload starts",
             "Prepare the frames for a code search (rpps.analysis.code)"),
        cost=74, # the shared lock (6) and a follow (6) a block, and the frame search over up to 200000 symbols (on its own thread)
    )
    SETTINGS = DSPPlot.SETTINGS + (
        Setting("symbols", "Symbols", "int", default=200000, min=512, max=1000000, step=1024, reset=True, group="Frames",
                help="locked symbols kept from contiguous blocks: a period needs 8 frames in them (each search looks at "
                     "what is kept so far, so short periods show long before it is full)"),
        Setting("interval", "Analyse every", "number", default=0.0, min=0.0, max=60.0, step=0.5, hint="s of signal",
                group="Frames", help="seconds of signal between frame searches, 0 for every block (a long record's "
                                     "search costs more: search less often)"),
        Setting("frames", "Rows", "int", default=64, min=4, max=512, group="Display", help="frames drawn, the newest"),
        SETTING_CMAP.with_(default="hot"),
    )

    def reset(self):
        super().reset()
        self.job = Job.renew(self.__dict__.get("job"), "frame raster")
        self._baud = 0.0
        self.confirmer = Confirmer()
        self.restart(None)

    def restart(self, key):
        """Start gathering over: another signal, modulation or rate (a followed lock's rate moving by a few ppm keeps it)"""
        self._key = key
        self._seq = None
        self.start_over()
        self.job.clear()
        self._runs = self.job.runs # the searches seen
        self.confirmer.clear()

    def start_over(self):
        """Drop the kept symbols (a gap, a slip): the next block starts a new chain of follows"""
        self.syms = np.zeros(0, np.complex128)
        self._chain = None   # the rpps Lock of the last block, followed onto the next
        self._pos = 0        # the baseband position of the next block's first sample
        self._since = np.inf # seconds of signal since the last frame search: the first comes at once

    def follow(self, lk, x: np.ndarray):
        """Join this block's symbols on to the kept ones (or start a chain on it)"""
        from rpps.errors import NoLock as RppsNoLock
        try:
            if self._chain is not None:
                nxt = self._chain.follow(x, at=self._pos, recheck=False)
                if nxt.stale: # a slip is likely: the symbols so far no longer line up with these
                    self.start_over()
                    nxt = None
            else:
                nxt = None
            if nxt is None:
                nxt = lk.rpps.update(x, recheck=False, at=self._pos)
            self._chain = nxt
            self.syms = np.concatenate((self.syms, np.asarray(nxt.symbols)))[-self.symbols:] # type: ignore
        except RppsNoLock: # too few symbols in the block, or not the next one
            self.start_over()
        self._pos += len(x)

    def empty_axes(self) -> list[Axis]:
        return [Axis(ylabel="Frame"), Axis(ylabel="Coherence")]

    def compute(self, sel, lk):
        src = self.source
        key = (sel.key, lk.mod, lk.Fs) # type: ignore
        if key != self._key or abs(lk.baud - self._baud) > 1e-3 * lk.baud:
            self.restart(key)
            self._baud = lk.baud
        if src.seq != self._seq:
            if self._seq is not None and src.seq != self._seq + 1:
                self.start_over() # a gap: the symbols before it do not line up with the ones after
            self._seq = src.seq
            self.follow(lk, analyzer(src).block(sel)[0])
            self._since += len(src.samples) / src.fs
        if len(self.syms) >= 256 and self._since >= self.interval: # type: ignore
            if self.job.submit(find_frames, self.syms, lk.mod, np.asarray(lk.points), copy=True):
                self._since = 0.0
        readout = [*self.sel_readout(sel), ("Mod", lk.mod), ("Baud", fmt_baud(lk.baud))]
        res, _, _, runs = self.job.snapshot() # one moment: a run finishing between two reads would be counted unseen
        if runs != self._runs:
            self._runs = runs
            self.confirmer.feed(res)
        if res is not None:
            readout.append(("Symbols", str(res[4])))
        if self.confirmer.shown is not None:
            res = self.confirmer.shown
        if res is None or res[0] is None or self.confirmer.shown is None:
            if res is not None and res[0] is not None:
                readout.append(("Frames", f"period {res[0].period} found, checking it repeats"))
            elif res is not None:
                full = res[4] >= self.symbols # type: ignore
                readout.append(("Frames", f"none found in {res[4]} symbols" + ("" if full else
                                f", gathering up to {self.symbols} (a period needs 8 frames)"))) # type: ignore
            readout += self.job.readout()
            rows = [TableRow(f"L{k}", [f"L{k}", str(lag), f"{c:.2f}"]) for k, (lag, c) in enumerate(res[3] if res else [], 1)]
            return Frame([Axis(ylabel="Frame"), Axis(ylabel="Coherence")], title=self.TITLE, readout=readout,
                         table=Table(["", "Lag (symbols)", "Correlation"], rows) if rows else None)
        fr, idx, prof, _, _ = res
        P = fr.period
        shown = idx[-self.frames:] # type: ignore
        M = max(2, len(lk.points))
        im = (shown * (255 // (M - 1))).astype(np.uint8)[::-1] # the newest frame on top
        uw = Band(0.0, float(fr.uw_length), GREEN, 0.25, "UW") # each row starts at the unique word
        axes = [
            Axis(xmin=0.0, xmax=float(P), ymin=0.0, ymax=float(len(shown)), xlabel="Symbol", ylabel="Frame",
                 image=Image(im, cmap=self.cmap), bands=[uw]), # type: ignore
            Axis(xmin=0.0, xmax=float(P), ymin=0.0, ymax=1.1, xlabel="Symbol", ylabel="Coherence",
                 traces=[Trace(np.asarray(prof), np.arange(P) + 0.5, color=YELLOW, name="coherence")],
                 markers=[Marker(0.0, 0.5, "", RED, kind="hline")],
                 bands=[Band(0.0, float(fr.uw_length), GREEN, 0.15)]),
        ]
        readout += [("Period", f"{P} symbols ({fmt_time(P / lk.baud)})"),
                    ("Unique word", f"{fr.uw_length} symbols at {fr.uw_start}"),
                    ("Coherence", f"{fr.coherence:.2f} (others {fr.floor:.2f})"), ("Frames", str(fr.frames))]
        readout += self.job.readout()
        word = " ".join(str(int(v)) for v in idx[0][:min(fr.uw_length, 64)])
        rows = [TableRow("uw", ["Unique word", word + (" ..." if fr.uw_length > 64 else "")])]
        return Frame(axes, title=self.TITLE, readout=readout, table=Table(["", "Symbols (decided index)"], rows))

