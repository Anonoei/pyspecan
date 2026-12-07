import atexit
import math
import time

import numpy as np
import pysdrlib
from pysdrlib import devices as _devices
from pysdrlib import err as _err
from pysdrlib import targets as _targets
from pysdrlib.options import parse_setting

from . import radio_options
from .options import add_device_args, request
from .radios import (
    PROBE_TIMEOUT,
    SERVERS_ENV,
    addresses,
    choose,
    discover,
    parse_servers,
    pick_remote,
    radio_antennas,
    radio_choices,
    remote_target,
)
from .sink import Sink

PROGRAM = "pyspecan" # what a pysdrlib server shows next to a radio this program holds
def args_live(sink):
    add_device_args(sink)
    sink.add_argument("--no-dc-block", action="store_true", help="keep the DC spike at the center (radios with a direct-conversion receiver, like the HackRF, have one): by default the average of each block is removed")
    sink.add_argument("--gain", default=None, metavar="GAIN", help="receive gain: auto (the highest that does not clip), a fraction of the radio's range (0-1) or decibels (30dB)")
    sink.add_argument("--option", action="append", default=[], metavar="KEY=VALUE", help="a radio control, repeatable: bandwidth=1.5M, ppm=-1.2, gain:LNA=20, gain_mode=auto, clock=external, bias_t=on, dc=off, set:<name>=value (`radio` in the console lists what the radio has)")
    sink.add_argument("--channel", type=int, default=0, metavar="N", help="the radio's receive channel to show, for a radio with several (a USRP B210 has two, 0 and 1): its controls and levels follow it")
    sink.add_argument("--pair", type=int, default=None, metavar="N", help="receive channel N together with --channel, at the same instants (a B210 has two): the Dual Gain and Cross Spectrum plots compare them, every other plot shows --channel")
    sink.add_argument("--claim", action="store_true", help="take control of a hosted remote radio that is free (tune it, start it), without it you only watch")
    sink.add_argument("--servers", default=None, help=f"known pysdrlib servers, comma separated (radiohost, host:5556, tcp://host:port): with no -d and no radio attached here the first usable one is picked, --list and the radio picker show theirs (default: ${SERVERS_ENV}, else $PYSDRLIB_SERVERS)")

