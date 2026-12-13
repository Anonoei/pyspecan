"""Opening a radio: `SinkLive`'s mixin for finding one (attached here, or on a pysdrlib server), connecting to it, applying what
the command line asks (`--gain`, `--option`, `--lo-offset`) and taking or giving up its control. It uses what `SinkLive` holds
(`dev`, `remote`, `claim`, `servers`, ...); nothing here is used on its own."""
import atexit
from typing import TYPE_CHECKING, Any, cast

import pysdrlib
from pysdrlib import devices as _devices
from pysdrlib import err as _err
from pysdrlib import targets as _targets
from pysdrlib.options import parse_setting

from . import radio_options
from .radios import PROBE_TIMEOUT, choose, discover, pick_remote, remote_target

if TYPE_CHECKING:
    from pysdrlib.remote.client import RemoteDevice

PROGRAM = "pyspecan" # what a pysdrlib server shows next to a radio this program holds


class OpenRadio:
    __slots__ = ()
    if TYPE_CHECKING: # what SinkLive (and Sink) hold, which this uses
        def __getattr__(self, name: str) -> Any: ...
    @property
    def _remote_dev(self) -> "RemoteDevice":
        """The device, one on a pysdrlib server (`remote`): what pysdrlib.open gives for a server's target"""
        return cast("RemoteDevice", self.dev)

    def _connect_remote(self, target) -> "RemoteDevice":
        """A radio on a pysdrlib server, from its pysdrlib Target"""
        address, device = target.server, target.device
        serial = target.serial if target.serial is not None else self.serial
        where = _targets.short(address)
        self.granted = None
        if self.init or self.open_args:
            raise ValueError("--init and --arg open a radio on this machine: not one on a server")
        if device is None:
            device = pick_remote(address, self.claim)
            if device is not None:
                print(f"using {device} on {where}", flush=True)
        if device is None: # nothing hosted to use: the server chooses the radio to open, for what was asked
            try:
                dev = pysdrlib.open(_targets.format_target(address, None), program=PROGRAM, label=self.label or None,
                                    **self._wanted())
            except _err.NoDevice as e: # it chooses among the radios attached to it: with none attached, open the first type it has
                types = [r.driver for r in discover([address], local=False, raise_errors=True) if r.state == "openable"]
                if not types or e.reason != "none_attached": # attached radios that do not fit are an answer
                    raise
                dev = pysdrlib.open(_targets.format_target(address, types[0]), program=PROGRAM)
            dev = cast("RemoteDevice", dev) # a server's target
            self.granted = dev.granted
            print(f"using {dev.id} on {where}" + self._granted_note(), flush=True)
        else: # hosted (attach), a driver (open a new one), or driver@serial (one attached to it)
            dev = cast("RemoteDevice", pysdrlib.open(_targets.format_target(address, device, serial), program=PROGRAM,
                                                     **({} if serial else {"claim": self.claim})))
        self.remote = True
        # attaching to a hosted id gives the device with that id, naming a driver opens a new one (hackrf-N) that is ours to close
        self.hosted = dev.id == device and not serial
        atexit.register(self.close)
        return dev

    def _granted_note(self) -> str:
        g = self.granted or {}
        bits = []
        if g.get("antenna"):
            bits.append(f"antenna {g['antenna']}")
        if g.get("inverted"):
            bits.append("spectrum mirrored, corrected")
        return f" ({', '.join(bits)})" if bits else ""

    def _wanted(self) -> dict:
        """The need/want a server picks a radio by: what was asked for is a need, the defaults only a wish"""
        need = {}
        if self.asked["cf"]:
            need["freq"] = self._cf
        if self.asked["Fs"]:
            need["rate"] = self._Fs
        return {"need": need, "want": {"freq": self._cf, "rate": self._Fs}}

    def _pick_server(self) -> str:
        """No radio attached here: the first known server with one to use, as a -d target. Servers that do not
        answer, or have nothing usable (every radio controlled, with --claim), are skipped"""
        errors = []
        found = discover(self.servers, local=False, timeout=PROBE_TIMEOUT, errors=errors)
        down = dict(errors)
        tried = []
        for address in self.servers:
            if address in down:
                tried.append(f"{_targets.short(address)} ({down[address]})")
                continue
            try:
                device = choose([r for r in found if r.server == address], address, self.claim)
            except Exception as e: # busy, or hosting nothing it can open
                self.log.warning("skipping %s: %s", address, e)
                tried.append(f"{_targets.short(address)} ({e})")
                continue
            return _targets.format_target(address, device)
        raise _err.NoDevice("no radios found on this machine, and none to use on the known servers: " + "; ".join(tried)
                            + " (--list shows what there is)")

    def _find(self) -> list:
        """The radios attached to this machine, none with --no-local"""
        return pysdrlib.find() if self.local else []

    def _open_local(self, name: str | None):
        """An opened radio attached to this machine: a driver by name, or the first one found"""
        if name in (None, "", "auto"):
            found = self._find()
            if not found:
                raise _err.NoDevice("no radios found on this machine, name a driver with -d, or a server with -d radiohost/ (--list shows what there is)")
            info = found[0]
            print(f"using {info.label}" + (f" ({len(found) - 1} more, see --list)" if len(found) > 1 else ""), flush=True)
            return info.open()
        if self.label or self.init or self.open_args: # chosen by label, or opened with arguments of its own
            return _devices.open_here(None if name in (None, "", "auto") else name, self.serial, label=self.label,
                                      init=self.init, open_args=self.open_args)
        return pysdrlib.open(name, serial=self.serial) if self.serial else pysdrlib.open(name)

    def set_device(self, name: str | None):
        self.log.debug("set_device(%s)", name)
        self._opts = self._cal = self._reach = None
        self.note = ""
        self.close()
        self.aside = None
        self.swept_cals = {}
        self.remote = self.hosted = False
        self.antenna_auto = True # another radio picks its own port until one is chosen
        self._bandwidth = None   # the filter as set here (None: the radio's choice), see front_end
        self.target = name
        self.stalls = self.skipped = self.dropped = 0
        self.lag = self.clip = self.peak = 0.0
        self._next_index = self.hw_time = self.gain_frac = self.gain_db = self._idle = None
        self.forget_gain()
        self._headroom = None # a control of the radio left
        self._notes.clear()
        if name == "none":
            return
        try:
            if name in (None, "", "auto") and not self._find():
                if self.servers:
                    name = self._pick_server()
                elif self._starting:
                    self._open_local(name) # raises, saying what to do
        except _err.NoDevice as e:
            if not self._starting:
                raise
            self.note = str(e) # nothing to open is not a failed start: the view lists what there is, as it appears
            print(f"{e}\nstarting without a radio", flush=True)
            return
        try:
            self._open_and_start(name)
        except BaseException: # a radio that refused what it was given is not left open, not streaming, as the one in use
            self.close()
            raise

    def _adopt_tuning(self):
        """Take the radio's rate and frequency on the channel shown as the sink's"""
        self.adopt(fs=self.dev.get_rx_sample_rate(self.channel), cf=self.dev.get_rx_freq(self.channel))

    def _valid_channel(self, n, what: str = "channel"):
        count = self.channels()
        if not 0 <= int(n) < count:
            raise ValueError(f"{what} {n}: the radio has receive channels 0-{count - 1}")

    def _check_channels(self):
        """--channel and --pair name receive channels the radio has, two different ones"""
        self._valid_channel(self.channel, "--channel")
        if self.pair is not None:
            self._valid_channel(self.pair, "--pair")

    def _tune_asked(self) -> bool:
        """Tune to the frequency asked for. A radio opened at the start that can't reach --cf is an error; one chosen later
        (the frequency was the last radio's) is left where it is, and `note` says so: False"""
        try:
            self.dev.set_rx_freq(self._cf, channel=self.channel)
        except _err.InvalidValue as e:
            if self._starting:
                raise ValueError(f"--cf: {e}") from None
            self.note = f"{self.name} keeps its own center frequency: {e}"
            self.log.warning(self.note)
            return False
        return True

    def _open_and_start(self, name):
        target = remote_target(name)
        if target is not None:
            self.server = target.server
            self.dev = self._connect_remote(target)
            self._check_channels()
            self._corrections()
            if self.controlling:
                if self.asked["cf"]: # only what was asked for, a hosted radio keeps its gain
                    self._tune_asked()
                if self.asked["Fs"]:
                    self.dev.set_rx_sample_rate(self._Fs, channel=self.channel)
            self._adopt_tuning()
            self._listen(self.dev)
            self.gain_frac = self.dev.get_rx_gain(channel=self.channel)
            if self.controlling:
                self._apply_startup()
            if self.controlling and not self.claim: # opened here (a driver, a serial): set up as asked, then watched like a hosted one
                self.release_control()
                print(f"watching {self.name}: claim it to start it (--claim, or the Claim control)", flush=True)
            elif self.controlling and not self.dev.state["rx"]:
                self.dev.start_rx(channels=self._streamed())
            elif not self.controlling:
                self.log.warning("watching %s: it is controlled elsewhere (or nobody), use --claim to take it", name)
            return
        self.dev = self._open_local(name)
        self._check_channels()
        self._corrections()
        Fs = None if not self.asked["Fs"] else self._Fs
        if not (self.asked["cf"] and self._tune_asked()):
            self.dev.set_rx_freq(None, channel=self.channel) # the device's default
        self.dev.set_rx_sample_rate(Fs, channel=self.channel)
        self._adopt_tuning()
        self.gain_frac = self.dev.set_rx_gain(None, channel=self.channel) # the device's defaults
        self._apply_startup()
        self._listen(self.dev)
        if self.device_b:
            self._start_group()
        else:
            self.dev.start_rx(channels=self._streamed())

    def _corrections(self):
        """What pysdrlib's read does to the samples here: remove the DC offset (unless --no-dc-block), and conjugate a
        mirrored spectrum (a converter with its LO above the signal) so it reads the right way round, in the plots and in
        recordings, which say it was put right. On a server's radio both are done on this machine"""
        self.dev.dc_correction = self.dc_block
        self.dev.spectrum_inversion = True

    @staticmethod
    def _startup_options(kwargs) -> list[tuple[str, object]]:
        """What --lo-offset, --gain and --option ask for, as [(key, value)]. Raises ValueError saying which is wrong"""
        found = [("lo_offset", kwargs["lo_offset"])] if kwargs.get("lo_offset") is not None else [] # first: gain auto searches with it
        if kwargs.get("gain") is not None:
            found.append(("gain", kwargs["gain"]))
        for item in kwargs.get("option") or ():
            try:
                found.append(parse_setting(item))
            except ValueError as e:
                raise ValueError(f"--option: {e}") from None
        return found

    def _apply_startup(self):
        """Give a radio that was just opened what --lo-offset, --gain and --option say (it refuses what it cannot do: that stops the start)"""
        for key, value in self.startup:
            try:
                radio_options.apply(self, key, value)
            except Exception as e:
                raise ValueError(f"{key}={value}: {e}") from None
        if self.startup:
            self._adopt_tuning()

    # --- who controls the radio --- #
    def claim_control(self):
        """Take control of a hosted radio that is free: tune it, start it"""
        self._need_device()
        if not self.remote:
            raise ValueError("a radio attached here is always yours")
        if self.controlling:
            return
        self._remote_dev.claim() # pysdrlib raises Busy when somebody has it
        self._remote_dev.refresh()
        if not self.dev.state["rx"]:
            self.dev.start_rx(channels=self._streamed())
        self._sync()
    def release_control(self):
        """Give the radio up (it stops receiving), and keep watching"""
        self._need_device()
        if not self.remote or not self.controlling:
            raise ValueError("you are not controlling a hosted radio")
        self._remote_dev.release()
        self._remote_dev.refresh()

    def _sync(self):
        self._adopt_tuning()
        self.gain_frac = self.dev.get_rx_gain(channel=self.channel)
        self._cal = None
        self.retuned = True

    def reconnect(self):
        """Connect again to what was asked for at the start or last chosen (a server that went away and came back)"""
        self.set_device(self.target)
