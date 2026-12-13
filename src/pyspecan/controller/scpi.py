"""SCPI over TCP: the controller as an instrument a script or a lab program (pyvisa, a socket) can drive

    python -m pyspecan -v web -s file ... --scpi 5025          # 127.0.0.1:5025
    python -m pyspecan -v cui -s live ... --scpi 0.0.0.0:5025  # reachable from the network: anyone who can connect can drive it

One command per line (several with `;`), lines end with a newline, and a query answers with a line. Headers are the long
form (`SENSe:FREQuency:CENTer`) or the short one (`SENS:FREQ:CENT`) in any case, `[SENSe]` can be left out, and a number
after a node picks a plot (`SENSe2:BANDwidth` is the second plot, in layout order; none is the first). Numbers take
the usual units (`10 MHZ`, `500 kHz`, `2 ms`). Errors go to the error queue (`SYSTem:ERRor?`, `-113,"Undefined header"`)
and the command does nothing. It is the controller's own methods under its lock, so it can no more than the views can.

The commands (`PLOT` below is the plot picked by the suffix):

    TRIGger:RECord "dir"|OFF[,pre s,post s]   record a SigMF file around each trigger event (trigrec)
    *TRG  TRIGger[:IMMediate]       an external trigger event: a plot with its Trigger on `external` shows the next block
    *IDN?  *RST  *CLS  *OPC  *OPC?  *WAI  SYSTem:ERRor[:NEXT]?  SYSTem:VERSion?  SYSTem:PLOTs?
    INITiate[:IMMediate]            read and draw one block        INITiate:CONTinuous ON|OFF  play / stop     ABORt
    [SENSe:]FREQuency:CENTer        the center frequency [Hz]      [SENSe:]FREQuency:SPAN   the sample rate [Hz]
    [SENSe:]SWEep:TIME              the time one block reads [s]   [SENSe:]FFT:LENGth       a power of two
    [SENSe:]BANDwidth[:RESolution]  PLOT's RBW [Hz]                [SENSe:]BANDwidth:VIDeo  PLOT's VBW [Hz]
    [SENSe:]DETector[:FUNCtion]     POSitive | NEGative | SAMPle | RMS | AVERage
    [SENSe:]WINDow:TYPE             PLOT's window                  UNIT:POWer               DBM | DBMV | DBUV | DBFS | ...
    DISPlay[:WINDow][:TRACe]:Y[:SCALe]:RLEVel | :PDIVision         PLOT's reference level and scale per division [unit, dB]
    PLOT:SETTING "key"[,value]      any plot setting (query with ?)
    [SENSe:]RADio:OPTion "key"[,value]   one of the radio's controls (gain, gain:<stage>, gain_mode, bandwidth, ppm, clock, lo_offset, dc, spectrum_inversion, set:<name>); query with ?
    TRACe[:DATA]? [TRACE1..4]       a trace's points in the plot's unit, comma separated, at full resolution
    CALCulate:MARKer:ADD "kind"     add a marker (peak, point, channel...), returns its id (M1)
    CALCulate:MARKer<m>:VALue? "level"   a number a marker measured; CALCulate:MARKer<m>:STATe OFF removes it
    MMEMory:STORe:STATe "file"      MMEMory:LOAD:STATe "file"      save / recall the instrument state (savestate / recall)
    MMEMory:STORe:REPort "file"     write the plots as an HTML report (report)
    CALibration[<n>]:LEVel <dBm>    read PLOT's strongest peak as a known power: sets Cal (calibrate)
"""
import re
import socket
import socketserver
import threading
from collections import deque
from collections.abc import Callable
from typing import cast

import numpy as np

from .. import __version__

ERRORS = {-100: "Command error", -102: "Syntax error", -108: "Parameter not allowed", -109: "Missing parameter",
          -113: "Undefined header", -200: "Execution error", -222: "Data out of range", -224: "Illegal parameter value",
          -350: "Queue overflow"}
MAX_LINE = 1 << 16
MULT = {"": 1.0, "HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9, "S": 1.0, "MS": 1e-3, "US": 1e-6, "NS": 1e-9,
        "DB": 1.0, "DBM": 1.0, "DBMV": 1.0, "DBUV": 1.0}
NUMBER = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([A-Za-z]*)\s*$")

