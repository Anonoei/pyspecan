"""View independent controller

Owns the model, the plots and playback. A view subclasses `Controller` and only
has to say what it can draw (FEATURES) and what to do with frames (deliver):

    class Controller(_Controller):
        FEATURES = {LINE, SCATTER, IMAGE}
        def deliver(self, frames, status): ...   # {plot id: Frame}

Playback is either threaded (`start_stream`, for event driven views like web / tk) or
driven by the view calling `tick()` (console).
"""
import dataclasses
import pathlib
import threading
from typing import TYPE_CHECKING

from .. import logger
from ..model.model import Model
from ..model.sink import radio_options
from ..model.sink.live import SinkLive
from ..plots import PlotSet, Source, available, layout, layout_from_kwargs
from ..plots.frame import IMAGE, LINE, SCATTER, Frame
from ..utils import args
from ..utils.units import parse_ms
from .commands import CommandMixin
from .keeper import Keeper
from .playback import PlaybackMixin
from .presets import PresetMixin
from .state import StateMixin

if TYPE_CHECKING:
    from .audio import Listener
    from .console import ConsoleLine
    from .trigrec import TriggerRecorder


class ControllerConfig:
    show = 50.0 # [ms] between frames
    idle_release = 300000.0 # [ms] nobody watching before the radio is given up

def args_controller(parser):
    """Options every view's controller takes"""
    ctrl = args.get_group(parser, "Playback")
    ctrl.add_argument("--show", default=ControllerConfig.show, type=float, help="[ms] time between frames")
    ctrl.add_argument("--autoplay", action="store_true", help="start playing at launch, without waiting for a play command (the web view still pauses while no browser is connected)")
    ctrl.add_argument("--idle_release", default=ControllerConfig.idle_release, metavar="TIME", type=parse_ms,
                      help="give the radio up after this long with nobody watching (the web view with no browser open): a hosted radio is released for others to claim, one attached here stops streaming; a browser coming back takes it again (a time: 30s, 5m; 0 never; default 5m)")
    ctrl.add_argument("--scpi", default=None, metavar="[HOST:]PORT",
                      help="serve SCPI commands on this port (127.0.0.1 unless a host is given: anyone who can connect drives the analyzer), see pyspecan.controller.scpi")
    ctrl.add_argument("--vxi11", nargs="?", const="", default=None, metavar="[HOST][:PORT]",
                      help="serve the SCPI commands over VXI-11 too (VISA's TCPIP::host::inst0::INSTR): the portmapper on 127.0.0.1:111 unless given, which needs privileges (no login, like --scpi), see pyspecan.controller.vxi11")
    ctrl.add_argument("--hislip", nargs="?", const="", default=None, metavar="[HOST][:PORT]",
                      help="serve the SCPI commands over HiSLIP too (VISA's TCPIP::host::hislip0::INSTR), 127.0.0.1:4880 unless given (no login, like --scpi), see pyspecan.controller.hislip")
    ctrl.add_argument("--no-status", action="store_true", help="no line on the terminal saying what the web and tk views are doing")
    ctrl.add_argument("--preset", default=None, metavar="NAME", help="recall this saved setup at launch (the Presets menu, `preset save` in the console)")
    ctrl.add_argument("--keep", default=0.0, metavar="SECONDS", type=float,
                      help="keep the last SECONDS of samples shown in memory, so `savebuffer` (web: Save last) can write an event to a SigMF file after it happened (0: off; 64 million samples at most)")
    ctrl.add_argument("--record_dir", default=None, help="where a live radio's recordings go when no path is given (default: here)")
    return ctrl

