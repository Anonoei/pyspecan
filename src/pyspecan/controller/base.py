"""View independent controller

Owns the model, the plots and playback. A view subclasses `Controller` and only
has to say what it can draw (FEATURES) and what to do with frames (deliver):

    class Controller(_Controller):
        FEATURES = {LINE, SCATTER, IMAGE}
        def deliver(self, frames, status): ...   # {plot id: Frame}

Playback is either threaded (`start_stream`, for event driven views like web / tk) or
driven by the view calling `tick()` (console).
"""
import datetime as dt
import math
import pathlib
import sys
import threading
import time

from .. import logger
from ..model.base import ModelConfig
from ..model.model import Model
from ..model.sink.file import FORMATS
from ..obj import Frequency
from ..plots import CATEGORIES, GLOBAL_SETTINGS, PLOTS, PlotSet, Source, available, layout, layout_from_kwargs
from ..plots.frame import IMAGE, LINE, SCATTER, Frame
from ..utils import args
from ..utils.time import strfmt_td


class ControllerConfig:
    show = 50.0 # [ms] between frames

def args_controller(parser):
    """Options every view's controller takes"""
    ctrl = args.get_group(parser, "Playback")
    ctrl.add_argument("--show", default=ControllerConfig.show, type=float, help="[ms] time between frames")
    ctrl.add_argument("--record_dir", default=None, help="where a live radio's recordings go when no path is given (default: here)")
    return ctrl

