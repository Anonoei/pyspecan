"""What a view asks a controller to do: commands (start, stop, record...), settings of the model and the sink"""
import datetime as dt
import math
import pathlib

from ..model.base import ModelConfig
from ..model.sink.file import FORMATS
from ..obj import Frequency
from ..plots import GLOBAL_SETTINGS


class CommandMixin:
    """Commands and settings of a Controller, one place for what each does and which values it takes"""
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

