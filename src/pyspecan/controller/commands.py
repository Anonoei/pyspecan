"""What a view asks a controller to do: commands (start, stop, record...), settings of the model and the sink"""
import datetime as dt
import math
import pathlib
from typing import TYPE_CHECKING

import numpy as np
from pysdrlib import controls, units

from ..model.base import ModelConfig, check_nfft
from ..model.sink.file import FORMATS, SinkFile
from ..model.sink.live import SinkLive
from ..plots import GLOBAL_SETTINGS
from ..utils.notes import asked_note
from ..utils.units import parse_ms

if TYPE_CHECKING:
    from .host import Host
else:
    Host = object


class CommandMixin(Host):
    """Commands and settings of a Controller, one place for what each does and which values it takes"""
    QUIET_COMMANDS = ("next", "prev") # stepping block by block: logged at debug
    # what a command or setting is called by a view -> the method that does it, `_cmd_*(self)` and `_set_*(self, value)`
    COMMANDS = {"start": "_cmd_start", "reset": "_cmd_reset", "record": "_cmd_record", "record_stop": "_cmd_record_stop", "save_buffer": "_cmd_save_buffer",
                "claim": "_cmd_claim", "release": "_cmd_release", "reconnect": "_cmd_reconnect",
                "next": "_cmd_next", "prev": "_cmd_prev", "trigger": "_cmd_trigger"}
    SETTINGS = {"fs": "_set_tuning", "cf": "_set_tuning", "device": "_set_device", "antenna": "_set_antenna",
                "nfft": "_set_nfft", "nfft_exp": "_set_nfft_exp", "overlap": "_set_overlap", "sweep": "_set_sweep", "show": "_set_show",
                "samp": "_set_samp", "path": "set_path", "fmt": "_set_fmt", "record_note": "_set_record_note"}

    def command(self, cmd: str):
        (self.log.debug if cmd in self.QUIET_COMMANDS else self.log.info)("command %s", cmd)
        if cmd == "stop":
            # not under the lock: the playback thread holds it for a whole block (a persistence plot takes long),
            # and waiting for it here freezes a view that calls this from its event loop. The flag is all it needs,
            # the block in flight finishes and the next tick sees it
            self.playing = False
            return
        if cmd not in self.COMMANDS:
            raise ValueError(f"unknown command {cmd!r}")
        with self.lock:
            getattr(self, self.COMMANDS[cmd])(cmd)

    def setting(self, key: str, value):
        self.log.info("set %s = %s", key, value)
        with self.lock:
            if key == "fs" and str(value).strip().lower() == "measured": # a network stream's arrival rate, when asked
                value = self.measured_fs()
            if key in self.SETTINGS:
                handler = getattr(self, self.SETTINGS[key])
                (handler(key, value) if key in ("fs", "cf") else handler(value))
            elif key.startswith("radio:"):
                self.set_radio(key[6:], value)
            elif key in {g.key for g in GLOBAL_SETTINGS}:
                self.plots.set_global(key, value)
                self.redraw()
            else:
                raise ValueError(f"unknown setting {key!r}")

    # --- commands --- #
    def _need_ready(self):
        if not self.sink.ready():
            raise ValueError("no file selected" if self.sink.SEEKABLE else "no device")

    def _cmd_start(self, _cmd):
        self._need_ready()
        self.playing = True
        self.message = ""

    def _cmd_reset(self, _cmd):
        self.playing = False
        self.model.reset()
        self.reset_plots()
        self.message = ""

    def _cmd_record(self, _cmd):
        self.start_record()

    def _cmd_record_stop(self, _cmd):
        self.stop_record()

    def _cmd_claim(self, _cmd):
        self._radio_control("claim_control", reset=True)

    def _cmd_release(self, _cmd):
        self._radio_control("release_control", reset=False)

    def _cmd_reconnect(self, _cmd):
        self._radio_control("reconnect", reset=True)

    def set_radio(self, option: str, value):
        """One of the radio's controls (`pyspecan.model.sink.radio_options`: gain, its stages and mode, the filter, the reference
        error, the clock, bias-T, DC correction and the radio's own settings), under the lock. Raises what the radio refuses"""
        sink = self._need_radio()
        with self.lock:
            got = sink.set_option(option, value)
            self.reset_plots() # a level, a filter or a reference moves what the plots hold
            self.message = f"{option} {controls.show(value if got is None else got)}"
            self.state_changed()

    def _radio_control(self, action: str, reset: bool):
        """Who controls the radio changed (or its connection): stop, do it (a SinkLive method), say who has it now"""
        sink = self._need_radio()
        self.playing = False
        getattr(sink, action)()
        if reset:
            self.reset_plots()
        self.message = f"{sink.status()['control']}: {sink.name}"
        self.state_changed()

    def _cmd_next(self, cmd):
        self._step(cmd)

    def _cmd_trigger(self, _cmd):
        """An external trigger event: while playing the next block is the triggered one, stopped it reads one"""
        self.source.trigger()
        if not self.playing:
            self._step("next")

    def _need_tunable(self):
        """Tuning to what is shown needs a source that moves with it: a file's center frequency is only what its samples are
        labelled with, so "tuning" one would show the signal somewhere else"""
        if self.sink.SEEKABLE:
            raise ValueError("a recording can't be tuned: its center frequency only labels its samples (set Center if it is wrong)")

    def auto_tune(self, pid: str | None = None) -> str:
        """One touch: tune to the strongest signal the plot `pid` (else the first frequency plot) shows, and let it choose its
        reference level again. Returns what it did"""
        with self.lock:
            self._need_tunable()
            cf, half = self.sink.get_cf(), self.sink.get_fs() / 2
            for p in ([pid] if pid else list(self.plots.visible())):
                frame = self.latest.get(p)
                for axis in (frame.axes if frame else ()):
                    for tr in axis.traces:
                        if axis.xfmt != "freq" or axis.projection != "2d" or len(tr.y) < 2 or (tr.x is None and axis.xmin is None):
                            continue
                        # an offset or baseband axis (Phase Noise, Analog Demod) is not where the signal is on the air
                        sweeps = hasattr(self.plots.get(p), "ranges")
                        if not sweeps and (axis.xlog or axis.xmin is None or axis.xmin > cf or axis.xmax < cf - half / 2): # type: ignore[operator]
                            continue
                        y = np.asarray(tr.y, float)
                        if not np.isfinite(y).any():
                            continue
                        i = int(np.nanargmax(y))
                        f = float(tr.x[i]) if tr.x is not None else axis.xmin + i * (axis.xmax - axis.xmin) / (len(y) - 1) # type: ignore[operator]
                        self.setting("cf", f)
                        if "ref_level" in self.plots.get(p).settings():
                            self.set_plot(p, "ref_level", "auto")
                        return f"Tuned to {units.format(f, 'Hz')} ({y[i]:.1f} dB)"
            raise ValueError("no spectrum on screen to find a signal in: start or step first")

    def restart_trace(self, pid: str, i: int):
        """Start a spectrum plot's trace `i` (from 0) over: its hold or average begins again"""
        with self.lock:
            plot = self.plots.get(pid)
            if not hasattr(plot, "restart_trace"):
                raise ValueError(f"{plot.NAME} has no traces")
            plot.restart_trace(i)
            self.redraw()

    COUPLED = ("rbw", "vbw", "ref_level") # what Auto couple hands back to the plot

    def auto_couple(self, pid: str | None = None) -> str:
        """Everything that can follow the rest back to auto (auto couple): the sweep time, and the plot's RBW, VBW and
        reference level (`pid`, else every plot that has them)"""
        with self.lock:
            self.setting("sweep", "auto")
            done = []
            for p in ([pid] if pid else list(self.plots.visible())):
                have = self.plots.get(p).settings()
                for key in self.COUPLED:
                    if key in have and have[key] != "auto":
                        self.set_plot(p, key, "auto")
                        done.append(key)
            return "Auto coupled: sweep time" + "".join(f", {k}" for k in dict.fromkeys(done))

    def _cmd_prev(self, cmd):
        self._step(cmd)

    def _step(self, cmd):
        self._need_ready()
        if cmd == "prev" and not self.sink.SEEKABLE:
            raise ValueError("sink does not support going back")
        self.playing = False
        self.message = "" if self.step(cmd == "next") else "END"

    # --- settings: each says what it needs, checks the value, does it and says what the views must redo --- #
    def _set_tuning(self, key: str, value):
        asked = units.parse_hz(value)
        (self.model.set_fs if key == "fs" else self.model.set_cf)(value)
        self.reset_plots() # the carried samples and what was averaged are from the old tuning
        got = (self.model.get_fs() if key == "fs" else self.model.get_cf())
        # the radio decides what it can do (pysdrlib clamps and snaps), say so instead of looking like it took it
        self.message = "" if got == asked else f"{key} is {units.format(got, 'Hz')} ({units.format(asked, 'Hz')} is not available)"
        note = asked_note(asked, got, lambda v: units.format(v, "Hz"), tol=1e-6)
        if note:
            self.tuning_notes[key] = note
        else:
            self.tuning_notes.pop(key, None)

    def _set_device(self, value):
        sink = self._need_radio()
        self.playing = False
        sink.set_device(value)
        self.reset_plots()
        self.message = sink.name if not sink.ready() else f"{sink.status()['control']}: {sink.name}" + (f" ({sink.note})" if sink.note else "")
        self.state_changed()

    def _set_antenna(self, value):
        self._need_radio().set_antenna(value)
        self.reset_plots() # a chain with another converter retunes it
        self.message = f"antenna {value}"
        self.state_changed()

    def _set_nfft(self, value):
        """The FFT size itself (`nfft_exp`: its exponent, as a view's slider gives it)"""
        self._set_nfft_exp(check_nfft(value).bit_length() - 1)

    def _set_nfft_exp(self, value):
        exp = int(value)
        lo, hi = ModelConfig.nfft_exp_min, ModelConfig.nfft_exp_max
        if not lo <= exp <= hi:
            raise ValueError(f"nfft exponent must be {lo}-{hi}")
        self.model.set_nfft(2**exp)
        self.reset_plots()

    def _set_overlap(self, value):
        self.model.set_overlap(value)
        self.reset_plots()

    def _set_sweep(self, value):
        self.model.set_sweep_time("auto" if str(value).strip().lower() == "auto" else parse_ms(value))
        self.reset_plots()

    def _set_show(self, value):
        self.time_show = max(parse_ms(value), 0.0) # a time with a unit (`0.1s`), or milliseconds

    def _set_samp(self, value):
        sink = self._need_file()
        self.playing = False
        sink.seek(int(value))
        self.source.reset()

    def _set_fmt(self, value):
        sink = self._need_file()
        if value not in FORMATS:
            raise ValueError(f"unknown format {value!r}")
        self.playing = False
        sink.set_fmt(value)
        sink.reset()
        self.reset_plots()

    def measured_fs(self) -> float:
        """The rate samples arrive at (a network stream), to 4 significant digits: a second's measurement jitters"""
        rate = self.sink.measured_rate()
        if not rate:
            raise ValueError("no measured rate: nothing has arrived yet, or this source does not measure one")
        return float(round(rate, 3 - int(math.floor(math.log10(rate)))))

    def _need_radio(self) -> SinkLive:
        """The sink, a radio's: raises otherwise"""
        sink = self.sink
        if not isinstance(sink, SinkLive):
            raise ValueError("the sink is a file, there is no radio")
        return sink

    HERE = "this machine" # what the view calls the machine pyspecan runs on (a browser's is the server)

    def radios(self) -> list[dict]:
        """Radios that can be picked, a server that is down does not get in the way"""
        sink = self.sink
        return sink.radios(self.HERE) if isinstance(sink, SinkLive) else []

    # --- recording a live radio --- #
    def record_path(self) -> pathlib.Path:
        """A new recording's path when none is given: pyspecan-<UTC time>-<center frequency>.sigmf in record_dir"""
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return self.record_dir / f"pyspecan-{stamp}-{int(self.sink.get_cf())}Hz.sigmf"

    def start_record(self, path=None) -> str:
        """Record every sample the radio delivers to `path` (default: record_path()), and play if stopped: reading is what
        records. A path whose extension names no format (.cfile, .cs16, .cu8...) is a SigMF recording"""
        with self.lock:
            sink = self._need_radio()
            path = pathlib.Path(path).expanduser() if path else self.record_path()
            written = sink.start_record(path, self.record_note or None)
            self.playing = True
            self.message = f"recording to {written}"
        self.log.info("recording to %s", written)
        self.state_changed()
        return written

    def _cmd_save_buffer(self, _cmd):
        self.save_buffer()

    def _set_record_note(self, value):
        self.record_note = str(value).strip()
        self.state_changed()

    def save_buffer(self, path=None) -> str:
        """Write the last `--keep` seconds shown to `path` (default: record_path()) as a SigMF recording, with the note. Returns the path"""
        with self.lock:
            if self.keeper is None:
                raise ValueError("nothing is being kept: start with --keep SECONDS")
            path = pathlib.Path(path).expanduser() if path else self.record_path()
            snapshot, note = self.keeper.snapshot(), self.record_note or None
        written = self.keeper.write(snapshot, path, note) # a long write holds nothing up
        with self.lock:
            self.message = f"saved the last {snapshot.seconds:.1f} s to {written}"
        self.log.info("%s", self.message)
        self.state_changed()
        return written

    def stop_record(self):
        with self.lock:
            sink = self._need_radio()
            rec = sink.recording()
            sink.stop_record()
            self.message = f"recorded {rec['seconds']:g} s to {rec['path']}" if rec else ""
        self.log.info("%s", self.message or "recording stopped")
        self.state_changed()

    def _need_file(self) -> SinkFile:
        """The sink, a file's: raises otherwise"""
        sink = self.sink
        if not isinstance(sink, SinkFile):
            raise ValueError("sink does not support seeking")
        return sink

    def set_path(self, value):
        """Open a file, views can restrict where files may come from"""
        sink = self._need_file()
        path = pathlib.Path(str(value)).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f"not a file: {path}")
        self.playing = False
        sink.set_path(path)
        self.reset_plots()
        self.message = sink.note # what was assumed about it (its format), else nothing
        self.log.info("opened %s", path)