class Controller(StateMixin, CommandMixin, PlaybackMixin, PresetMixin):
    """Parent controller class

    The one way to change anything: a view calls its methods (`command`, `apply_setting`, `set_radio`, `add_plot`...)
    and reads `get_state()` / `get_status()`; it does not write to the model, the sink or the plots. Every change
    takes `lock`, which a tick holds while it reads and renders, so it lands between two blocks. `model`, `source`
    and `plots` are read only; `playing` and `message` are set only by the controller (under the lock, or on its
    playback thread), and `get_status()` takes no lock (a view polls it, and must not wait for a tick) and asks the
    sink for nothing that calls the device."""
    FEATURES: set[str] = {LINE, SCATTER, IMAGE}

    CONSOLE_STATUS = False # a line on the terminal while playing (console.py): views that do not draw the terminal themselves
    console: "ConsoleLine | None" = None # the line, while it is shown

    _plot_info: tuple | None = None # (plot types, their plot_info), built when asked for
    _radio: dict | None = None      # the radio's state as get_state last asked the sink

    def __init__(self, model: Model, view, **kwargs):
        self.log = logger.new(type(self).__module__.removeprefix("pyspecan.").removesuffix(".base")) # controller.WEB
        self._model = model
        self.view = view
        self._source = Source(model)
        self._plots = PlotSet(self._source)
        spec = layout_from_kwargs(kwargs)
        layout.validate(spec, self.plot_types)
        self.plots.apply(spec)

        self.lock = threading.RLock() # guards model + plots
        self.latest: dict[str, Frame] = {} # each plot's last frame, what export writes
        self.listener: Listener | None = None # the audio Listener while listening (see listen)
        self.trigrec: TriggerRecorder | None = None # the TriggerRecorder while recording on trigger (see trigger_record)
        keep = float(kwargs.get("keep") or 0.0)
        self.keeper = Keeper(keep) if keep > 0 else None # the last seconds shown, for `save_buffer`
        self.record_note = "" # what a recording says it is (SigMF's description), for the next one
        self.playing = bool(kwargs.get("autoplay")) and model.sink.ready()
        self.running = True
        self.message = ""
        self.tuning_notes: dict[str, str] = {} # fs / cf -> asked against got, while the radio could not do what was asked
        self.time_show = float(kwargs.get("show", ControllerConfig.show))
        idle = kwargs.get("idle_release")
        self.idle_after: float | None = float(idle) / 1000.0 if idle else None # [s] nobody watching before the radio is given up, None: never
        self.idled = False  # the radio was given up for being unwatched
        self._quiet_since: float | None = None
        self.no_status = bool(kwargs.get("no_status", False))
        self.record_dir = pathlib.Path(kwargs.get("record_dir") or ".").expanduser()
        self.thread: threading.Thread | None = None
        self.scpi = None
        self.vxi11 = None
        if kwargs.get("vxi11") is not None:
            from . import vxi11
            self.vxi11 = vxi11.start(self, kwargs["vxi11"])
            self.log.info("VXI-11 portmapper on %s:%s", *self.vxi11.server_address[:2])
        self.hislip = None
        if kwargs.get("hislip") is not None:
            from . import hislip
            self.hislip = hislip.start(self, kwargs["hislip"])
            self.log.info("HiSLIP on %s:%s", *self.hislip.server_address[:2])
        if kwargs.get("scpi"):
            from . import scpi
            self.scpi = scpi.start(self, kwargs["scpi"])
            self.log.info("SCPI on %s:%s", *self.scpi.server_address[:2])
        self.note_factory()

    def start_preset(self, name: str | None):
        """Recall `--preset`, once the view's controller is whole (recalling draws, and publishes the state). A setting the
        source would not take, or a missing preset: it starts as asked otherwise, and says so"""
        if not name:
            return
        try:
            self.recall_preset(name)
        except ValueError as e:
            self.log.warning("preset %s: %s", name, e)
            self.message = f"preset {name}: {e}"

    # what the controller owns is read only: a view changes it through the controller's methods, under `lock`
    @property
    def model(self) -> Model:
        return self._model

    @property
    def source(self) -> Source:
        return self._source

    @property
    def plots(self) -> PlotSet:
        return self._plots

    # --- plots --- #
    @property
    def plot_types(self) -> list[str]:
        """Plots this view can draw"""
        return available(self.FEATURES, radio=self.sink.RADIO)

    def _check_type(self, name):
        if name not in self.plot_types:
            raise ValueError(f"unknown plot {name!r}")

    def add_plot(self, name: str, tab: int | None = None, target: str | None = None, where: str | None = None) -> str:
        """Add a plot under the others of tab `tab` (the shown one when None), or docked on a side of `target` ("left",
        "right", "above", "below": a type dragged onto the layout)"""
        self._check_type(name)
        if where and where != "end":
            return self.plots.add(name, target=target, where=where)
        return self.plots.add(name, tab=tab)

    def del_plot(self, pid: str):
        self.plots.remove(pid)

    def set_plot_type(self, pid: str, name: str):
        self._check_type(name)
        self.plots.retype(pid, name)

    def move_plot(self, pid: str, target: str | None, where: str, tab: int | None = None):
        """Dock `pid` on a side of `target` ("left", "right", "above", "below"), under everything ("end") or in
        another tab ("tab", `tab`)"""
        with self.lock:
            shown = pid in self.plots.visible()
            self.plots.move(pid, target, where, tab)
            if not shown and pid in self.plots.visible(): # moved into the shown tab: draw it
                self.redraw()

    def resize_split(self, tab: int, path: list[int], sizes: list[float]):
        """The sizes of the split at `path` (child indexes from the root) of tab `tab`"""
        self.plots.resize(tab, path, sizes)

    # --- view tabs: only the shown one's plots run --- #
    def add_tab(self, name: str | None = None, show: bool = True) -> int:
        with self.lock:
            i = self.plots.add_tab(name)
            if show:
                self.plots.show_tab(i)
        return i

    def rename_tab(self, i: int, name: str):
        self.plots.rename_tab(i, name)

    def del_tab(self, i: int):
        """Remove tab `i` and its plots"""
        with self.lock:
            self.plots.remove_tab(i)
            self.redraw()

    def move_tab(self, i: int, to: int):
        self.plots.move_tab(i, to)

    def show_tab(self, i: int):
        """Show tab `i`: its plots run from now on, and draw the current block right away"""
        with self.lock:
            self.plots.show_tab(i)
            self.redraw()

    def set_plot(self, pid: str, key: str, value):
        """Change a plot setting, plots linked to it (or every plot, for a global) follow"""
        with self.lock:
            self.plots.set(pid, key, value)
            if key == "view": # a zoom: only the plots that show this window, the others would fold their block in again
                plot = self.plots.get(pid)
                sharing = {id(p) for p in self.plots.sharing(pid, plot.setting(key))} # type: ignore[arg-type]
                self.redraw({i for i, p in self.plots if id(p) in sharing and i in self.plots.visible()})
            elif key != "enabled": # pausing a plot must not draw it
                self.redraw()

    def save_layout(self) -> str:
        """The plots, their settings, links and markers as json, for --layout or load_layout"""
        with self.lock:
            return layout.dumps(self.plots.to_spec())

    def load_layout(self, text: str):
        """Replace the plots by a saved layout (json text), nothing changes when it is invalid"""
        spec = layout.loads(text)
        layout.validate(spec, self.plot_types)
        with self.lock:
            self.plots.apply(spec)
            self.redraw()
        self.state_changed()

    def save_state(self) -> str:
        """The instrument as json: the layout, the model's tuning, FFT size, overlap and sweep time, and what the plots'
        traces and references hold (`plots.instrument`), for load_state. A radio's controls (gain stages, filter, DC correction...) are in it too
        (not bias-T)"""
        from ..plots import instrument
        with self.lock:
            m = self.model
            sink = self.sink
            model = {"nfft_exp": m.get_nfft().bit_length() - 1, "overlap": m.get_overlap()}
            if sink.ready(): # with no file or radio open there is no tuning: what stands in for it would be recalled onto one
                fs = m.get_fs()
                model.update(fs=fs, cf=m.get_cf(), sweep="auto" if m.sweep_auto else m.get_sweep_samples() / fs * 1000.0)
            if isinstance(sink, SinkLive):
                # the radio's controls, but not the total gain (the stages say it) and not bias-T (power out of the connector is never a surprise)
                model["radio"] = {o["key"]: o["value"] for o in sink.status()["options"]
                                  if o["value"] is not None and o["key"] not in ("gain", "set:bias_t")}
            held = [instrument.capture_plot(self.plots.get(pid)) for pid in self.plots.order()]
            return instrument.dumps(layout.to_dict(self.plots.to_spec()), model, held)

    def load_state(self, text: str):
        """Recall a saved state: the layout, then the model's settings and the traces. Nothing changes when the file is
        invalid; a setting the source will not take (a radio controlled elsewhere) is reported after the rest is in"""
        from ..plots import instrument
        d = instrument.loads(text)
        spec = layout.from_dict(d["layout"])
        layout.validate(spec, self.plot_types)
        instrument.check(d["plots"])
        problems = []
        with self.lock:
            for key, now in (("fs", self.model.get_fs()), ("cf", self.model.get_cf())):
                if key in d["model"] and d["model"][key] != now:
                    try:
                        self.setting(key, d["model"][key])
                    except Exception as e:
                        problems.append(f"{key}: {e}")
            saved = d["model"].get("radio") or {}
            for key, value in sorted(saved.items(), key=lambda kv: radio_options.apply_order(kv[0])) if self.sink.RADIO else ():
                if key == "lo_offset" and saved.get("set:ddc") is False and not value:
                    continue # no offset and no converter to shift with: there is nothing to set
                try:
                    self.setting(f"radio:{key}", value)
                except Exception as e:
                    problems.append(f"{key}: {e}")
            for key in ("nfft_exp", "overlap", "sweep"):
                if key in d["model"]:
                    try:
                        self.setting(key, d["model"][key])
                    except Exception as e:
                        problems.append(f"{key}: {e}")
            self.plots.apply(spec) # after the settings: they reset the plots
            for pid, held in zip(self.plots.order(), d["plots"], strict=False):
                problems += instrument.restore_plot(self.plots.get(pid), held)
            self.redraw()
        self.state_changed()
        if problems:
            raise ValueError("state recalled, but " + "; ".join(problems))

    def link_plot(self, pid: str, target: str) -> str:
        """Link `pid` to `target`: they share level / processing settings, the auto ref level and markers"""
        with self.lock:
            lid = self.plots.link(pid, target)
            self.redraw()
        self.state_changed()
        return lid

    def unlink_plot(self, pid: str):
        with self.lock:
            self.plots.unlink(pid)
            self.redraw()
        self.state_changed()

    def _markers(self, pid: str):
        plot = self.plots.get(pid)
        if not plot.MARKERS:
            raise ValueError(f"{plot.NAME} has no markers")
        return plot.markers

    def add_marker(self, pid: str, kind: str, **params) -> str:
        with self.lock:
            mid = self._markers(pid).add(kind, **params)
            self.redraw()
            return mid

    def del_marker(self, pid: str, mid: str):
        with self.lock:
            self._markers(pid).remove(mid)
            self.redraw()

    def set_marker(self, pid: str, mid: str, key: str, value):
        with self.lock:
            self._markers(pid).set(mid, key, value)
            self.redraw()

    def render(self, only=None) -> dict:
        """The plots' frames for the current block, kept as each one's latest (`only`: those of these plots)"""
        self.source.playing = self.playing
        thread = getattr(self, "thread", None)
        self.source.continues = thread is not None and thread.is_alive()
        frames = self.plots.update(self.report_error) if only is None else self.plots.update(self.report_error, only)
        overload = getattr(self.sink, "overload", None)
        over = [("Input", "OVERLOAD")] if callable(overload) and overload() else [] # on the plots too, where the trace is read
        for pid, frame in frames.items(): # all the plot's limits in one word, where the trace is read
            plot = self.plots.plots.get(pid)
            verdict = plot.markers.overall() if plot is not None and plot.MARKERS else None
            added = over + ([("Limits", verdict)] if verdict else [])
            if added: # on a copy: a plot may keep its frame, to draw over (a sweep's progress)
                frames[pid] = dataclasses.replace(frame, readout=[*frame.readout, *added])
        self.latest.update(frames)
        for pid in [p for p in self.latest if p not in self.plots.plots]: # removed plots
            del self.latest[pid]
        return frames

    def export(self, pid: str, what: str = "csv") -> str:
        """Plot `pid`'s latest frame as text: "csv" its traces, "table" its marker table, "json" all of it; "limits" is
        the log of its limit markers' verdicts"""
        from ..plots.export import FORMATS, limits_csv
        if what not in (*FORMATS, "limits"):
            raise ValueError(f"export as {what!r}? one of {', '.join((*FORMATS, 'limits'))}")
        plot = self.plots.get(pid) # an unknown plot raises
        if what == "limits":
            text = limits_csv(getattr(getattr(plot, "markers", None), "log", None))
            if not text:
                raise ValueError(f"{pid} has tested no limit yet: add a limit marker and step or play")
            return text
        frame = self.latest.get(pid)
        if frame is None:
            raise ValueError(f"{pid} has drawn nothing yet: step or play first")
        text = FORMATS[what](frame)
        if not text:
            raise ValueError(f"{pid} has no {what} to export")
        return text

    def listen(self, mode: str | None, freq: float | None = None, bw: float | None = None, target: str | None = None) -> str:
        """Listen to the signal at `freq` (the center when None) demodulated as `mode` (AM, FM, NFM, USB, LSB) through a filter
        `bw` wide (the mode's usual when None): to the speakers, or to the WAV file `target`. `mode` None (or "off") stops.
        Returns what it did"""
        from ..measure import audio
        from .audio import Listener, SpeakerOutput, WavOutput
        with self.lock:
            if self.listener is not None:
                self.listener.close()
                self.listener = None
            if mode is None or str(mode).lower() == "off":
                return "listening off"
            if str(mode).upper() not in audio.MODES:
                raise ValueError(f"unknown mode {mode!r}, one of {', '.join(audio.MODES)}")
            out = WavOutput(target, audio.AUDIO_RATE) if target else SpeakerOutput(audio.AUDIO_RATE)
            self.listener = Listener(mode, freq, bw, out)
            where = f"{freq:g} Hz" if freq is not None else "the center"
            return f"listening to {where} as {str(mode).upper()} on {out.path}"

    def trigger_record(self, directory: str | None, pre: float = 0.0, post: float = 1.0) -> str:
        """Record on trigger: a SigMF file in `directory` for each trigger event, with `pre` seconds before it and `post` after
        the last one (see `trigrec`). A trigger is a plot with its Trigger on mask, gated or external finding its event, or an
        external trigger event. `directory` None (or "off") stops it. Returns what it did"""
        from .trigrec import TriggerRecorder
        with self.lock:
            if self.trigrec is not None:
                self.trigrec.close()
            if directory is None or str(directory).lower() == "off":
                files = len(self.trigrec.files) if self.trigrec is not None else 0
                self.trigrec = None
                return f"trigger recording off ({files} recorded)"
            self.trigrec = TriggerRecorder(directory, pre, post)
            return f"recording on trigger to {self.trigrec.dir}: {pre:g} s before, {post:g} s after"

    def calibrate(self, pid: str, level_dbm: float) -> str:
        """Calibrate the levels against a source of known power: plot `pid`'s strongest peak is read as `level_dbm`. Sets the manual
        Cal (and Cal source to manual) so the plot's unit reads that level, and returns what it did. A power unit is needed
        (dBm, dBmV, dBuV), and the source has to be the strongest signal in the span"""
        import numpy as np

        from ..measure import units
        with self.lock:
            plot = self.plots.get(pid)
            last = getattr(plot, "last", None)
            if last is None or not len(last):
                raise ValueError(f"{pid} has no trace yet: step or play first")
            unit = getattr(plot, "unit", None)
            if unit not in units.LEVEL_OFFSET or units.is_density(unit):
                raise ValueError(f"calibrate needs a power unit (dBm, dBmV, dBuV), {pid} is in {unit}")
            read_dbm = float(np.max(last)) - units.LEVEL_OFFSET[unit]
            if not np.isfinite(read_dbm) or read_dbm < -250:
                raise ValueError("no signal to calibrate against")
            cal = plot.calibration()[0]
            new = cal + (level_dbm - read_dbm)
            self.plots.set_global("cal_source", "manual")
            self.plots.set_global("cal_db", new)
            self.redraw()
            return f"Cal {cal:.2f} -> {new:.2f} dB: the strongest peak read {read_dbm:.2f} dBm, set to {level_dbm:.2f} dBm (Cal source: manual)"

    def report(self, title: str = "pyspecan report") -> str:
        """The latest frames of the plots shown as an HTML page (`plots.report`): the instrument's tuning, and for each plot
        its drawing, readout, table and the log of its limit verdicts"""
        from .. import __version__
        from ..plots import report
        from ..plots.parse import fmt_hz
        with self.lock:
            if not self.latest:
                raise ValueError("nothing has been drawn yet: step or play first")
            m = self.model
            fs = m.get_fs()
            sink = getattr(self, "sink", None)
            source = type(sink).__name__ if sink is None else f"{type(sink).__name__} {getattr(sink, 'path', '') or ''}".strip()
            facts = [("Source", source), ("Center", fmt_hz(m.get_cf())), ("Sample rate", fmt_hz(fs)), ("FFT size", str(m.get_nfft())),
                     ("Overlap", f"{m.get_overlap():g}"), ("pyspecan", __version__)]
            sections = []
            for pid in self.plots.order():
                frame = self.latest.get(pid)
                if frame is not None:
                    plot = self.plots.get(pid)
                    log = getattr(getattr(plot, "markers", None), "log", None)
                    sections.append(report.plot_section(pid, plot.NAME, frame, list(log) if log else None))
            return report.report_html(title, facts, sections)

    def plot_action(self, pid: str, action: str):
        """One of a plot's ACTIONS (a PSD's "store ref")"""
        with self.lock:
            plot = self.plots.get(pid)
            if action not in plot.ACTIONS:
                raise ValueError(f"{plot.NAME} has no action {action!r}, it has: {', '.join(plot.ACTIONS) or 'none'}")
            plot.act(action)
            self.redraw()

    def marker_action(self, pid: str, mid: str, action: str):
        """A marker's action (a peak marker's next / prev peak) on the plot's latest trace"""
        from ..plots.markers.core import MARKER_TO
        with self.lock:
            markers = self._markers(pid) # raises when the plot has none
            if action in MARKER_TO:
                self._marker_to(pid, markers, mid, action)
                return
            self.plots.get(pid).marker_action(mid, action)
            self.redraw()

    def _marker_to(self, pid: str, markers, mid: str, action: str):
        """"to center": tune the analyzer to the marker's frequency; "to ref": the plot's reference level at its level"""
        from ..plots.markers.core import MARKER_KINDS
        mid = str(mid).upper()
        if mid not in markers.items:
            raise ValueError(f"no marker {mid}")
        if action not in MARKER_KINDS.get(markers.items[mid]["kind"]).ACTIONS:
            raise ValueError(f"a {markers.items[mid]['kind']} marker has no action {action!r}")
        if mid not in markers.positions:
            raise ValueError(f"{mid} has no position yet: step or play first")
        f, level = markers.positions[mid]
        if action == "to center":
            self._need_tunable()
            self.setting("cf", f)
        else:
            self.set_plot(pid, "ref_level", f"{level:.1f}")

    def set_marker_params(self, pid: str, mid: str, values: dict):
        """Several settings of one marker at once, one redraw (a mouse drag edits center and width together)"""
        with self.lock:
            self._markers(pid).set_many(mid, values)
            self.redraw()

    def redraw(self, only=None):
        """Draw the current block again (`only`: these plots), markers edited while stopped would show nothing until the next block"""
        with self.lock:
            if self.playing or self.source.seq == 0: # playing: the next block shows it, nothing read yet: nothing to draw
                return
            self.deliver(self.render(only), self.get_status())

    def reset_plots(self):
        with self.lock:
            self.source.reset()
            self.plots.reset()

    # --- view hooks --- #
    def deliver(self, frames: dict[str, Frame], status: dict):
        """Show the frames of one tick, runs on the playback thread (or in tick())"""
        raise NotImplementedError()

    def state_changed(self):
        """Something other than frames changed (settings, playing, plots), tell the view"""