class ScpiError(Exception):
    def __init__(self, code: int, detail: str = ""):
        super().__init__(detail)
        self.code, self.detail = code, detail

def number(text: str) -> float:
    """A SCPI number with its unit (`10 MHZ`, `2 ms`, `1e6`)"""
    m = NUMBER.match(text)
    if m is None or m.group(2).upper() not in MULT:
        raise ScpiError(-224, f"not a number: {text.strip()}")
    return float(m.group(1)) * MULT[m.group(2).upper()]

def text(arg: str) -> str:
    return arg.strip().strip("\"'")

def split_args(s: str) -> list[str]:
    """The comma separated parameters, a quoted one keeping its commas"""
    out, cur, quote = [], [], None
    for ch in s:
        if quote:
            cur.append(ch)
            quote = None if ch == quote else quote
        elif ch in "\"'":
            quote = ch
            cur.append(ch)
        elif ch == ",":
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur).strip())
    return [a for a in out if a != ""]

def split_commands(line: str) -> list[str]:
    """The commands of a line: `;` separates them outside quotes"""
    out, cur, quote = [], [], None
    for ch in line:
        if quote:
            quote = None if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch == ";":
            out.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur).strip())
    return [c for c in out if c]

class Node:
    """One mnemonic of a header: long form `FREQuency`, short `FREQ` (the capitals), `[...]` optional, `#` a suffix"""
    def __init__(self, spec: str):
        self.optional = spec.startswith("[")
        spec = spec.strip("[]").lstrip(":")
        self.suffix = spec.endswith("#")
        spec = spec.rstrip("#")
        self.long = spec.upper()
        self.short = "".join(c for c in spec if c.isupper() or c.isdigit()).upper()
        self.name = self.long.lower()

    def matches(self, word: str) -> bool:
        return word in (self.long, self.short)

def parse_spec(spec: str) -> list[Node]:
    return [Node(p) for p in re.findall(r"\[[^\]]+\]|[^:\[\]]+", spec) if p != ":"]

def _words(header: str) -> list[tuple[str, int | None]]:
    out = []
    for w in header.lstrip(":").split(":"):
        m = re.match(r"^([A-Za-z*]+)(\d*)$", w)
        if m is None:
            raise ScpiError(-113, f"Undefined header: {header}")
        out.append((m.group(1).upper(), int(m.group(2)) if m.group(2) else None))
    return out

def match(nodes: list[Node], words: list[tuple[str, int | None]]) -> dict | None:
    """The numeric suffixes {node name: n} when `words` is a header of `nodes`, optional nodes skipped, else None"""
    if not nodes:
        return {} if not words else None
    node, rest = nodes[0], nodes[1:]
    if words and node.matches(words[0][0]):
        n = words[0][1]
        if n is not None and not node.suffix:
            pass # a suffix on a node that takes none: no match
        else:
            got = match(rest, words[1:])
            if got is not None:
                return {**got, node.name: n} if n is not None else got
    if node.optional:
        return match(rest, words)
    return None

class Closed(Exception):
    """The peer closed the connection"""

def read_exact(sock: socket.socket, n: int) -> bytes:
    """Exactly `n` bytes from `sock`; Closed when the peer hangs up first"""
    out = bytearray()
    while len(out) < n:
        chunk = sock.recv(n - len(out))
        if not chunk:
            raise Closed()
        out += chunk
    return bytes(out)

def serve(cls, flag: str, controller, address: str):
    """`cls(controller, address)`, started; ValueError naming `flag` for a bad address"""
    try:
        server = cls(controller, str(address))
    except (ValueError, OSError) as e:
        raise ValueError(f"{flag} {address}: {e}") from None
    return server.start()

