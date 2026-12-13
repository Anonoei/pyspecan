import atexit
import dataclasses
import time
from collections import deque
from typing import TYPE_CHECKING, cast

import numpy as np
import pysdrlib
from pysdrlib import err as _err
from pysdrlib import options as _options
from pysdrlib.base.gain import CLIP_LEVEL

from .live_capture import RadioCapture
from .live_group import GroupEvents
from .live_open import OpenRadio
from .live_status import RadioStatus
from .radios import SERVERS_ENV, browse, parse_servers
from .sink import Sink

if TYPE_CHECKING:
    from pysdrlib import FileSink
    from pysdrlib.remote.client import RemoteDevice

DEVICE_HELP = ("radio to use, as --list shows: a driver (uhd, hackrf@<serial>), 'auto' or nothing for the first one found, or "
               "one on a pysdrlib server: radiohost/ (it picks), radiohost/hackrf-0 (one it hosts), radiohost/hackrf (open a "
               "new one), radiohost:5556/hackrf@<serial> (one attached to it); tcp://host:port works too; 'none' opens nothing, "
               "to choose one in the view later")

def args_live(sink):
    # -d/--device, --remote, --serial, --label, --init and --arg: pysdrlib's, read back by `options.request`
    _options.add_device_args(sink, ("-d", "--device"), help=DEVICE_HELP)
    sink.add_argument("--no-dc-block", action="store_true", help="keep the DC spike at the center (radios with a direct-conversion receiver, like the HackRF, have one): by default pysdrlib's DC correction, a running mean, is applied")
    sink.add_argument("--lo-offset", default=None, metavar="HZ", help="keep the radio's LO this far below the center frequency (--lo-offset=-1.5M: above), so its leakage and DC spike are off the center, or out of the band beyond half the sample rate: the radio runs faster and pysdrlib's DDC brings the stream back (a radio with that DDC). The `lo_offset` control changes it")
    sink.add_argument("--gain", default=None, metavar="GAIN", help="receive gain: auto (the least with about the best SNR), auto-clip (the highest that does not clip), a fraction of the radio's range (0-1) or decibels (30dB)")
    sink.add_argument("--option", action="append", default=[], metavar="KEY=VALUE", help="a radio control, repeatable: bandwidth=1.5M, ppm=-1.2, gain:LNA=20, gain_mode=agc, clock=external, antenna=RX2, set:bias_t=on, dc=off, spectrum_inversion=off, set:<name>=value (`radio` in the console lists what the radio has)")
    sink.add_argument("--gapless", action="store_true", help="process every sample the radio delivers instead of showing the newest block: a tick reads what queued up (up to half a second), so no frame is skipped while the computer keeps up, and a loss is counted (Persistence's Gaps readout and the POI claim need it). If it can't keep up the backlog shows as lag, and the radio's own overflows as lost samples")
    sink.add_argument("--allow-tx", action="store_true", help="let a plot transmit (the Network plot's stimulus): off unless given. Transmitting is yours to allow: cable the transmitter to the receiver or a load, set the transmit gain, and stay within what you are licensed for")
    sink.add_argument("--channel", type=int, default=0, metavar="N", help="the radio's receive channel to show, for a radio with several (a USRP B210 has two, 0 and 1): its controls and levels follow it")
    sink.add_argument("--pair", type=int, default=None, metavar="N", help="receive channel N together with --channel, at the same instants (a B210 has two): the Dual Gain and Cross Spectrum plots compare them, every other plot shows --channel")
    sink.add_argument("--device-b", default=None, metavar="NAME", help="a second radio received together with -d, started at one instant of a clock they share (pysdrlib's RxGroup: a shared 10 MHz reference and PPS, or two simulated radios on one air): the Cross Spectrum and Phase Noise cross method compare them. It follows the first one's frequency and sample rate; every other plot shows the first")
    sink.add_argument("--serial-b", default=None, metavar="SERIAL", help="the serial of --device-b, when there are several of its kind")
    sink.add_argument("--group-clock", default=None, metavar="SOURCE", help="the clock source both radios of --device-b are set to (external: a shared reference); left as it is by default")
    sink.add_argument("--group-hardware", action="store_true", help="let --device-b start real radios together (pysdrlib's group refuses hardware otherwise): their clocks must be shared (reference and PPS) or the start fails")
    sink.add_argument("--browse", action="store_true", help="listen for pysdrlib servers announcing themselves on the network (needs pysdrlib[remote], zeroconf) and keep the radio list's servers current as they come and go: nothing asks the network again and again. Also lists the ones given with --servers")
    sink.add_argument("--claim", action="store_true", help="take control of a radio on a server (tune it, start it): of a hosted one that is free, and keep one opened through it; without it you only watch")
    sink.add_argument("--no-local", action="store_true", help="don't look for radios attached to this machine (USB discovery): --list, the radio picker and a start with no -d have the servers' only; -d naming one still opens it")
    sink.add_argument("--servers", default=None, help=f"known pysdrlib servers, comma separated (radiohost, host:5556, tcp://host:port): with no -d and no radio attached here the first usable one is picked, --list and the radio picker show theirs (default: ${SERVERS_ENV}, else $PYSDRLIB_SERVERS)")

