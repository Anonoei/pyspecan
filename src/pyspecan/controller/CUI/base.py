"""CUI Controller: a command line over the shared controller core, plots are drawn as text"""
import os
import shlex
import shutil
import textwrap

from ...model.model import Model
from ...plots import Scroller
from ...plots.frame import IMAGE, LINE, SCATTER, Frame
from ...view.CUI.base import View as CUI
from ...view.CUI.base import args_view
from ...view.CUI.draw import draw_frame
from ..base import Controller as _Controller
from .plot_commands import PlotCommands
from .source_commands import SourceCommands


def split_line(line: str, windows: bool | None = None) -> list[str]:
    """A console line as words: shell quoting, `#` comments. On Windows a backslash is part of a path, not an escape (C:\\data\\a.cf32)"""
    if windows is None:
        windows = os.name == "nt"
    words = shlex.split(line, comments=True, posix=not windows)
    if windows: # quotes are kept by the non-posix split
        words = [w[1:-1] if len(w) > 1 and w[0] == w[-1] and w[0] in "\"'" else w for w in words]
    return words

def args_ctrl(parser):
    args_view(parser)

class Controller(SourceCommands, PlotCommands, _Controller):
    """CUI Controller"""
    FEATURES = {LINE, SCATTER, IMAGE}

    def __init__(self, model: Model, view: CUI, **kwargs):
        super().__init__(model, view, **kwargs)
        self.view: CUI = self.view # type hints
        self.view.menu = self.menu
        self.frames: dict[str, tuple[Frame, list]] = {} # plot id -> latest frame and its images
        self.scrollers: dict[tuple, Scroller] = {}

        # name -> (usage, help, handler), the first name is the canonical one
        self.commands = {}
        for names, usage, text, fn in (
            (("help", "h", "?"), "help", "show this message", self.cmd_help),
            (("quit", "q", "exit"), "quit", "exit", self.cmd_quit),
            (("status", "s"), "status", "show the settings and the sample position", self.cmd_status),
            (("draw", "d"), "draw", "draw the plots again", self.cmd_draw),
            (("start", "play"), "start [ticks]", "play until the end of the data, ctrl-c or [ticks] frames", self.cmd_start),
            (("next", "n"), "next", "read and draw the next block", self.cmd_next),
            (("trigger", "t"), "trigger", "an external trigger event: plots waiting for one show the next block", self.cmd_trigger),
            (("prev", "p"), "prev", "read and draw the previous block", self.cmd_prev),
            (("reset",), "reset", "rewind and clear the plots", self.cmd_reset),
            (("seek",), "seek <sample>", "jump to a sample", self.cmd_seek),
            (("open", "path", "f"), "open <path>", "open a file", self.cmd_open),
            (("fmt",), "fmt <format>", "file format", self.cmd_fmt),
            (("setup",), "setup [plot]", "the signal chain from input to display and what the plot measures", self.cmd_setup),
            (("radios",), "radios", "list the radios that can be used, and how to pick one", self.cmd_radios),
            (("device", "dev"), "device <target>", "use a radio: a driver, or tcp://host:5555/<id>", self.cmd_device),
            (("antenna", "ant"), "antenna [port]", "list the radio's receive antennas, or select one", self.cmd_antenna),
            (("radio",), "radio [key [value]]", "the radio's controls (gain, gain:<stage>, gain_mode, bandwidth, ppm, clock, lo_offset, dc, spectrum_inversion, set:<name>): list them, or set one, e.g. radio gain auto",
             self.cmd_radio),
            (("claim",), "claim", "take control of a hosted radio that is free", lambda a: self._radio_cmd("claim")),
            (("release",), "release", "give up control of a hosted radio, and keep watching", lambda a: self._radio_cmd("release")),
            (("reconnect",), "reconnect", "connect to the radio again", lambda a: self._radio_cmd("reconnect")),
            (("record", "rec"), "record [path|stop]", "record what the radio delivers while playing (default: SigMF in --record_dir)",
             self.cmd_record),
            (("savebuffer",), "savebuffer [path]", "write the last --keep seconds shown to a SigMF file (with the note)", self.cmd_savebuffer),
            (("note",), "note [text]", "what the next recording says it is (its SigMF description): show it, or set it", self.cmd_note),
            (("fs",), "fs <rate|measured>", "sample rate, e.g. 250k; `measured`: the rate a TCP IQ stream arrives at", self.cmd_fs),
            (("cf",), "cf <freq>", "center frequency", self.cmd_cf),
            (("nfft",), "nfft <n>", "FFT size, a power of two (or its exponent)", self.cmd_nfft),
            (("sweep",), "sweep <ms>", "ms of samples per block", self.cmd_sweep),
            (("overlap",), "overlap <0-1>", "overlap of realtime frames", self.cmd_overlap),
            (("show",), "show <ms>", "ms between frames while playing", self.cmd_show),
            (("plots", "ls"), "plots", "list the plots and their settings", self.cmd_plots),
            (("types",), "types", "list the plots that can be added, by category", self.cmd_types),
            (("about",), "about <type>", "what a plot does: its data, what it shows, what to use it for, its cost", self.cmd_about),
            (("add",), "add <type>", "add a plot, e.g. add Spectrogram", self.cmd_add),
            (("del", "rm"), "del <id>", "remove a plot", self.cmd_del),
            (("type",), "type <id> <type>", "change a plot's type", self.cmd_type),
            (("move", "mv"), "move <id> <where> [target]", "dock on a side of another plot: left|right|above|below <target>; end: under everything; tab <n>: into tab n", self.cmd_move),
            (("layout",), "layout", "the tabs, and how the shown tab's plots share it", self.cmd_layout),
            (("tab",), "tab [<n>|new|rename|del ...]", "list the tabs, show tab n (only its plots run), new [name], rename <n> <name>, del <n>", self.cmd_tab),
            (("marker", "mk"), "marker <id> add|set|del|act|kinds ...", "markers and measurements: add <kind> [key=value ...], set <marker> <key> <value>, del <marker>, act <marker> next|prev|left|right (peak)", self.cmd_marker),
            (("set",), "set <id> <key> <value>", "change a plot setting, e.g. set p1 vbw 5", self.cmd_set),
            (("export",), "export <id> csv|table|limits|json|txt <file>", "save a plot's latest frame: its traces or table as CSV, all of it as JSON, its drawing as text", self.cmd_export),
            (("act",), "act <id> <action>", "a plot's action, like a PSD's: act p1 store ref (see plots for each one's actions)", self.cmd_act),
            (("link",), "link <id> <target>", "link two plots: they share ref level, scale, vbw, window, unit and markers", self.cmd_link),
            (("unlink",), "unlink <id>", "take a plot out of its link", self.cmd_unlink),
            (("cal",), "cal <key> <value>", "set a global (every plot) setting: cal_db, ext_gain", self.cmd_cal),
            (("save",), "save <file>", "save the tabs, plots, their settings, links and markers (relaunch with --layout <file>)", self.cmd_save),
            (("listen",), "listen am|fm|nfm|usb|lsb|off [freq|-] [bw|-] [file.wav]", "demodulate a signal to the speakers (pip install pyspecan[audio]) or a WAV file", self.cmd_listen),
            (("trigrec",), "trigrec <dir>|off [before] [after]", "record a SigMF file around each trigger event: the time before (like 50m) and after it", self.cmd_trigrec),
            (("calibrate",), "calibrate <id> <dBm>", "read the strongest peak of plot <id> as a known power (a calibrated source): sets Cal", self.cmd_calibrate),
            (("run",), "run <file>", "run the commands in a file, one a line (# comments), and stop at the first that fails", self.cmd_run),
            (("wait",), "wait <seconds>", "pause (in a script, between commands)", self.cmd_wait),
            (("report",), "report <file> [title]", "write the plots as an HTML report: drawings, readouts, tables, limit logs", self.cmd_report),
            (("savestate",), "savestate <file>", "save the layout, tuning, FFT size and what the traces and references hold", self.cmd_savestate),
            (("recall",), "recall <file>", "recall a saved state: layout, tuning, FFT size, traces and references", self.cmd_recall),
            (("traces", "tr"), "traces [plot [n restart]]", "a plot's traces: mode, color and the one markers read, or start one over", self.cmd_traces),
            (("autocouple", "ac"), "autocouple [plot]", "sweep time, RBW, VBW and reference level back to auto", self.cmd_autocouple),
            (("autotune", "at"), "autotune [plot]", "tune to the strongest signal shown and let the reference level follow", self.cmd_autotune),
            (("register", "reg"), "register [list|save|load|del] [n]", "the numbered registers 1 to 10 (SCPI *SAV and *RCL): the instrument state in each", self.cmd_register),
            (("preset",), "preset [list|save|load|del|default] [name]", "named setups: save the instrument state under a name, recall it, or go back to how it started", self.cmd_preset),
            (("load",), "load <file>", "replace the tabs and plots by a saved layout", self.cmd_load),
        ):
            for name in names:
                self.commands[name] = (usage, text, fn)

    # --- core hooks --- #
    def deliver(self, frames, status):
        # image histories advance every tick, whether or not the frame gets drawn
        for pid, frame in frames.items():
            images = [self.scrollers.setdefault((pid, i), Scroller()).apply(ax.image) if ax.image else None
                      for i, ax in enumerate(frame.axes)]
            self.frames[pid] = (frame, images)

    # --- drawing --- #
    def draw(self, clear=False):
        width, height = self.view.size()
        shown = [(pid, self.frames[pid]) for pid in self.plots.visible() if pid in self.frames]
        if not shown:
            print("nothing to draw yet, read a block first (next / start)")
            return
        per = max((height - len(shown)) // len(shown), 4)
        lines = []
        for _, (frame, images) in shown:
            lines += draw_frame(frame, images, width, per, self.view.use_color)
        out = "\n".join(lines)
        if clear and self.view.tty:
            out = "\x1b[H" + out.replace("\n", "\x1b[K\n") + "\x1b[K\x1b[J"
        print(out, flush=True)

    # --- repl --- #
    def menu(self):
        try:
            line = input("pyspecan > ")
        except EOFError:
            self.view.quit()
            raise
        self.execute(line)

    def execute(self, line: str) -> bool:
        """Run one console command line, False (after saying why) when it failed. A blank line or a # comment does nothing"""
        try:
            argv = split_line(line)
        except ValueError as e:
            print(f"error: {e}")
            return False
        if not argv:
            return True
        cmd, args = argv[0].lower(), argv[1:]
        if cmd not in self.commands:
            print(f"unknown command {cmd!r}, try help")
            return False
        try:
            self.commands[cmd][2](args)
        except Exception as e: # also what the radio library raises (Busy, NotController...)
            print(f"error: {type(e).__name__}: {e}" if not isinstance(e, ValueError) else f"error: {e}")
            return False
        return True

    def _need(self, args, n, usage):
        if len(args) < n:
            raise ValueError(f"usage: {usage}")

    # the first command of each group of the help, and the group's title
    HELP_GROUPS = {"help": "General", "status": "Playback", "open": "File", "radios": "Radio", "fs": "Acquisition",
                   "plots": "Plots", "move": "Layout and tabs", "marker": "Markers, settings, export, links",
                   "cal": "Calibration", "save": "Layout files"}

    def cmd_help(self, args):
        """The commands by group, each with its short names; a long usage puts its text on the next line"""
        width, col = shutil.get_terminal_size((100, 20)).columns, 28
        names: dict[str, list[str]] = {}
        for name, (usage, _, _) in self.commands.items():
            names.setdefault(usage, []).append(name)
        for usage, (first, *short) in names.items():
            text = self.commands[first][1] + (f" (also: {', '.join(short)})" if short else "")
            if first in self.HELP_GROUPS:
                print(f"\n {self.HELP_GROUPS[first]}" if first != "help" else f" {self.HELP_GROUPS[first]}")
            lines = textwrap.wrap(text, max(width - col - 2, 30))
            if len(usage) > col - 3:
                print(f"  {usage}")
                lines = [f"{'':<{col}}{line}" for line in lines]
            else:
                lines = [f"  {usage:<{col - 2}}{lines[0]}", *(f"{'':<{col}}{line}" for line in lines[1:])]
            print("\n".join(lines))

    def cmd_quit(self, args):
        self.quit()
        self.view.quit()























    # --- plots --- #




