class SinkLive(Sink):
    RADIO = True
    __slots__ = (
        "dev", "gain_frac", "claim", "remote", "hosted", "serial", "label", "init", "open_args", "target", "server", "stalls", "lag", "skipped", "retuned",
        "inverted", "channel", "pair", "_offset", "granted", "dc_block", "bias_t", "startup", "clip", "peak", "gain_db", "_cal", "_opts", "servers", "dropped", "hw_time", "recorder", "record_error", "_next_index", "_resumed", "_idle"
    )
    STALLS = 3        # reads without samples in a row before the radio is called lost
    RECORD_READ_S = 1.0 # [s] most samples read at once while recording (what is queued beyond waits for the next read)
    def __init__(self, model, **kwargs):
        self.dev: pysdrlib.Device = None # type: ignore
        want = request(kwargs) # what -d, --remote, --serial, --label, --init and --arg ask for
        device = want.target
        super().__init__(model, **kwargs)
        self.channel = int(kwargs.get("channel") or 0) # which of the radio's receive channels is shown
        pair = kwargs.get("pair")
        self.pair = None if pair in (None, "", "off") else int(pair) # a second channel received together with it (see `--pair`)
        if self.pair is not None and self.pair == self.channel:
            raise ValueError(f"--pair {self.pair} is the channel shown (--channel): pick the other")
        self._offset = None # (time, dB): the gain difference of a pair, as last asked of the radio
        self.gain_frac = None # overall receive gain, a fraction 0-1 of the device range
        self.serial, self.label, self.init, self.open_args = want.serial, want.label, want.init, want.open_args
        self.dc_block = not kwargs.get("no_dc_block", False) # the radio removes its DC offset from what it delivers (`Device.dc_correction`)
        self.startup = self._startup_options(kwargs) # [(key, value)] applied when a radio is opened (--gain, --option)
        self.clip = 0.0       # share of the last block's samples at full scale (pysdrlib's clip_fraction)
        self.peak = 0.0       # its largest I or Q, a fraction of full scale
        self.gain_db = None   # the radio's total gain at the last block
        self._opts = None     # (time, options) of the radio's controls: asked of the radio at most every OPTIONS_TTL s, and after a change
        self._cal = None      # what pysdrlib says of the levels at the antenna, until the tuning or a control changes it
        self.bias_t = False   # power on the antenna connector, as last set (a radio cannot be asked)
        self.claim = bool(kwargs.get("claim", False)) # remote: take control of a free hosted radio
        self.servers = parse_servers(kwargs.get("servers")) # known pysdrlib servers, looked at when no radio is attached here
        self.remote = False   # the device is on a pysdrlib server
        self.hosted = False   # ... and was already hosted there, so closing only detaches from it
        self.target = None    # what was asked for (-d), to reconnect to
        self.server = None    # address of the pysdrlib server in use, to list its radios
        self.stalls = 0       # reads in a row that got no samples
        self.lag = 0.0        # [s] how far behind the radio the last block was
        self.skipped = 0      # samples skipped to show the newest (queued while busy, or from before a retune)
        self.retuned = False  # the radio was tuned elsewhere and this sink followed
        self.inverted = False # the radio's spectrum comes mirrored (a converter with its LO above the signal): undone in next()
        self.granted = None   # what a server that chose the radio says it can do nearest to what was asked
        self.dropped = 0      # samples the radio lost (overflows), as pysdrlib reports them
        self.hw_time = None   # the radio's own clock at the last block's first sample, for radios that keep one
        self.recorder = None  # pysdrlib FileSink while recording
        self.record_error = "" # why the last recording stopped by itself
        self._idle = None     # what idle() gave up: "released" (a hosted radio's control) or "stopped" (a local radio's stream)
        self._resumed = False # playback just resumed: the next block's overflow happened while paused
        self._next_index = None # stream index after the last block shown, to tell whether the next one follows it
        self.set_device(device) # type: ignore

    def show(self, ind=2):
        print(" "*ind + self.name)

    def ready(self):
        return self.dev is not None

    def resume(self):
        """The radio kept streaming while playback was paused (no browser, or Stop) and overflowed: those samples were not
        wanted, so the counts say what was lost or skipped since playback resumed"""
        self.dropped = self.skipped = 0
        self._resumed = True # the first block read after it carries that overflow

    def idle(self) -> bool:
        """A hosted radio is released (it stops receiving, and another program can claim it); one attached here stops streaming
        and stays open"""
        if self.dev is None or self._idle or self.recorder is not None: # a recording needs the stream
            return False
        if self.remote:
            if not self.controlling:
                return False
            self.release_control()
            self._idle = "released"
        else:
            self.stop_rx()
            self._idle = "stopped"
        return True

    def wake(self):
        how, self._idle = self._idle, None
        if how == "released":
            self.claim_control() # Busy when another program took it: the radio is watched, not controlled
        elif how == "stopped":
            self.start_rx()

    @property
    def name(self) -> str:
        """What the radio is called: its id on a server (`b210-0`), else its driver's class (`HackRF`); not the proxy's class"""
        dev_id = getattr(self.dev, "id", None)
        return str(dev_id) if self.remote and dev_id else type(self.dev).__name__
    @property
    def id(self):
        return None

    @property
    def controlling(self) -> bool:
        """Can this program tune and start the device (always for a local one)"""
        return self.dev.is_controller if self.dev is not None else not self.remote

    def close(self):
        """Let go of the device. A radio a server already hosted is detached from, so it stays open there for others"""
        self.stop_record()
        dev, self.dev = self.dev, None # type: ignore
        if dev is None:
            return
        try:
            if self.remote and self.hosted:
                dev.detach() # gives up control, which stops what this program started
            else:
                if self.remote and not self.controlling: # one we opened, closing it takes its control back
                    dev.claim()
                if dev.state["rx"] and self.controlling:
                    dev.stop_rx()
                dev.close()
        except Exception as e: # the server may be gone, there is nothing left to release
            self.log.warning("closing the device: %s", e)

    def _connect_remote(self, target):
        """A radio on a pysdrlib server, from its pysdrlib Target"""
        address, device, serial = target.server, target.device, target.serial
        where = _targets.short(address)
        self.granted = None
        if self.init or self.open_args:
            raise ValueError("--init and --arg open a radio on this machine: not one on a server")
        if device is None:
            device = pick_remote(address, self.claim)
            if device is not None:
                print(f"using {device} on {where}", flush=True)
        who = {"program": PROGRAM}
        if device is None: # nothing hosted to use: the server chooses the radio to open, for what was asked
            try:
                dev = pysdrlib.open(_targets.format_target(address, None), **who, **self._wanted(),
                                    **({"label": self.label} if self.label else {}))
            except _err.NoDevice as e: # it chooses among the radios attached to it: with none attached, open the first type it has
                types = [r.driver for r in discover([address], local=False, raise_errors=True) if r.state == "openable"]
                if not types or e.reason != "none_attached": # attached radios that do not fit are an answer
                    raise
                dev = pysdrlib.open(_targets.format_target(address, types[0]), **who)
            self.granted = dev.granted
            print(f"using {dev.id} on {where}" + self._granted_note(), flush=True)
        else: # hosted (attach), a driver (open a new one), or driver@serial (one attached to it)
            dev = pysdrlib.open(_targets.format_target(address, device, serial), program=PROGRAM,
                                **({} if serial else {"claim": self.claim}))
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

    def _open_local(self, name: str | None):
        """An opened radio attached to this machine: a driver by name, or the first one found"""
        if name in (None, "", "auto"):
            found = pysdrlib.find()
            if not found:
                raise _err.NoDevice("no radios found on this machine, name a driver with -d, or a server with -d radiohost/ (--list shows what there is)")
            info = found[0]
            print(f"using {info.label}" + (f" ({len(found) - 1} more, see --list)" if len(found) > 1 else ""), flush=True)
            return info.open()
        if self.label or self.init or self.open_args: # chosen by label, or opened with arguments of its own
            return _devices.open_here(None if name in (None, "", "auto") else name, self.serial, label=self.label,
                                      init=self.init, open_args=self.open_args)
        return pysdrlib.open(name, serial=self.serial) if self.serial else pysdrlib.open(name)

    def set_device(self, name: str):
        self.log.debug("set_device(%s)", name)
        self._opts = self._cal = None
        self.close()
        self.remote = self.hosted = False
        self.target = name
        self.stalls = self.skipped = self.dropped = 0
        self.lag = 0.0
        self._next_index = self.hw_time = None
        if name in (None, "", "auto") and self.servers and not pysdrlib.find():
            name = self._pick_server()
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

    def _open_and_start(self, name):
        target = remote_target(name)
        if target is not None:
            self.server = target.server
            self.dev = self._connect_remote(target)
            self._check_channels()
            self.dev.dc_correction = self.dc_block
            if self.controlling:
                if self.asked["cf"]: # only what was asked for, a hosted radio keeps its gain
                    self.dev.set_rx_freq(self._cf, channel=self.channel)
                if self.asked["Fs"]:
                    self.dev.set_rx_sample_rate(self._Fs, channel=self.channel)
            self._adopt_tuning()
            self.gain_frac = self.dev.get_rx_gain(channel=self.channel)
            self._read_inverted()
            if self.controlling:
                self._apply_startup()
            if self.controlling and not self.dev.state["rx"]:
                self.dev.start_rx(channels=self._streamed())
            elif not self.controlling:
                self.log.warning("watching %s: it is controlled elsewhere (or nobody), use --claim to take it", name)
            return
        self.dev = self._open_local(name)
        self._check_channels()
        self.dev.dc_correction = self.dc_block
        cf = None if not self.asked["cf"] else self._cf
        Fs = None if not self.asked["Fs"] else self._Fs
        self.dev.set_rx_freq(cf, channel=self.channel)
        self.dev.set_rx_sample_rate(Fs, channel=self.channel)
        self._adopt_tuning()
        self._read_inverted()
        self.gain_frac = self.dev.set_rx_gain(None, channel=self.channel) # the device's defaults
        self._apply_startup()
        self.dev.start_rx(channels=self._streamed())

    @staticmethod
    def _startup_options(kwargs) -> list[tuple[str, object]]:
        """What --gain and --option ask for, as [(key, value)]. Raises ValueError saying which is wrong"""
        found = [("gain", kwargs["gain"])] if kwargs.get("gain") is not None else []
        for item in kwargs.get("option") or ():
            try:
                found.append(parse_setting(item))
            except ValueError as e:
                raise ValueError(f"--option: {e}") from None
        return found

    def _apply_startup(self):
        """Give a radio that was just opened what --gain and --option say (it refuses what it cannot do: that stops the start)"""
        for key, value in self.startup:
            try:
                radio_options.apply(self, key, value)
            except Exception as e:
                raise ValueError(f"{key}={value}: {e}") from None
        if self.startup:
            self._adopt_tuning()

    OFFSET_TTL = 2.0 # [s] the gain difference of a pair is asked of the radio at most this often (when its blocks do not say)

    def _gain_offset(self, a, b):
        """dB by which the first channel's gain exceeds the second's: from the blocks' own, else from the radio's gains"""
        if a is not None and b is not None:
            return float(a - b)
        now = time.monotonic()
        if self._offset is None or now - self._offset[0] > self.OFFSET_TTL:
            try:
                got = float(self.dev.get_rx_gain_db(channel=self.channel) - self.dev.get_rx_gain_db(channel=self.pair))
            except Exception: # a radio that cannot say has no difference to put on the levels
                got = None
            self._offset = (now, got)
        return self._offset[1]

    def _streamed(self) -> tuple:
        """The receive channels the stream carries: the one shown, and its pair"""
        return (self.channel,) if self.pair is None else (self.channel, self.pair)

    def _need_control(self):
        if not self.controlling:
            raise ValueError("this radio is controlled elsewhere, claim it to tune it (--claim, or the Claim control, when it is free)")

    def _set_fs(self, fs):
        self._need_control()
        return self.dev.set_rx_sample_rate(fs, channel=self.channel, flush=True)
    def _set_cf(self, cf):
        self._need_control()
        got = self.dev.set_rx_freq(cf, channel=self.channel, flush=True)
        self._read_inverted() # the chain that applies can depend on where it is tuned
        return got

    def next(self, count: int):
        """Read one block: the newest `count` samples at the radio's current settings (pysdrlib's read(latest=True)
        skips what queued up while this program was busy, and what came before a retune). While recording, everything
        queued is read (and written) instead, and the display shows the newest `count` of it"""
        fs = float(self._Fs)
        timeout = max(2.0, 4*count/fs)
        for attempt in range(4):
            recording = self.recorder is not None
            n = max(count, min(self.dev.wait_available(0, channel=self.channel), int(self.RECORD_READ_S * fs))) if recording else count
            try:
                if self.pair is None:
                    x, meta = self.dev.read(n, timeout=timeout, meta=True, latest=not recording, channel=self.channel)
                    xb = meta_b = None
                else:
                    both, metas = self.dev.read(n, timeout=timeout, meta=True, latest=not recording, channel=self._streamed())
                    (x, xb), (meta, meta_b) = both, metas
            except _err.Lost as e: # unplugged, failing, or its server is gone
                if recording and e.samples is not None and len(e.samples): # what came before the end is recorded too
                    self._record(e.samples.conj() if self.inverted else e.samples, e.meta)
                raise ConnectionError(f"the radio is gone: {e} (use reconnect)") from None
            except _err.Timeout:
                self.stalls += 1
                self.log.warning("no samples from the device")
                if self.stalls >= self.STALLS:
                    raise ConnectionError("the radio stopped delivering samples (use reconnect)") from None
                return False
            except _err.NotStreaming:
                if self.controlling:
                    raise
                raise RuntimeError("this radio is not receiving and you are only watching it, claim it to start it (--claim, or the Claim control)") from None
            self.stalls = 0
            self.dropped += meta.dropped
            self.skipped += meta.discarded
            if self._resumed:
                self._resumed = False
                self.dropped = self.skipped = 0
            if self.inverted:
                if xb is not None:
                    xb = xb.conj()
                x = x.conj() # conjugating the IQ mirrors the spectrum back (a recording is stored the right way round)
            if recording:
                self._record(x, meta)
            if meta.freq != self._cf or meta.rate != self._Fs:
                if not self.controlling: # somebody else tuned it: follow
                    self._follow(meta.freq, meta.rate)
                    fs = float(self._Fs)
                elif recording and attempt < 3: # read whole, so from before our own retune: recorded, not shown
                    continue
            self.lag = max(0.0, time.monotonic() - meta.time - n/fs) if meta.time else 0.0
            shown = n - count # the newest `count` are shown
            x = x[shown:]
            if xb is not None:
                xb = xb[shown:]
                self.gain_offset_b = self._gain_offset(meta.gain_db, meta_b.gain_db)
            else:
                self.gain_offset_b = None
            floats = x.view(np.float32) # I and Q alike: the largest of either, with no temporary arrays
            self.peak = float(max(floats.max(), -floats.min())) if len(x) else 0.0
            self.clip = pysdrlib.clip_fraction(x) if self.peak >= self.CLIP_LEVEL else 0.0 # nothing can clip under it
            self.gain_db = meta.gain_db
            # the stream index counts lost samples too: a block follows the last one shown when it starts where that
            # ended (meta.next_index), with nothing lost inside it
            start = meta.index_at(shown)
            self.contiguous = start == self._next_index and not any(at > shown for at, _ in meta.gaps)
            self._next_index = meta.next_index
            self.hw_time = meta.hw_time
            self.block_index = start
            self.block_time = None if meta.wall_time is None else meta.wall_time + shown / fs
            self.deliver(x, xb)
            return True
        return True

    # --- recording --- #
    def start_record(self, path, note: str | None = None) -> str:
        """Write every sample received from now on to `path`: a SigMF recording (format cf32) unless its extension names
        a format (.cfile, .cs16, .cu8...). `note` is what the recording says it is. Returns the path of the samples"""
        from pysdrlib import FileSink, Formats
        if self.recorder is not None:
            raise ValueError(f"already recording to {self.recorder.path}")
        path = str(path)
        sigmf = Formats.from_extension(path) is None # no format in its name: SigMF says what it is
        sink = FileSink(path, sigmf=sigmf, scale=True, clip=True, rate=self._Fs, freq=self._cf,
                        hw=self.dev.id or self.name, description=note)
        sink.open()
        self.recorder, self.record_error = sink, ""
        self._next_index = None # what was queued is read whole: the display starts over
        return str(sink.path)

    def stop_record(self):
        """Close the recording (its SigMF metadata is written)"""
        rec, self.recorder = self.recorder, None
        if rec is not None:
            rec.close()

    def _record(self, x, meta):
        try:
            self.recorder.write(x, meta=meta)
        except Exception as e: # a full disk must not stop the display: the recording ends, and says why
            self.record_error = f"recording stopped: {type(e).__name__}: {e}"
            self.log.error(self.record_error)
            try:
                self.stop_record()
            except Exception:
                self.recorder = None

    def recording(self) -> dict | None:
        """{path, seconds} of the recording in progress, None when not recording"""
        rec = self.recorder
        if rec is None:
            return None
        return {"path": str(rec.path), "seconds": round(rec.count / float(self._Fs), 3)}

    # --- sweeping --- #
    def sweep(self, freqs, count: int, offset: float = 0.0):
        """Tune to each of `freqs` in turn and take `count` samples there, each received after the retune settled:
        [(frequency, samples)], mirrored and DC offset corrected as blocks are. offset: pysdrlib's, the radio's DC spike lands
        that far off the middle. The radio is tuned back after"""
        self._need_control()
        if self.recorder is not None:
            raise ValueError("not while recording: a sweep retunes the radio")
        out = []
        timeout = max(2.0, 4*count/float(self._Fs))
        try:
            for freq, x, meta in self.dev.sweep(list(freqs), count=int(count), timeout=timeout, meta=True, on_drop="retry", offset=offset, channel=self.channel):
                if self.dev.get_rx_inverted(self.channel): # the chain in use can depend on where it is tuned
                    x = x.conj()
                self.dropped += meta.dropped
                out.append((float(freq), x))
        finally:
            self.dev.set_rx_freq(self._cf, channel=self.channel, flush=True)
            self._next_index = None # the blocks after it are not those before
        return out

    def _follow(self, freq, rate):
        """A radio controlled elsewhere changed: show what it is now"""
        self.adopt(fs=rate, cf=freq)
        self._read_inverted()
        self.retuned = True

    def take_retuned(self) -> bool:
        """Did the radio change under this sink since last asked (the plots then start over)"""
        r, self.retuned = self.retuned, False
        return r

    CLIP_LEVEL = 0.98 # pysdrlib.clip_fraction's default: a sample at or over it is clipped
    CLIP_WARN = 1e-4 # share of samples at full scale that is called clipping (pysdrlib's find_gain allows the same)

    def overload(self) -> str | None:
        """Why the input is too strong (None: it is not): samples at full scale, or more than the unit should be given"""
        if self.clip > self.CLIP_WARN:
            return f"input clipping: {self.clip * 100:.2g}% of the samples are at full scale, lower the gain"
        if self.peak > 0:
            if self._cal is None:
                self._cal = self.level_calibration() or {}
            top, offset = self._cal.get("max_input_dbm"), self._cal.get("offset")
            if top is not None and offset is not None:
                dbm = 20 * math.log10(self.peak) + offset
                if dbm > top:
                    return f"input about {dbm:.0f} dBm, above the {top:g} dBm this unit should be given"
        return None

    def _read_inverted(self):
        """Does the radio's spectrum come mirrored (an LNB or converter with its LO above the signal, see pysdrlib's `Chain`)"""
        self._cal = None # the tuning or a chain changed: the level offset may have
        self.inverted = bool(self.dev.get_rx_inverted(self.channel))

    # --- antennas --- #
    def antennas(self) -> list[dict]:
        """The receive antenna ports the radio has: [{port, antenna, label, selected, inverted}]. `antenna` says what is fitted
        on the port when the operator described it (pysdrlib server --frontends), [] when the radio has just the one"""
        return radio_antennas(self.dev, self.channel)
    # --- channels --- #
    def channels(self) -> int:
        """How many receive channels the radio has"""
        try:
            return int(self.dev.caps.channels.get("rx") or 1)
        except Exception:
            return 1
    def _restream(self, channel: int, pair):
        """Carry `channel` and `pair` from now on: a stream that is running is restarted with them. The radio refusing them leaves
        what was there before (and its stream) as it was"""
        old = (self.channel, self.pair)
        running = bool(self.dev.state["rx"])
        self.channel, self.pair = channel, pair
        try:
            if running:
                self.dev.stop_rx()
                self.dev.start_rx(channels=self._streamed())
        except Exception:
            self.channel, self.pair = old
            if running:
                try:
                    self.dev.start_rx(channels=self._streamed())
                except Exception as e: # nothing more can be done: reading says so
                    self.log.warning("the stream could not be started again: %s", e)
            raise

    def set_channel(self, channel: int):
        """Show another receive channel: the radio streams it from now on, and every control and level is that channel's"""
        self._valid_channel(channel)
        self._need_control()
        self._restream(int(channel), None if self.pair == int(channel) else self.pair)
        self._adopt_tuning()
        self.gain_frac = self.dev.get_rx_gain(channel=self.channel)
        self._read_inverted()
        self._opts = None
        self._next_index = None
        return self.channel
    def set_pair(self, channel):
        """Receive another channel together with the one shown (None, "" or "off": only the one shown), at the same instants"""
        off = channel in (None, "", "off")
        if not off:
            self._valid_channel(channel)
        if not off and int(channel) == self.channel:
            raise ValueError(f"channel {channel} is the one shown: pick the other")
        self._need_control()
        self._restream(self.channel, None if off else int(channel))
        self._next_index = None
        self._opts = None
        self._samples_b = None
        return self.pair
    def get_antenna(self):
        return self._call_dev("get_rx_antenna")
    def set_antenna(self, port):
        """Select the receive antenna port. A chain with another converter retunes the radio over the air"""
        self._need_control()
        self.log.debug("set_rx_antenna(%s)", port)
        self.dev.set_rx_antenna(port, channel=self.channel)
        self.adopt(cf=self.dev.get_rx_freq(self.channel))
        self._read_inverted()
    def _call_dev(self, name):
        try:
            return getattr(self.dev, name)(channel=self.channel)
        except Exception:
            return None

    # --- who controls the radio --- #
    def claim_control(self):
        """Take control of a hosted radio that is free: tune it, start it"""
        if not self.remote:
            raise ValueError("a radio attached here is always yours")
        if self.controlling:
            return
        self.dev.claim() # pysdrlib raises Busy when somebody has it
        self.dev.refresh()
        if not self.dev.state["rx"]:
            self.dev.start_rx(channels=self._streamed())
        self._sync()
    def release_control(self):
        """Give the radio up (it stops receiving), and keep watching"""
        if not self.remote or not self.controlling:
            raise ValueError("you are not controlling a hosted radio")
        self.dev.release()
        self.dev.refresh()

    def _sync(self):
        self._adopt_tuning()
        self.gain_frac = self.dev.get_rx_gain(channel=self.channel)
        self._read_inverted()
        self.retuned = True

    def reconnect(self):
        """Connect again to what was asked for at the start or last chosen (a server that went away and came back)"""
        self.set_device(self.target)

    def status(self) -> dict:
        """What the views show about the radio"""
        control = "local" if not self.remote else ("controlling" if self.controlling else "watching")
        return {
            "control": control, "device": self.name, "server": self.server, "id": self.dev.id if self.dev is not None else None,
            **self.live_status(),
            "can_claim": self.remote and not self.controlling, "inverted": self.inverted,
            "antennas": self.antennas(), "antenna": self.get_antenna(), "options": self.options(),
        }

    def live_status(self) -> dict:
        """What changes block to block: how far behind, samples lost (by the radio) and skipped (to show the newest), the radio's
        clock at the last block (radios that keep one), the recording"""
        return {"lag": round(self.lag, 3), "skipped": self.skipped, "dropped": self.dropped, "hw_time": self.hw_time,
                "clip": round(self.clip, 6), "peak_dbfs": None if self.peak <= 0 else round(20 * math.log10(self.peak), 1),
                "channel": self.channel, "gain_db": self.gain_db, "overload": self.overload(), "idle": bool(self._idle),
                "recording": self.recording(), "record_error": self.record_error}

    def radios(self) -> list[dict]:
        """Radios that can be chosen: [{label, target}], those attached here and the server's"""
        return radio_choices(addresses(self.server, self.servers))

    OPTIONS_TTL = 2.0 # [s] a radio on a server answers each control with a round trip: asked again only when this old

    def options(self) -> list[dict]:
        """The radio's controls for a view (`radio_options.options`), as of at most OPTIONS_TTL s ago, or since the last change made here"""
        now = time.monotonic()
        if self._opts is None or now - self._opts[0] > self.OPTIONS_TTL:
            self._opts = (now, [o.json() for o in radio_options.options(self)])
        return self._opts[1]

    def set_option(self, key: str, value):
        """Set one of the radio's controls (`radio_options`): returns what the radio chose. A change of tuning follows it"""
        try:
            got = radio_options.apply(self, key, value)
        finally:
            self._opts = self._cal = self._offset = None
        self._adopt_tuning() # a reference error or clock moves what it is tuned to
        return got

    def get_rx(self):
        return self.gain_frac

    # --- device-specific gain stages, decibels, named as the device declares them --- #
    def rx_stages(self):
        """{stage name: GainStage(min, max, step, default)}"""
        return self.dev.rx_gain_stages(self.channel)
    def get_rx_stage(self, name):
        return self.dev.get_rx_gain_db(name, channel=self.channel)

    def start_rx(self):
        self.log.debug("start_rx()")
        self.dev.start_rx(channels=self._streamed())
    def stop_rx(self):
        self.log.debug("stop_rx()")
        self.dev.stop_rx()


# --- antennas --- #
