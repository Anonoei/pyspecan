"""Logic: the digital signal in a keyed carrier's envelope, with its edges, bit time and a decode"""
import numpy as np

from .. import settings
from ..measure import logic, trigger
from .base import About, Plot, plot
from .frame import BLUE, GREEN, RED, Axis, Band, Frame, Marker, Table, TableRow, Trace, fmt_time
from .parse import fmt_hz
from .settings import Setting, parse_time, time_text

DECODES = ("none", "bits", "uart", "manchester")

def _db(a) -> np.ndarray:
    return 20.0 * np.log10(np.maximum(a, 1e-12))

@plot("Logic")
class Logic(Plot):
    """The envelope of each block cut into ones and zeros with two thresholds (a Schmitt trigger: noise on an edge does not
    chatter), the length of every run, the bit time those are whole multiples of, and the bits, UART bytes or Manchester bits they
    read as. Nothing is checked beyond what the levels say: a UART's stop and parity bits, a Manchester pairing that has
    to differ in every bit; the readout counts what failed, and no checksum or protocol above that is looked at"""
    TITLE = "Logic"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="Each block's envelope (the samples' amplitude through a short average), thresholded into a digital signal",
        shows="The envelope with its two thresholds, the digital signal under it with the decoded bytes or bits marked, the edge and bit time "
              "statistics, and a table of what it decoded to",
        use=("Read the bits of an on-off keyed remote, a doorbell, a sensor or a beacon without a demodulator",
             "Measure a keyed signal's bit time, bit rate and the spread of its edges",
             "Check what a UART or Manchester coded transmission says, and where its framing fails"),
        cost=0.73,
    )
    SETTINGS = (
        Setting("average", "Average", "int", default=0, min=0, max=100000, step=1, hint="0 = auto", group="Measurement",
                help="samples the envelope is averaged over before it is thresholded; 0: a two-thousandth of the block"),
        Setting("hysteresis", "Hysteresis", "number", default=0.1, min=0.0, max=0.45, step=0.05, group="Measurement",
                help="how far, as a fraction of the amplitude, each threshold is from the middle: wider ignores more noise"),
        Setting("invert", "Invert", "check", default=False, group="Measurement", help="a low level is a one"),
        Setting("bit", "Bit time", "text", default="auto", coerce=time_text, hint="auto, 100u", group="Decode",
                help="the unit interval: 'auto' is the one the run lengths are whole multiples of (for Manchester, a half bit)"),
        Setting("decode", "Decode", "select", default="bits", options=DECODES, group="Decode",
                help="bits: every run read at the bit time; uart: framed bytes (idle high); manchester: a transition in the middle of every bit"),
        Setting("data_bits", "Data bits", "int", default=8, min=5, max=9, step=1, group="Decode", help="UART data bits"),
        Setting("parity", "Parity", "select", default="none", options=("none", "even", "odd"), group="Decode", help="UART parity"),
        Setting("stop", "Stop bits", "int", default=1, min=1, max=2, step=1, group="Decode", help="UART stop bits"),
        Setting("lsb", "LSB first", "check", default=True, group="Decode", help="UART data bit order"),
        Setting("rising_one", "Rising is 1", "check", default=True, group="Decode", help="Manchester: a transition upward in the middle of a bit is a one"),
    )

    def render(self):
        src = self.source
        x, fs = np.asarray(src.samples), src.fs
        if len(x) < 64:
            return None
        n = int(self.average) or max(1, len(x) // 2000) # type: ignore
        env = 10.0 ** (trigger.power_db(x, n) / 20.0)
        base, top, lo, hi = logic.thresholds(env, float(self.hysteresis)) # type: ignore
        t = np.arange(len(env)) / fs
        step = max(1, len(env) // 4000)
        if top <= base or top - base < 0.2 * max(top, 1e-30):
            return Frame([Axis(xmin=0.0, xmax=len(x) / fs, xfmt="time", xlabel="Time", ylabel="Envelope (dBFS)",
                               traces=[Trace(_db(env[::step]), t[::step], name="envelope")])], title=self.TITLE,
                         readout=[("Signal", "none: the envelope has no two levels (a steady carrier or noise)")])
        bits = logic.digitize(env, lo, hi)
        if self.invert: # type: ignore
            bits = ~bits
        start, length, value = logic.runs(bits)
        readout = [("Edges", str(max(len(length) - 1, 0))), ("Thresholds", f"{_db(lo):.1f} and {_db(hi):.1f} dBFS")]
        manual = parse_time(self.bit) # type: ignore
        tb = manual * fs if manual > 0 else logic.bit_time(length[1:-1])
        bands, rows = [], []
        if tb is None:
            readout.append(("Bit time", "not found: the runs are not whole multiples of one length"))
        else:
            readout += [("Bit time" if self.decode != "manchester" else "Half bit", fmt_time(tb / fs)), ("Bit rate", fmt_hz(fs / tb if self.decode != "manchester" else fs / (2 * tb)))] # type: ignore
            spread = np.abs(length[1:-1] / tb - np.maximum(np.round(length[1:-1] / tb), 1.0)) if len(length) > 2 else np.zeros(1)
            readout.append(("Edge spread", f"{100 * float(np.mean(spread)):.1f}% of a bit"))
            self._decode(bits, start, length, value, tb, fs, bands, rows, readout)
        dig = Trace(bits.astype(np.float64)[::step], t[::step], color=GREEN, name="digital")
        top_ax = Axis(xmin=0.0, xmax=len(x) / fs, ymin=float(_db(base)) - 6, ymax=float(_db(top)) + 6, xfmt="time", xlabel="Time",
                      ylabel="Envelope (dBFS)", traces=[Trace(_db(env[::step]), t[::step], name="envelope")],
                      markers=[Marker(0.0, float(_db(hi)), "high", RED, kind="hline"), Marker(0.0, float(_db(lo)), "low", BLUE, kind="hline")])
        bot_ax = Axis(xmin=0.0, xmax=len(x) / fs, ymin=-0.2, ymax=1.2, xfmt="time", xlabel="Time", ylabel="Level", traces=[dig], bands=bands)
        frame = Frame([top_ax, bot_ax], title=self.TITLE, readout=readout)
        if rows:
            frame.table = Table(["At", "Value", "Text", "Status"] if self.decode == "uart" else ["At", "Bits", "Hex", ""], [TableRow(i, c) for i, c in rows])
        return frame

    def _decode(self, bits, start, length, value, tb, fs, bands, rows, readout) -> str:
        mode = self.decode # type: ignore
        if mode == "none":
            return ""
        if mode == "bits":
            seq = logic.nrz(start, length, value, tb)
            text = "".join("1" if b else "0" for b in seq)
            readout.append(("Bits", f"{len(seq)}"))
            for k in range(0, min(len(seq), settings.logic.MAX_ROWS * 8), 8):
                chunk = text[k:k + 8]
                rows.append((f"B{k // 8 + 1}", [f"bit {k}", chunk, f"0x{int(chunk.ljust(8, '0'), 2):02x}", ""]))
            return text
        if mode == "manchester":
            got, errors = logic.manchester(length[1:-1], value[1:-1], 2 * tb, bool(self.rising_one)) # type: ignore
            text = "".join(map(str, got))
            readout += [("Bits", str(len(got))), ("Errors", str(errors))]
            for k in range(0, min(len(got), settings.logic.MAX_ROWS * 8), 8):
                chunk = text[k:k + 8]
                rows.append((f"B{k // 8 + 1}", [f"bit {k}", chunk, f"0x{int(chunk.ljust(8, '0'), 2):02x}", ""]))
            return text
        try:
            out = logic.uart(bits, tb, int(self.data_bits), str(self.parity), int(self.stop), bool(self.lsb)) # type: ignore
        except ValueError as e:
            readout.append(("UART", str(e)))
            return ""
        bad = sum(not b.ok for b in out)
        readout += [("Bytes", str(len(out))), ("Errors", str(bad))]
        for i, b in enumerate(out[:settings.logic.MAX_ROWS]):
            ch = chr(b.value) if 32 <= b.value < 127 else "."
            bands.append(Band(b.at / fs, (b.at + (1 + int(self.data_bits)) * tb) / fs, GREEN if b.ok else RED, 0.18, label=f"{b.value:02x}")) # type: ignore
            rows.append((f"U{i + 1}", [fmt_time(b.at / fs), f"0x{b.value:02x}", ch, "ok" if b.ok else b.why]))
        text = "".join(chr(b.value) if 32 <= b.value < 127 else "." for b in out)
        if text:
            readout.append(("Text", text[:48]))
        return text