class Controller:
    """Parent controller class"""
    FEATURES: set[str] = {LINE, SCATTER, IMAGE}

    _plot_info: tuple | None = None # (plot types, their plot_info), built when asked for
    _radio: dict | None = None      # the radio's state as get_state last asked the sink

    def __init__(self, model: Model, view, **kwargs):
        self.log = logger.new(type(self).__module__.removeprefix("pyspecan.").removesuffix(".base")) # controller.WEB
        self.model = model
        self.view = view
        self.source = Source(model)
        self.plots = PlotSet(self.source)
        spec = layout_from_kwargs(kwargs)
        layout.validate(spec, self.plot_types)
        self.plots.apply(spec)

        self.lock = threading.RLock() # guards model + plots
        self.latest: dict[str, Frame] = {} # each plot's last frame, what export writes
        self.playing = False
        self.running = True
        self.message = ""
        self.time_show = float(kwargs.get("show", ControllerConfig.show))
        self.record_dir = pathlib.Path(kwargs.get("record_dir") or ".").expanduser()
        self.thread: threading.Thread | None = None

    # --- plots --- #
    @property
    def plot_types(self) -> list[str]:
        """Plots this view can draw"""
        return available(self.FEATURES, radio=hasattr(self.sink, "sweep"))

    def _check_type(self, name):
        if name not in self.plot_types:
            raise ValueError(f"unknown plot {name!r}")

    def add_plot(self, name: str, tab: int | None = None) -> str:
        """Add a plot under the others of tab `tab` (the shown one when None)"""
        self._check_type(name)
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
            if key != "enabled": # pausing a plot must not draw it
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

    def render(self) -> dict:
        """The plots' frames for the current block, kept as each one's latest"""
        frames = self.plots.update(self.report_error)
        self.latest.update(frames)
        for pid in [p for p in self.latest if p not in self.plots.plots]: # removed plots
            del self.latest[pid]
        return frames

    def export(self, pid: str, what: str = "csv") -> str:
        """Plot `pid`'s latest frame as text: "csv" its traces, "table" its marker table, "json" all of it"""
        from ..plots.export import FORMATS
        if what not in FORMATS:
            raise ValueError(f"export as {what!r}? one of {', '.join(FORMATS)}")
        self.plots.get(pid) # an unknown plot raises
        frame = self.latest.get(pid)
        if frame is None:
            raise ValueError(f"{pid} has drawn nothing yet: step or play first")
        text = FORMATS[what](frame)
        if not text:
            raise ValueError(f"{pid} has no {what} to export")
        return text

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
        with self.lock:
            plot = self.plots.get(pid)
            markers = self._markers(pid)
            if plot.last is None:
                raise ValueError("no trace yet: step or play first")
            markers.act(mid, action, plot, plot.last, plot.bin_freqs(len(plot.last)))
            self.redraw()

    def set_marker_params(self, pid: str, mid: str, values: dict):
        """Several settings of one marker at once, one redraw (a mouse drag edits center and width together)"""
        with self.lock:
            self._markers(pid).set_many(mid, values)
            self.redraw()

    def redraw(self):
        """Draw the current block again, markers edited while stopped would show nothing until the next block"""
        with self.lock:
            if self.playing or self.source.seq == 0: # playing: the next block shows it, nothing read yet: nothing to draw
                return
            self.deliver(self.render(), self.get_status())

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

    # --- state --- #
    @property
    def sink(self):
        return self.model.sink

    def get_status(self) -> dict:
        """The parts of the state that change while streaming"""
        status = {"playing": self.playing, "message": self.message}
        radio = self.sink.live_status()
        if radio is not None: # what changes block to block, the rest of the radio is in the state
            status["radio_live"] = radio
        stream = self.sink.stream_status()
        if stream is not None:
            status["stream"] = stream
        if self.sink.SEEKABLE:
            status.update({
                "cur_samp": self.sink.cur_samp,
                "time_cur": strfmt_td(dt.timedelta(seconds=self.sink.cur_time())),
            })
        return status

    def plot_info(self) -> dict:
        """{plot type: its category and what it does} for the plot types this view draws, see plots.base.About"""
        types = self.plot_types
        if self._plot_info is None or self._plot_info[0] != types:
            self._plot_info = (types, {name: PLOTS.get(name).about() for name in types})
        return self._plot_info[1]

    def plot_groups(self) -> list[tuple[str, list[str]]]:
        """[(category, plot types)] in CATEGORIES order, only the ones that have any"""
        info = self.plot_info()
        return [(c, [n for n in self.plot_types if info[n]["category"] == c]) for c in CATEGORIES
                if any(info[n]["category"] == c for n in self.plot_types)]

    def get_state(self, radio: bool = True) -> dict:
        """Everything a view shows. `radio` False: the radio's state as it was last asked for (it takes calls to the
        device, and a plot edit does not change it)"""
        with self.lock:
            sink = self.sink
            state = {
                **self.get_status(),
                "sink": type(sink).__name__,
                "fs": str(sink.get_fs()),
                "cf": str(sink.get_cf()),
                "nfft": self.model.get_nfft(),
                "nfft_exp": self.model.get_nfft().bit_length() - 1,
                "overlap": self.model.get_overlap(),
                "block_size": self.model.get_block_size(),
                "sweep": round(self.model.get_sweep_time(), 3),
                "sweep_samples": self.model.get_sweep_samples(),
                "show": self.time_show,
                "plot_types": self.plot_types,
                "plot_info": self.plot_info(),
                "categories": list(CATEGORIES),
                **self.plots.describe(),
            }
            if sink.RADIO:
                if radio or self._radio is None:
                    self._radio = sink.status()
                state["radio"] = self._radio
            if sink.SEEKABLE:
                state.update({
                    "path": str(sink.get_path() or ""),
                    "fmt": sink.get_fmt().name,
                    "formats": FORMATS,
                    "max_samp": sink.max_samp,
                    "time_tot": strfmt_td(dt.timedelta(seconds=sink.tot_time())),
                })
            return state

    # --- commands --- #
    QUIET_COMMANDS = ("next", "prev") # stepping block by block: logged at debug
    def command(self, cmd: str):
        (self.log.debug if cmd in self.QUIET_COMMANDS else self.log.info)("command %s", cmd)
        if cmd == "stop":
            # not under the lock: the playback thread holds it for a whole block (a persistence plot takes long),
            # and waiting for it here freezes a view that calls this from its event loop. The flag is all it needs,
            # the block in flight finishes and the next tick sees it
            self.playing = False
            return
        with self.lock:
            if cmd == "start":
                if not self.sink.ready():
                    raise ValueError("no file selected" if self.sink.SEEKABLE else "no device")
                self.playing = True
                self.message = ""
            elif cmd == "reset":
                self.playing = False
                self.model.reset()
                self.reset_plots()
                self.message = ""
            elif cmd == "record":
                self.start_record()
            elif cmd == "record_stop":
                self.stop_record()
            elif cmd in ("claim", "release", "reconnect"):
                self._need_radio()
                self.playing = False
                if cmd == "reconnect":
                    self.sink.reconnect()
                    self.reset_plots()
                elif cmd == "claim":
                    self.sink.claim_control()
                    self.reset_plots()
                else:
                    self.sink.release_control()
                self.message = f"{self.sink.status()['control']}: {self.sink.name}"
                self.state_changed()
            elif cmd in ("next", "prev"):
                if not self.sink.ready():
                    raise ValueError("no file selected" if self.sink.SEEKABLE else "no device")
                if cmd == "prev" and not self.sink.SEEKABLE:
                    raise ValueError("sink does not support going back")
                self.playing = False
                self.message = "" if self.step(cmd == "next") else "END"
            else:
                raise ValueError(f"unknown command {cmd!r}")

    def setting(self, key: str, value):
        self.log.info("set %s = %s", key, value)
        with self.lock:
            if key == "fs" and str(value).strip().lower() == "measured": # a network stream's arrival rate, when asked
                value = self.measured_fs()
            if key in ("fs", "cf"):
                asked = Frequency.get(value)
                (self.model.set_fs if key == "fs" else self.model.set_cf)(value)
                self.reset_plots() # the carried samples and what was averaged are from the old tuning
                got = (self.model.get_fs() if key == "fs" else self.model.get_cf())
                # the radio decides what it can do (pysdrlib clamps and snaps), say so instead of looking like it took it
                self.message = "" if got.raw == asked.raw else f"{key} is {got} ({asked} is not available)"
            elif key == "device":
                self._need_radio()
                self.playing = False
                self.sink.set_device(value)
                self.reset_plots()
                self.message = f"{self.sink.status()['control']}: {self.sink.name}"
                self.state_changed()
            elif key == "antenna":
                self._need_radio()
                self.sink.set_antenna(value)
                self.reset_plots() # a chain with another converter retunes it
                self.message = f"antenna {value}"
                self.state_changed()
            elif key == "nfft_exp":
                exp = int(value)
                lo, hi = ModelConfig.nfft_exp_min, ModelConfig.nfft_exp_max
                if not lo <= exp <= hi:
                    raise ValueError(f"nfft exponent must be {lo}-{hi}")
                self.model.set_nfft(2**exp)
                self.reset_plots()
            elif key == "overlap":
                self.model.set_overlap(value)
                self.reset_plots()
            elif key == "sweep":
                self.model.set_sweep_time(float(value))
                self.reset_plots()
            elif key == "show":
                self.time_show = max(float(value), 0.0)
            elif key == "samp":
                self._need_file()
                self.playing = False
                self.sink.seek(int(value))
                self.source.reset()
            elif key == "path":
                self.set_path(value)
            elif key in {g.key for g in GLOBAL_SETTINGS}:
                self.plots.set_global(key, value)
                self.redraw()
            elif key == "fmt":
                self._need_file()
                if value not in FORMATS:
                    raise ValueError(f"unknown format {value!r}")
                self.playing = False
                self.sink.set_fmt(value)
                self.sink.reset()
                self.reset_plots()
            else:
                raise ValueError(f"unknown setting {key!r}")

    def measured_fs(self) -> float:
        """The rate samples arrive at (a network stream), to 4 significant digits: a second's measurement jitters"""
        rate = self.sink.measured_rate()
        if not rate:
            raise ValueError("no measured rate: nothing has arrived yet, or this source does not measure one")
        return float(round(rate, 3 - int(math.floor(math.log10(rate)))))

    def _need_radio(self):
        if not self.sink.RADIO:
            raise ValueError("the sink is a file, there is no radio")

    def radios(self) -> list[dict]:
        """Radios that can be picked, a server that is down does not get in the way"""
        return self.sink.radios() if self.sink.status() is not None else []

    # --- recording a live radio --- #
    def record_path(self) -> pathlib.Path:
        """A new recording's path when none is given: pyspecan-<UTC time>-<center frequency>.sigmf in record_dir"""
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return self.record_dir / f"pyspecan-{stamp}-{int(self.sink.get_cf().raw)}Hz.sigmf"

    def start_record(self, path=None) -> str:
        """Record every sample the radio delivers to `path` (default: record_path()), and play if stopped: reading is what
        records. A path whose extension names no format (.cfile, .cs16, .cu8...) is a SigMF recording"""
        with self.lock:
            self._need_radio()
            path = pathlib.Path(path).expanduser() if path else self.record_path()
            written = self.sink.start_record(path)
            self.playing = True
            self.message = f"recording to {written}"
        self.log.info("recording to %s", written)
        self.state_changed()
        return written

    def stop_record(self):
        with self.lock:
            self._need_radio()
            rec = self.sink.recording()
            self.sink.stop_record()
            self.message = f"recorded {rec['seconds']:g} s to {rec['path']}" if rec else ""
        self.log.info("%s", self.message or "recording stopped")
        self.state_changed()

    def _need_file(self):
        if not self.sink.SEEKABLE:
            raise ValueError("sink does not support seeking")

    def set_path(self, value):
        """Open a file, views can restrict where files may come from"""
        self._need_file()
        path = pathlib.Path(str(value)).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f"not a file: {path}")
        self.playing = False
        self.sink.set_path(path)
        self.reset_plots()
        self.message = self.sink.note # what was assumed about it (its format), else nothing
        self.log.info("opened %s", path)

    # --- playback --- #
    def step(self, forward=True) -> bool:
        """Read one block and run the plots on it, returns False if no data was available"""
        sink = self.sink
        count = self.model.get_block_size()
        if not forward:
            self.source.reset() # the carried samples are no longer adjacent
        valid = sink.next(count) if forward else sink.prev(count)
        if not valid:
            return False
        if sink.take_retuned(): # a radio controlled elsewhere was retuned: what was carried is from the old tuning
            self.source.reset()
            self.plots.reset()
            self.state_changed()
        self.source.tick(sink.contiguous)
        self.deliver(self.render(), self.get_status())
        return True

    def tick(self) -> bool:
        """One playback step paced to `show`, returns False when playback stopped (end of data, error)"""
        t0 = time.perf_counter()
        with self.lock:
            if not self.playing:
                return False
            try:
                valid = self.step()
                if not valid:
                    self.message = "END"
                    self.log.info("playback stopped: %s", "end of the file" if self.sink.SEEKABLE else "no samples")
                elif self.message == "END":
                    self.message = ""
            except Exception as e: # keep playback alive
                self.report_error("playback failed", e)
                valid = False
            if not valid:
                self.playing = False
        if not valid:
            self.state_changed()
            return False
        wait = self.time_show/1000 - (time.perf_counter() - t0)
        if wait > 0:
            time.sleep(wait)
        return True

    def report_error(self, what: str, error: Exception):
        """Failures must not be silent: the logger is off by default, so also print to stderr"""
        import traceback
        traceback.print_exception(error, file=sys.stderr)
        self.log.error("%s: %s", what, error)
        self.message = f"ERROR: {type(error).__name__}: {error}"

    def _stream(self):
        while self.running:
            if not self.playing or not self.can_stream():
                time.sleep(0.05)
                continue
            self.tick()

    def can_stream(self) -> bool:
        """Views with nobody to show frames to (no browser connected) pause playback"""
        return True

    def start_stream(self):
        self.thread = threading.Thread(target=self._stream, name="stream", daemon=True)
        self.thread.start()

    QUIT_WAIT = 3.0 # [s] the stream thread gets to finish its block (a radio read waits at most 2 s) before the sink closes

    def quit(self):
        self.running = False
        self.playing = False
        t = self.thread
        if t is not None and t is not threading.current_thread() and t.is_alive():
            t.join(timeout=self.QUIT_WAIT) # closing the radio under a read in progress would fail that read
        try:
            self.sink.close() # a radio on a server is detached from, not left streaming
        except Exception as e:
            self.log.warning("closing the sink: %s", e)