class SinkLive(OpenRadio, RadioCapture, RadioStatus, GroupEvents, Sink):
    RADIO = True
    __slots__ = (
        "dev", "gain_frac", "claim", "remote", "hosted", "serial", "label", "init", "open_args", "target", "server", "stalls", "lag", "skipped", "retuned",
        "antenna_auto", "changed", "swept_clipped", "swept_cals", "channel", "pair", "aside", "_offset", "granted", "dc_block", "startup", "clip", "peak", "gain_db", "_gain_ref", "_gain_now", "_gain_tracks", "_cal", "_opts", "_notes", "servers", "dropped", "hw_time", "recorder", "record_error", "_headroom", "_next_index", "_resumed", "_idle", "note", "_starting", "_reach", "local", "_bandwidth", "gapless", "allow_tx", "device_b", "serial_b", "group_clock", "group_hardware", "dev_b", "group", "events", "unlocked", "overloads", "_listening", "browse", "_browser", "advertised", "servers_seen"
    )
    EVENTS_KEEP = 50  # events kept for the views
    EVENT_KINDS = frozenset({"loss", "overload", "stall", "locked", "unlocked"}) # what `on_event` is asked for: the setting kinds come with the blocks (RxMeta.events)
    STALLS = 3        # reads without samples in a row before the radio is called lost
    RECORD_READ_S = 1.0 # [s] most samples read at once while recording (what is queued beyond waits for the next read)
    OPTIONS_TTL = 2.0 # [s] a radio on a server answers each control with a round trip: asked again only when this old
    GAPLESS_READ_S = 0.5 # [s] most samples read at once when gapless (what is queued beyond waits for the next read)
    def __init__(self, model, **kwargs):
        self.dev: pysdrlib.Device = None # type: ignore
        want = _options.request(kwargs, kwargs.get("device")) # what -d, --remote, --serial, --label, --init and --arg ask for
        device = want.target
        super().__init__(model, **kwargs)
        self.channel = int(kwargs.get("channel") or 0) # which of the radio's receive channels is shown
        pair = kwargs.get("pair")
        self.pair = None if pair in (None, "", "off") else int(pair) # a second channel received together with it (see `--pair`)
        if self.pair is not None and self.pair == self.channel:
            raise ValueError(f"--pair {self.pair} is the channel shown (--channel): pick the other")
        self.aside: int | None = None # a channel the stream carries for sweeps only (`sweep(aside=True)`), never shown
        self._offset = None # (time, dB): the gain difference of a pair, as last asked of the radio
        self.gain_frac = None # overall receive gain, a fraction 0-1 of the device range
        self.serial, self.label, self.init, self.open_args = want.serial, want.label, want.init, want.open_args
        self.dc_block = not kwargs.get("no_dc_block", False) # the radio removes its DC offset from what it delivers (`Device.dc_correction`)
        self.startup = self._startup_options(kwargs) # [(key, value)] applied when a radio is opened (--gain, --option)
        self.clip = 0.0       # share of the last block's samples at full scale (pysdrlib's clip_fraction)
        self.peak = 0.0       # its largest I or Q, a fraction of full scale
        self.gain_db = None   # the radio's total gain at the last block
        self.forget_gain()
        self._headroom: float | None = None # dB the gain tracking stays under the gain found (None: pysdrlib's, 6 dB where the signal comes and goes)
        self._notes: dict[str, str] = {} # control -> what it was asked for against what the radio chose, while they differ
        self._opts = None     # (time, options) of the radio's controls: asked of the radio at most every OPTIONS_TTL s, and after a change
        self._cal = None      # what pysdrlib says of the levels at the antenna, until the tuning or a control changes it
        self.claim = bool(kwargs.get("claim", False)) # remote: take control of a free hosted radio
        self.servers = parse_servers(kwargs.get("servers")) # known pysdrlib servers, looked at when no radio is attached here
        self.local = not kwargs.get("no_local", False) # look for radios attached to this machine
        self.remote = False   # the device is on a pysdrlib server
        self.hosted = False   # ... and was already hosted there, so closing only detaches from it
        self.target: str | None = None # what was asked for (-d), to reconnect to
        self.server = None    # address of the pysdrlib server in use, to list its radios
        self.gapless = bool(kwargs.get("gapless", False)) # read everything the radio delivers, never skipping to the newest: what it loses, it counts
        self.allow_tx = bool(kwargs.get("allow_tx", False)) # a plot may make the radio transmit (`stimulate`): off unless asked for
        self.device_b = kwargs.get("device_b") or None # a second radio started with the first at one instant (`--device-b`)
        self.serial_b, self.group_clock = kwargs.get("serial_b"), kwargs.get("group_clock")
        self.group_hardware = bool(kwargs.get("group_hardware", False))
        self.dev_b = None
        self.group = None
        if self.device_b and (self.channel != 0 or self.pair is not None):
            raise ValueError("--device-b takes channel 0 of each radio: not with --channel or --pair")
        self.browse = bool(kwargs.get("browse", False))
        self.advertised: list[str] = [] # servers heard announcing themselves (`--browse`)
        self.servers_seen = 0 # how often that list changed: a view that sees it move asks for the radios
        self._browser = browse(self._advertised) if self.browse else None
        if self._browser is not None:
            atexit.register(self._stop_browse)
        self.events: deque = deque(maxlen=self.EVENTS_KEEP) # what the radios told us: (time, kind, detail), the newest last
        self.unlocked: dict[int, str] = {} # radio (id) -> what it says is not locked (a reference clock, the synthesizers), until it is again
        self.overloads = 0    # blocks the converter reached full scale in, as the radio reported them
        self._listening: list = [] # the radios `on_event` was given to
        self.stalls = 0       # reads in a row that got no samples
        self.lag = 0.0        # [s] how far behind the radio the last block was
        self.skipped = 0      # samples skipped to show the newest (queued while busy, or from before a retune)
        self.retuned = False  # the radio was tuned elsewhere and this sink followed
        self.antenna_auto = True # the frequency picks the antenna port (pysdrlib's "auto"), until a port is chosen here
        self.changed = False  # the radio switched its antenna port or gain by itself: the views show the new one
        self.swept_clipped: list[tuple[float, float]] = [] # [(frequency, share at full scale)] of the steps of the last sweep() that clipped
        self.swept_cals: dict[float, dict | None] = {}     # the other channel's level calibration at each step of an aside sweep
        self.granted = None   # what a server that chose the radio says it can do nearest to what was asked
        self.dropped = 0      # samples the radio lost (overflows), as pysdrlib reports them
        self.hw_time = None   # the radio's own clock at the last block's first sample, for radios that keep one
        self.recorder: FileSink | None = None # while recording
        self.record_error = "" # why the last recording stopped by itself
        self._idle = None     # what idle() gave up: "released" (a hosted radio's control) or "stopped" (a local radio's stream)
        self._resumed = False # playback just resumed: the next block's overflow happened while paused
        self._next_index = None # stream index after the last block shown, to tell whether the next one follows it
        self.note = ""        # what the radio last opened could not do of what was asked, for the views
        self._reach = None    # (time, (low, high)) it tunes, see `tune_range`
        self._starting = True # what the command line asks for is an error when the radio cannot do it
        self.set_device(device) # type: ignore
        self._starting = False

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
        if self.dev is None:
            return "no radio"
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
        self._unlisten()
        self._close_b()
        dev, self.dev = self.dev, None # type: ignore
        if dev is None:
            return
        try:
            if self.remote and self.hosted:
                cast("RemoteDevice", dev).detach() # gives up control, which stops what this program started
            else:
                if self.remote and not self.controlling: # one we opened, closing it takes its control back
                    try:
                        cast("RemoteDevice", dev).claim()
                    except Exception as e: # somebody else's now: still disconnected from below
                        self.log.warning("closing the device: %s", e)
                if dev.state["rx"] and self.controlling:
                    dev.stop_rx()
                dev.close()
        except Exception as e: # the server may be gone, there is nothing left to release
            self.log.warning("closing the device: %s", e)


    OFFSET_TTL = 2.0 # [s] the gain difference of a pair is asked of the radio at most this often (when its blocks do not say)

    def _gain_offset(self, a, b):
        """dB by which the first channel's gain exceeds the second's: from the blocks' own, else from the radio's gains"""
        if a is not None and b is not None:
            return float(a - b)
        now = time.monotonic()
        if self._offset is None or now - self._offset[0] > self.OFFSET_TTL:
            try:
                ga = self.dev.get_rx_gain_db(channel=self.channel)
                gb = self.dev.get_rx_gain_db(channel=self.pair) if self.pair is not None else None
                got = float(ga - gb) if ga is not None and gb is not None else None
            except Exception: # a radio that cannot say has no difference to put on the levels
                got = None
            self._offset = (now, got)
        return self._offset[1]

    def _read_channels(self) -> tuple:
        """The receive channels a block is read from: the one shown, and its pair"""
        return (self.channel,) if self.pair is None else (self.channel, self.pair)

    def _streamed(self) -> tuple:
        """The receive channels the stream carries: the ones read, and the one sweeps run on"""
        return self._read_channels() if self.aside is None else (*self._read_channels(), self.aside)

    def _need_device(self):
        if self.dev is None:
            raise ValueError("no radio: choose one (the radio list, or `device <target>`; `radios` lists them)")

    def _need_control(self):
        self._need_device()
        if not self.controlling:
            raise ValueError("this radio is controlled elsewhere, claim it to tune it (--claim, or the Claim control, when it is free)")

    def _set_fs(self, fs):
        if self.dev is None:
            return fs # kept for the radio chosen next
        self._need_control()
        got = self.dev.set_rx_sample_rate(fs, channel=self.channel, flush=True)
        if abs(self.dev.get_rx_freq(channel=self.channel) - self._cf) > 1.0: # panned further than the DDC reaches at this rate
            self.dev.set_rx_freq(self._cf, channel=self.channel, flush=True)
            self.adopt(cf=self.dev.get_rx_freq(channel=self.channel))
        self._reread()
        self._reach = None
        self._regroup()
        if warning := self.rate_warning(got):
            self.log.warning(warning)
        return got
    def _set_cf(self, cf):
        if self.dev is None:
            return cf
        self._need_control()
        got = self._pan(cf)
        if got is None:
            got = self.dev.set_rx_freq(cf, channel=self.channel, flush=True)
        self._reread() # the level offset, and on some radios the gain ranges, depend on where it is tuned
        self._regroup()
        return got

    def forget_gain(self):
        """The gain was set (not by tracking): the scale tracked blocks are put on starts again at the gain it is now"""
        self._gain_ref = self._gain_now = self._gain_tracks = None

    def _tracks_gain(self) -> bool:
        """The radio is tracking the gain (it changes it between blocks, and inside one): levels are then put on one scale"""
        if self._gain_tracks is None:
            try:
                self._gain_tracks = self.dev.get_rx_gain_mode(self.channel) in ("track", "track-clip")
            except Exception:
                self._gain_tracks = False
        return self._gain_tracks

    def _on_one_gain(self, x, events, shown: int):
        """What the radio received at the gain it had, scaled to the gain tracking began at: a signal that stays does not move
        the trace as the gain follows it. `events`: what the block says changed (a gain event: the total gain from its offset on,
        which is in the block as read, `shown` samples of it were dropped)"""
        if not self._tracks_gain():
            self._gain_ref = self._gain_now = None
            return x
        if self._cal is None:
            self._cal = self.level_calibration() or {}
        if self._cal.get("offset") is not None: # a radio that knows its levels at the antenna says them for the gain it has now
            self._gain_ref = self._gain_now = None
            return x
        if self._gain_now is None:
            self._gain_now = self._gain_ref = float(cast("float", self.dev.get_rx_gain_db(channel=self.channel)))
        changes = sorted((int(ev.offset or 0), float(cast("float", ev.value))) for ev in events
                         if ev.kind == "gain" and ev.channel == self.channel and isinstance(ev.value, (int, float)))
        ref, now = cast("float", self._gain_ref), cast("float", self._gain_now)
        if not changes and now == ref:
            return x
        out = np.array(x, copy=True)
        at, gain = 0, now
        for offset, new in [*changes, (shown + len(x), now)]:
            end = max(0, min(len(x), offset - shown))
            if end > at:
                if gain != ref:
                    out[at:end] *= np.float32(10 ** ((ref - gain) / 20))
                at = end
            gain = new
        self._gain_now = changes[-1][1] if changes else now
        return out

    def _reread(self):
        """The radio's gain or tuning moved: its controls, levels and gain are asked of it again"""
        self._opts = self._cal = None
        self._gain_tracks = None
        self.gain_frac = self.dev.get_rx_gain(channel=self.channel)

    def _pan(self, cf) -> float | None:
        """Move the centre to `cf` with the DDC where the captured band reaches it: no retune, so no synthesizer wait and
        no gap in the samples. None: out of its reach, no DDC to do it, or the LO is kept off the center (`lo_offset`,
        which panning would undo): the caller retunes the radio"""
        try:
            span = self.dev.get_rx_offset_range(channel=self.channel)
            if not span or self.dev.get_rx_lo_offset(channel=self.channel):
                return None
            offset = self.dev.get_rx_offset(channel=self.channel) + cf - self.dev.get_rx_freq(channel=self.channel)
            if not span[0] <= offset <= span[1]:
                return None
            self.dev.set_rx_offset(offset, channel=self.channel, flush=True)
        except _err.NotSupported:
            return None
        if self.antenna_auto and len(self.dev.rx_antennas(self.channel)) > 1: # only a retune picks a port by itself
            self.dev.set_rx_antenna("auto", channel=self.channel)
        return float(self.dev.get_rx_freq(channel=self.channel))

    PART_MIN = 0.4  # [s] a block this long is read in parts, each shown as it comes (a sweep time of a second, say)
    PART_S = 0.1    # [s] one part

    def _read_parts(self, count: int, timeout: float, part):
        """A long block read in parts of `PART_S`, `part(samples so far, how much of the block that is)` called after each: the
        newest `count` samples as ever (the first part skips what queued up), the rest following it without a gap. One block
        and one meta out, as `read` gives"""
        fs = float(self._Fs)
        size = max(1, int(self.PART_S * fs))
        block, metas, done = None, [], 0
        while done < count:
            m = min(size, count - done)
            x, meta = self.dev.read(m, timeout=timeout, meta=True, latest=block is None, channel=self.channel)
            if block is None:
                block = np.empty(count, dtype=x.dtype) # filled as the parts come, a preview is the front of it
            block[done:done + len(x)] = x
            metas.append((done, meta))
            done += len(x)
            if done < count:
                part(block[:done], done / count)
        first = metas[0][1]
        gaps = tuple((at + off, n) for off, m_ in metas for at, n in m_.gaps)
        events = tuple(dataclasses.replace(ev, offset=ev.offset + off) for off, m_ in metas for ev in m_.events)
        over = [m_.overload for _, m_ in metas if m_.overload is not None]
        return block[:done], dataclasses.replace(first, count=done, gaps=gaps, events=events, overload=max(over) if over else None)

    def next(self, count: int, part=None):
        """Read one block: the newest `count` samples at the radio's current settings (pysdrlib's read(latest=True)
        skips what queued up while this program was busy, and what came before a retune). While recording, everything
        queued is read (and written) instead, and the display shows the newest `count` of it"""
        fs = float(self._Fs)
        timeout = max(2.0, 4*count/fs)
        for attempt in range(4):
            recording = self.recorder is not None
            drain = recording or self.gapless # read what queued up instead of the newest, so no sample is left out
            n = max(count, min(self.dev.wait_available(0, channel=self.channel), int((self.GAPLESS_READ_S if self.gapless else self.RECORD_READ_S) * fs))) if drain else count
            try:
                if self.group is not None:
                    got = self._read_group(count, timeout)
                    if got is None: # both were started again: read from there (False would end playback, as a file's end does)
                        if attempt < 3:
                            continue
                        raise ConnectionError("the two radios keep losing their common start (use reconnect)")
                    (x, xb), (meta, meta_b) = got
                    n = len(x)
                elif self.pair is None:
                    if part is not None and not drain and count / fs >= self.PART_MIN:
                        x, meta = self._read_parts(count, timeout, part)
                    else:
                        x, meta = self.dev.read(n, timeout=timeout, meta=True, latest=not drain, channel=self.channel)
                    xb = meta_b = None
                else:
                    both, metas = self.dev.read(n, timeout=timeout, meta=True, latest=not drain, channel=self._read_channels())
                    (x, xb), (meta, meta_b) = both, metas
            except _err.Lost as e: # unplugged, failing, or its server is gone
                if recording and e.samples is not None and len(e.samples): # what came before the end is recorded too
                    self._record(e.samples, e.meta)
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
            events = meta.events if meta_b is None else [*meta.events, *meta_b.events]
            if any(ev.kind in ("antenna", "gain") for ev in events): # pysdrlib picked another port, or its tracking (or a search) another gain
                self.changed = True
                self._reread()
            if recording:
                self._record(x, meta)
            if meta.freq != self._cf or meta.rate != self._Fs:
                if not self.controlling: # somebody else tuned it: follow
                    self._follow(meta.freq, meta.rate)
                    fs = float(self._Fs)
                elif drain and attempt < 3: # read whole, so from before our own retune: not shown
                    continue
            self.lag = max(0.0, time.monotonic() - meta.time - n/fs) if meta.time else 0.0
            shown = 0 if self.gapless else n - count # the newest `count` are shown (gapless: all of it, so every frame is seen)
            x = x[shown:]
            if xb is not None and meta_b is not None:
                xb = xb[shown:]
                self.gain_offset_b = self._gain_offset(meta.gain_db, meta_b.gain_db)
            else:
                self.gain_offset_b = None
            floats = x.view(np.float32) # I and Q alike: the largest of either, with no temporary arrays
            self.peak = float(max(floats.max(), -floats.min())) if len(x) else 0.0
            clip = float(pysdrlib.clip_fraction(x)) if self.peak >= CLIP_LEVEL else 0.0 # nothing can clip under it
            x = self._on_one_gain(x, events, shown)
            # behind a DDC the output hides a strong out-of-band signal that overloads the converter: meta.overload sees it
            self.clip = max(clip, meta.overload or 0.0)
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


    def _follow(self, freq, rate):
        """A radio controlled elsewhere changed: show what it is now"""
        self.adopt(fs=rate, cf=freq)
        self._reread()
        self.retuned = True

    def take_retuned(self) -> bool:
        """Did the radio change under this sink since last asked (the plots then start over)"""
        r, self.retuned = self.retuned, False
        return r

    CLIP_WARN = 1e-4 # share of samples at full scale that is called clipping (pysdrlib's find_gain allows the same)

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
        old = (self.channel, self.pair, self.aside)
        running = bool(self.dev.state["rx"])
        self.channel, self.pair, self.aside = channel, pair, None
        try:
            if running:
                self.dev.stop_rx()
                self.dev.start_rx(channels=self._streamed())
        except Exception:
            self.channel, self.pair, self.aside = old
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
        self._opts = self._cal = self._reach = None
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
    def front_end(self) -> tuple:
        return (self.target, self.name, self.channel, self._bandwidth)

    def get_antenna(self):
        return self._call_dev("get_rx_antenna")
    def set_antenna(self, port):
        """Select the receive antenna port, kept whatever the frequency, or "auto" (the default): at each frequency the
        port whose antenna is best there (pysdrlib's chains). A chain with another converter retunes the radio over the air"""
        self._need_control()
        port = "auto" if port in (None, "", "auto") else port
        self.log.debug("set_rx_antenna(%s)", port)
        self.dev.set_rx_antenna(port, channel=self.channel)
        self.antenna_auto = port == "auto"
        self.adopt(cf=self.dev.get_rx_freq(self.channel))
        self._opts = self._cal = self._reach = None
    def take_changed(self) -> bool:
        """Did the radio change a setting the views show by itself (the antenna port, the gain)"""
        r, self.changed = self.changed, False
        return r
    def _call_dev(self, name):
        try:
            return getattr(self.dev, name)(channel=self.channel)
        except Exception:
            return None

    def get_rx(self):
        return self.gain_frac

    # --- device-specific gain stages, decibels, named as the device declares them --- #
    def rx_stages(self):
        """{stage name: GainStage(min, max, step, default)}"""
        if self.dev is None:
            return {}
        return self.dev.rx_gain_stages(self.channel)
    def get_rx_stage(self, name):
        return self.dev.get_rx_gain_db(name, channel=self.channel)

    def start_rx(self):
        self.log.debug("start_rx()")
        self.dev.start_rx(channels=self._streamed())
    def stop_rx(self):
        self.log.debug("stop_rx()")
        self.dev.stop_rx()