class Scpi:
    """The commands: `execute(line)` runs a line and returns what it answers (a line, "" when nothing), the errors queued"""
    def __init__(self, controller):
        self.c = controller
        self.errors: deque = deque(maxlen=20)
        self.table: list[tuple[list[Node], Callable]] = []
        for spec, fn in self.commands().items():
            self.table.append((parse_spec(spec), fn))

    # --- running --- #
    def execute(self, line: str) -> str:
        answers = []
        for cmd in split_commands(line):
            try:
                ans = self.run(cmd)
            except ScpiError as e:
                self.push(e.code, e.detail)
                continue
            except ValueError as e:
                self.push(-200, str(e))
                continue
            except Exception as e: # a view's command must not take the server down
                self.push(-200, f"{type(e).__name__}: {e}")
                continue
            if ans is not None:
                answers.append(ans)
        return ";".join(answers)

    def push(self, code: int, detail: str = ""):
        if len(self.errors) == self.errors.maxlen:
            self.errors.pop()
            self.errors.append((-350, ERRORS[-350]))
        else:
            self.errors.append((code, detail))

    def run(self, cmd: str):
        head, _, rest = cmd.partition(" ")
        head = head.strip()
        query = head.endswith("?")
        head = head.rstrip("?")
        if not head:
            raise ScpiError(-102, "Syntax error")
        if head.startswith("*"):
            words: list[tuple[str, int | None]] = [(head.upper(), None)]
        else:
            words = _words(head)
        args = split_args(rest)
        for nodes, fn in self.table:
            ns = match(nodes, words)
            if ns is not None:
                return fn(ns, args, query)
        raise ScpiError(-113, f"Undefined header: {head}")

    # --- helpers --- #
    def plot(self, ns: dict, key: str = "") -> str:
        """The plot id the numeric suffix names (the first plot without one)"""
        order = self.c.plots.order()
        n = next((v for k, v in ns.items() if v is not None and k in ("sense", "display", "window", "unit", "trace", "calculate", "plot")), 1)
        if not 1 <= n <= len(order):
            raise ScpiError(-224, f"no plot {n}: there are {len(order)}")
        return order[n - 1]

    def set_plot(self, ns, key, value):
        self.c.set_plot(self.plot(ns), key, value)

    def get_plot(self, ns, key):
        with self.c.lock:
            return getattr(self.c.plots.get(self.plot(ns)), key)

    def arg(self, args, i=0):
        if len(args) <= i:
            raise ScpiError(-109, "Missing parameter")
        return args[i]

    @staticmethod
    def fmt(v) -> str:
        if isinstance(v, (bool, np.bool_)):
            return "1" if v else "0"
        if isinstance(v, (int, np.integer)):
            return str(int(v))
        if isinstance(v, (float, np.floating)):
            return f"{float(v):.10g}"
        return str(v)

    def setting(self, key, args, query, ns, getter, conv=number, fmt=None):
        """The usual set / query of a plot setting"""
        if query:
            return self.fmt(getter() if fmt is None else fmt(getter()))
        self.set_plot(ns, key, conv(self.arg(args)) if conv is not None else text(self.arg(args)))

    # --- the table --- #
    def _system_commands(self) -> dict:
        """System, status and files"""
        c = self.c
        def idn(ns, args, q):
            return f"pyspecan,{c.sink.__class__.__name__},0,{__version__}" if q else None
        def rst(ns, args, q):
            c.command("reset")
        def cls(ns, args, q):
            self.errors.clear()
        def opc(ns, args, q):
            return "1" if q else None
        def err(ns, args, q):
            if not q:
                raise ScpiError(-113, "Undefined header: SYSTem:ERRor")
            if not self.errors:
                return '0,"No error"'
            code, detail = self.errors.popleft()
            return f'{code},"{ERRORS.get(code, "Error")}{"; " + detail if detail else ""}"'
        def version(ns, args, q):
            return "1999.0"
        def plots(ns, args, q):
            with c.lock:
                return ",".join(f'"{pid}:{c.plots.get(pid).NAME}"' for pid in c.plots.order())
        def store_report(ns, args, q):
            import pathlib
            pathlib.Path(text(self.arg(args))).expanduser().write_text(c.report(), encoding="utf-8")
        def store_state(ns, args, q):
            import pathlib
            pathlib.Path(text(self.arg(args))).expanduser().write_text(c.save_state() + "\n")
        def load_state(ns, args, q):
            import pathlib
            c.load_state(pathlib.Path(text(self.arg(args))).expanduser().read_text())
        def preset(ns, args, q):
            if q:
                return self.fmt(",".join(c.presets()))
            if args:
                c.recall_preset(text(args[0]))
            else:
                c.preset_default()
        def sav(ns, args, q):
            c.save_register(int(number(self.arg(args))))
        def rcl(ns, args, q):
            c.recall_register(int(number(self.arg(args))))
        def store_preset(ns, args, q):
            c.save_preset(text(self.arg(args)))
        return {
            "*IDN": idn, "*SAV": sav, "*RCL": rcl, "*RST": rst, "*CLS": cls, "*OPC": opc, "*WAI": opc,
            "SYSTem:ERRor[:NEXT]": err, "SYSTem:VERSion": version, "SYSTem:PLOTs": plots, "SYSTem:PRESet": preset,
            "MMEMory:STORe:PRESet": store_preset, "MMEMory:STORe:REPort": store_report, "MMEMory:STORe:STATe": store_state, "MMEMory:LOAD:STATe": load_state,
        }

    def _acquire_commands(self) -> dict:
        """Run, tune and acquire"""
        c = self.c
        def init(ns, args, q):
            c.command("next")
        def cont(ns, args, q):
            if q:
                return "1" if c.playing else "0"
            on = self.arg(args).upper() in ("ON", "1")
            c.command("start" if on else "stop")
        def trg(ns, args, q):
            c.command("trigger")
        def abort(ns, args, q):
            c.command("stop")
        def center(ns, args, q):
            if q:
                return self.fmt(c.model.get_cf())
            c.setting("cf", number(self.arg(args)))
        def span(ns, args, q):
            if q:
                return self.fmt(c.model.get_fs())
            c.setting("fs", number(self.arg(args)))
        def sweep_time(ns, args, q):
            if q:
                return self.fmt(c.model.get_sweep_time() / 1000.0)
            c.setting("sweep", number(self.arg(args)) * 1000.0)
        def fft(ns, args, q):
            if q:
                return self.fmt(c.model.get_nfft())
            n = int(number(self.arg(args)))
            if n < 2 or n & (n - 1):
                raise ScpiError(-224, f"FFT length is a power of two, not {n}")
            c.setting("nfft_exp", n.bit_length() - 1)
        def radio_option(ns, args, q):
            key = text(self.arg(args))
            if q:
                options = {o["key"]: o for o in c.sink.status()["options"]} if c.sink.RADIO else {}
                if key not in options:
                    raise ScpiError(-224, f"no radio option {key!r} (it has: {', '.join(options) or 'no radio'})")
                value = options[key]["value"]
                return self.fmt(value) if isinstance(value, (bool, int, float)) else str(value if value is not None else "")
            if len(args) < 2:
                raise ScpiError(-109, "Missing parameter: the value")
            c.set_radio(key, text(args[1]))
        def trig_record(ns, args, q):
            if q:
                return self.fmt(c.trigrec is not None)
            target = text(self.arg(args))
            pre = number(args[1]) if len(args) > 1 else 0.0
            post = number(args[2]) if len(args) > 2 else 1.0
            c.trigger_record(None if target.upper() == "OFF" else target, pre, post)
        def calibrate(ns, args, q):
            if q:
                return self.fmt(c.plots.globals["cal_db"])
            c.calibrate(self.plot(ns), number(self.arg(args)))
        return {
            "*TRG": trg, "TRIGger[:SEQuence][:IMMediate]": trg, "TRIGger:RECord": trig_record,
            "INITiate[:IMMediate]": init, "INITiate:CONTinuous": cont, "ABORt": abort,
            "[SENSe#]:FREQuency:CENTer": center, "[SENSe#]:FREQuency:SPAN": span, "[SENSe#]:SWEep:TIME": sweep_time,
            "[SENSe#]:FFT:LENGth": fft, "[SENSe#]:RADio:OPTion": radio_option, "CALibration#:LEVel": calibrate,
        }

    def _analysis_commands(self) -> dict:
        """What a plot measures and shows, its traces and markers"""
        c = self.c
        def coupling(ns, args, q):
            if q:
                return "ALL" if self.get_plot(ns, "rbw") == "auto" and c.model.sweep_auto else "NONE"
            word = text(self.arg(args)).upper()
            if word not in ("ALL", "NONE"):
                raise ScpiError(-224, "coupling is ALL or NONE")
            if word == "ALL":
                c.auto_couple(self.plot(ns))
        def auto_of(key):
            """`[SENSe]:...:AUTO ON|OFF` of a plot setting: on is "auto", off keeps what it resolved to"""
            def auto(ns, args, q):
                if q:
                    return "1" if self.get_plot(ns, key) == "auto" else "0"
                if self.arg(args).upper() in ("ON", "1"):
                    self.set_plot(ns, key, "auto")
                elif self.get_plot(ns, key) == "auto":
                    with c.lock:
                        plot = c.plots.get(self.plot(ns))
                        self.set_plot(ns, key, f"{plot.bin_rbw():.10g}" if key == "rbw" else f"{plot.vbw_bins():g}" if key == "vbw" else f"{plot.resolve_ref(plot.last) if plot.last is not None else 0.0:.1f}")
            return auto
        def sweep_auto(ns, args, q):
            if q:
                return "1" if c.model.sweep_auto else "0"
            if self.arg(args).upper() in ("ON", "1"):
                c.setting("sweep", "auto")
            elif c.model.sweep_auto:
                c.setting("sweep", c.model.get_sweep_time())
        def limit_fail(ns, args, q):
            if not q:
                raise ScpiError(-113, "Undefined header: CALCulate:LIMit:FAIL")
            with c.lock:
                plot = c.plots.get(self.plot(ns))
                return "1" if plot.MARKERS and plot.markers.overall() == "FAIL" else "0"
        def rbw(ns, args, q):
            return self.setting("rbw", args, q, ns, lambda: self.get_plot(ns, "rbw"), conv=lambda a: f"{number(a):.10g}Hz")
        def vbw(ns, args, q):
            return self.setting("vbw", args, q, ns, lambda: self.get_plot(ns, "vbw"), conv=lambda a: f"{number(a):.10g}Hz")
        DET = {"POS": "peak", "POSITIVE": "peak", "NEG": "neg", "NEGATIVE": "neg", "SAMP": "sample", "SAMPLE": "sample",
               "RMS": "rms", "AVER": "average", "AVERAGE": "average"}
        def detector(ns, args, q):
            if q:
                return {"peak": "POS", "neg": "NEG", "sample": "SAMP", "rms": "RMS", "average": "AVER"}[self.get_plot(ns, "detector")]
            word = text(self.arg(args)).upper()
            if word not in DET:
                raise ScpiError(-224, f"detector is one of {', '.join(sorted(set(DET)))}")
            self.set_plot(ns, "detector", DET[word])
        def window(ns, args, q):
            return self.setting("window", args, q, ns, lambda: self.get_plot(ns, "window"),
                                conv=lambda a: text(a).lower())
        def unit(ns, args, q):
            if q:
                return self.get_plot(ns, "unit").upper()
            from ..measure.units import UNITS
            want = text(self.arg(args)).lower()
            hit = next((u for u in UNITS if u.lower() == want), None)
            if hit is None:
                raise ScpiError(-224, f"unit is one of {', '.join(UNITS)}")
            self.set_plot(ns, "unit", hit)
        def rlevel(ns, args, q):
            return self.setting("ref_level", args, q, ns, lambda: self.get_plot(ns, "ref_level"))
        def pdiv(ns, args, q):
            return self.setting("scale_div", args, q, ns, lambda: self.get_plot(ns, "scale_div"))
        def plot_setting(ns, args, q):
            key = text(self.arg(args))
            if q:
                with c.lock:
                    plot = c.plots.get(self.plot(ns))
                    if key not in {s.key for s in plot.SETTINGS}:
                        raise ScpiError(-224, f"{plot.NAME} has no setting {key!r}")
                    return self.fmt(getattr(plot, key))
            self.set_plot(ns, key, text(self.arg(args, 1)))
        def trace(ns, args, q):
            if not q:
                raise ScpiError(-113, "Undefined header: TRACe:DATA")
            which = int(re.sub(r"\D", "", text(args[0])) or "1") if args else 1
            with c.lock:
                plot = c.plots.get(self.plot(ns))
                if not hasattr(plot, "trace_data"):
                    raise ScpiError(-224, f"{plot.NAME} has no traces")
                if not 1 <= which <= plot.N_TRACES:
                    raise ScpiError(-224, f"trace is 1 to {plot.N_TRACES}")
                y = plot.trace_data(which - 1)
                if y is None:
                    raise ScpiError(-200, f"trace {which} holds nothing yet: INITiate first")
                return ",".join(f"{float(v):.6g}" for v in y)
        def marker_add(ns, args, q):
            if q:
                raise ScpiError(-113, "Undefined header: CALCulate:MARKer:ADD")
            kind = text(self.arg(args))
            pid = self.plot(ns)
            with c.lock:
                plot = c.plots.get(pid)
                mid = plot.markers.add(kind)
                c.redraw()
            return mid
        def marker_value(ns, args, q):
            if not q:
                raise ScpiError(-113, "Undefined header: CALCulate:MARKer:VALue")
            m = ns.get("marker") or 1
            name = text(self.arg(args)).lower()
            with c.lock:
                plot = c.plots.get(self.plot(ns))
                got = {k.lower(): v for k, v in getattr(plot, "marker_values", {}).items()}
            hit = got.get(f"m{m} {name}")
            if hit is None:
                raise ScpiError(-224, f"marker {m} has no {name!r} (it measures: {', '.join(k for k in got if k.startswith(f'm{m} '))}) ")
            return self.fmt(hit[0])
        def marker_state(ns, args, q):
            m = ns.get("marker") or 1
            with c.lock:
                markers = c.plots.get(self.plot(ns)).markers
                if q:
                    return "1" if f"M{m}" in markers.items else "0"
                if self.arg(args).upper() in ("OFF", "0"):
                    markers.remove(f"M{m}")
                    c.redraw()
                else:
                    raise ScpiError(-224, "CALCulate:MARKer:ADD adds a marker, STATe only takes OFF")
        return {
            "[SENSe#]:COUPle": coupling, "[SENSe#]:BANDwidth[:RESolution]:AUTO": auto_of("rbw"), "[SENSe#]:BANDwidth:VIDeo:AUTO": auto_of("vbw"),
            "[SENSe#]:SWEep:TIME:AUTO": sweep_auto, "DISPlay[:WINDow#][:TRACe]:Y[:SCALe]:RLEVel:AUTO": auto_of("ref_level"),
            "[SENSe#]:BANDwidth[:RESolution]": rbw, "[SENSe#]:BANDwidth:VIDeo": vbw, "[SENSe#]:DETector[:FUNCtion]": detector,
            "[SENSe#]:WINDow:TYPE": window, "UNIT#:POWer": unit,
            "DISPlay[:WINDow#][:TRACe]:Y[:SCALe]:RLEVel": rlevel, "DISPlay[:WINDow#][:TRACe]:Y[:SCALe]:PDIVision": pdiv,
            "PLOT#:SETTING": plot_setting, "TRACe#[:DATA]": trace,
            "CALCulate#:LIMit:FAIL": limit_fail, "CALCulate#:MARKer:ADD": marker_add, "CALCulate#:MARKer#:VALue": marker_value, "CALCulate#:MARKer#:STATe": marker_state,
        }

    def commands(self) -> dict:
        return {**self._system_commands(), **self._acquire_commands(), **self._analysis_commands()}

class _Handler(socketserver.StreamRequestHandler):
    @property
    def scpi_server(self) -> "ScpiServer":
        """`server`, as the ScpiServer it is (socketserver types it as a BaseServer)"""
        return cast("ScpiServer", self.server)

    def handle(self):
        scpi = Scpi(self.scpi_server.controller) # an error queue of its own for each connection
        self.request.settimeout(None)
        while True:
            raw = self.rfile.readline(MAX_LINE + 1)
            if not raw:
                return
            if len(raw) > MAX_LINE:
                scpi.push(-102, "line too long")
                return
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            answer = scpi.execute(line)
            if answer:
                self.wfile.write((answer + "\n").encode())

class ScpiServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, controller, address: str):
        host, _, port = address.rpartition(":")
        super().__init__((host or "127.0.0.1", int(port)), _Handler)
        self.controller = controller
        self.thread = threading.Thread(target=self.serve_forever, name="scpi", daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.shutdown()
        self.server_close()

def start(controller, address: str) -> ScpiServer:
    """Serve SCPI for `controller` on "[host:]port" (127.0.0.1 without a host); ValueError for a bad address"""
    return serve(ScpiServer, "--scpi", controller, address)
