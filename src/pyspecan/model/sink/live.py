import atexit
import threading
import time
from collections import deque
from typing import TYPE_CHECKING, cast

import numpy as np
import pysdrlib
from pysdrlib import err as _err
from pysdrlib import options as _options

from .live_capture import RadioCapture
from .live_group import GroupEvents
from .live_open import OpenRadio
from .live_status import RadioStatus
from .radios import SERVERS_ENV, parse_servers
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
    sink.add_argument("--allow-tx", action="store_true", help="let a plot transmit (the Network and Loopback plots): off unless given. Transmitting is yours to allow: cable the transmitter to the receiver or a load, set the transmit gain, and stay within what you are licensed for")
    sink.add_argument("--channel", type=int, default=0, metavar="N", help="the radio's receive channel to show, for a radio with several (a USRP B210 has two, 0 and 1): its controls and levels follow it")
    sink.add_argument("--pair", type=int, default=None, metavar="N", help="receive channel N together with --channel, at the same instants (a B210 has two): the Dual Gain and Cross Spectrum plots compare them, every other plot shows --channel")
    sink.add_argument("--device-b", default=None, metavar="NAME", help="a second radio received together with -d, started at one instant of a clock they share (pysdrlib's RxGroup: a shared 10 MHz reference and PPS, or two simulated radios on one air): the Cross Spectrum and Phase Noise cross method compare them. It follows the first one's frequency and sample rate; every other plot shows the first")
    sink.add_argument("--serial-b", default=None, metavar="SERIAL", help="the serial of --device-b, when there are several of its kind")
    sink.add_argument("--group-clock", default=None, metavar="SOURCE", help="the clock source both radios of --device-b are set to (external: a shared reference); left as it is by default")
    sink.add_argument("--group-hardware", action="store_true", help="let --device-b start real radios together (pysdrlib's group refuses hardware otherwise): their clocks must be shared (reference and PPS) or the start fails")
    sink.add_argument("--browse", action="store_true", help="also list the radios of pysdrlib servers that announce themselves on the network (needs pysdrlib[remote], zeroconf), beside those of --servers")
    sink.add_argument("--claim", action="store_true", help="take control of a radio on a server (tune it, start it): of a hosted one that is free, and keep one opened through it; without it you only watch")
    sink.add_argument("--no-local", action="store_true", help="don't look for radios attached to this machine (USB discovery): --list, the radio picker and a start with no -d have the servers' only; -d naming one still opens it")
    sink.add_argument("--servers", default=None, help=f"known pysdrlib servers, comma separated (radiohost, host:5556, tcp://host:port): with no -d and no radio attached here the first usable one is picked, --list and the radio picker show theirs (default: ${SERVERS_ENV}, else $PYSDRLIB_SERVERS)")

class SinkLive(OpenRadio, RadioCapture, RadioStatus, GroupEvents, Sink):
    RADIO = True
    __slots__ = (
        "dev", "gain_frac", "claim", "remote", "hosted", "serial", "label", "init", "open_args", "target", "server", "stalls", "lag", "skipped", "retuned",
        "changed", "swept_clipped", "swept_cals", "channel", "pair", "aside", "_offset", "granted", "dc_block", "startup", "clip", "peak", "gain_db", "_gain_ref", "_gain_tracks", "_cal", "_opts", "_notes", "servers", "dropped", "hw_time", "recorder", "record_error", "_next_index", "_resumed", "_idle", "note", "_starting", "_reach", "local", "_bandwidth", "gapless", "allow_tx", "device_b", "serial_b", "group_clock", "group_hardware", "dev_b", "group", "events", "unlocked", "overloads", "_listening", "_controls_news", "browse", "_radio_watch", "_radio_watch_of", "_radio_watch_lock", "_group_lost"
    )
    EVENTS_KEEP = 50  # events kept for the views
    EVENT_KINDS = frozenset({"loss", "overload", "stall", "locked", "unlocked"}) # what `on_event` is asked for: the setting kinds come with the blocks (RxMeta.events)
    STALLS = 3        # reads without samples in a row before the radio is called lost
    RECORD_READ_S = 1.0 # [s] most samples read at once while recording (what is queued beyond waits for the next read)
    RADIOS_WAIT = 10.0 # [s] most waited for a look at the radios and servers
    OPTIONS_TTL = 2.0 # [s] a radio's tune range is asked of it at most this often (on a server, each ask is a round trip)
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
        self._notes: dict[str, str] = {} # control -> what it was asked for against what the radio chose, while they differ
        self._opts = None     # (controls revision, options) of the radio's controls: asked of it again after a change
        self._cal = None      # what pysdrlib says of the levels at the antenna, until the tuning or a control changes it
        self.claim = bool(kwargs.get("claim", False)) # remote: take control of a free hosted radio
        self.servers = parse_servers(kwargs.get("servers")) # known pysdrlib servers, looked at when no radio is attached here
        self.local = not kwargs.get("no_local", False) # look for radios attached to this machine
        self.remote = False   # the device is on a pysdrlib server
        self.hosted = False   # ... and was already hosted there, so closing only detaches from it
        self.target: str | None = None # what was asked for (-d), to reconnect to
        self.server = None    # address of the pysdrlib server in use, to list its radios
        self.gapless = bool(kwargs.get("gapless", False)) # read everything the radio delivers, never skipping to the newest: what it loses, it counts
        self._group_lost = 0.0 # when two radios last lost their common start
        self.allow_tx = bool(kwargs.get("allow_tx", False)) # a plot may make the radio transmit (`stimulate`): off unless asked for
        self.device_b = kwargs.get("device_b") or None # a second radio started with the first at one instant (`--device-b`)
        self.serial_b, self.group_clock = kwargs.get("serial_b"), kwargs.get("group_clock")
        self.group_hardware = bool(kwargs.get("group_hardware", False))
        self.dev_b = None
        self.group = None
        if self.device_b and (self.channel != 0 or self.pair is not None):
            raise ValueError("--device-b takes channel 0 of each radio: not with --channel or --pair")
        self.browse = bool(kwargs.get("browse", False))
        self._radio_watch = None # pysdrlib's RadioBrowser (see `_watching_radios`): from the start with --browse, else once asked
        self._radio_watch_of = None # the servers it was last given
        self._radio_watch_lock = threading.Lock()
        self.events: deque = deque(maxlen=self.EVENTS_KEEP) # what the radios told us: (time, kind, detail), the newest last
        self.unlocked: dict[int, str] = {} # radio (id) -> what it says is not locked (a reference clock, the synthesizers), until it is again
        self.overloads = 0    # blocks the converter reached full scale in, as the radio reported them
        self._listening: list = [] # the radios `on_event` was given to
        self._controls_news = False # a control of a server's radio was set: the views are not yet told
        self.stalls = 0       # reads in a row that got no samples
        self.lag = 0.0        # [s] how far behind the radio the last block was
        self.skipped = 0      # samples skipped to show the newest (queued while busy, or from before a retune)
        self.retuned = False  # the radio was tuned elsewhere and this sink followed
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
        if self.browse: # listening from the start: a server is in the list by the time it is asked for
            self._watching_radios(block=False)
            atexit.register(self._stop_watching_radios)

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
            if self.group is not None:
                self.group.stop()
            else:
                self.stop_rx()
            self._idle = "stopped"
        return True

    def wake(self):
        how, self._idle = self._idle, None
        if how == "released":
            self.claim_control() # Busy when another program took it: the radio is watched, not controlled
        elif how == "stopped":
            if self.group is not None:
                self.group.start(lead=self.GROUP_LEAD)
                self._next_index = None
            else:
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
        """Stop looking for radios and let go of the device"""
        self._stop_watching_radios()
        self._close_device()

    def _close_device(self):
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
            else: # one we opened: closing it takes its control back, if it was released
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
        got = float(self.dev.tune_rx(cf, channel=self.channel)) # the DDC where the captured band reaches (no gap), else a retune
        self._reread() # the level offset, and on some radios the gain ranges, depend on where it is tuned
        self._regroup()
        return got

    def forget_gain(self):
        """The gain was set (not by tracking): the scale tracked blocks are put on starts again at the gain it is now"""
        self._gain_ref = self._gain_tracks = None

    def _tracks_gain(self) -> bool:
        """The radio is tracking the gain (it changes it between blocks, and inside one): levels are then put on one scale"""
        if self._gain_tracks is None:
            try:
                self._gain_tracks = self.dev.get_rx_gain_mode(self.channel) in ("track", "track-clip")
            except Exception:
                self._gain_tracks = False
        return self._gain_tracks

    def _on_one_gain(self, block, meta, shown: int):
        """The block as received (`meta` its RxMeta), its first `shown` samples dropped, scaled to the gain tracking began at: a
        signal that stays does not move the trace as the gain follows it (pysdrlib's `put_on_gain`). A copy where anything is
        scaled: `block` stays as received, for the peak, the clipping and a recording"""
        if not self._tracks_gain():
            self._gain_ref = None
            return block[shown:]
        if self._cal is None:
            self._cal = self.level_calibration() or {}
        if self._cal.get("offset") is not None or meta.gain_start_db is None: # a radio that knows its levels at the antenna says them for the gain it has now
            self._gain_ref = None
            return block[shown:]
        if self._gain_ref is None:
            self._gain_ref = meta.gain_end_db
        return self.dev.put_on_gain(block, meta, self._gain_ref)[shown:]

    def _reread(self):
        """The radio's gain or tuning moved: its controls, levels and gain are asked of it again"""
        self._opts = self._cal = None
        self._gain_tracks = None
        self.gain_frac = self.dev.get_rx_gain(channel=self.channel)

    PART_MIN = 0.4  # [s] a block this long is shown as it comes (a sweep time of a second, say)

    def _read_parts(self, count: int, timeout: float, part):
        """A long block, `part(samples so far, how much of the block that is)` called as its pieces arrive (pysdrlib's
        read(progress=)): the newest `count` samples as ever, one block and one meta out"""
        block = None
        def progress(done, total, piece):
            nonlocal block
            if block is None:
                block = np.empty(total, dtype=piece.dtype) # filled as the pieces come, a preview is the front of it
            block[done - len(piece):done] = piece
            if done < total:
                part(block[:done], done / total)
        return self.dev.read(count, timeout=timeout, meta=True, latest=True, channel=self.channel, progress=progress)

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
                    got = self._read_group(n, timeout, latest=not drain)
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
            block, x = x, x[shown:]
            if xb is not None and meta_b is not None:
                xb = xb[shown:]
                self.gain_offset_b = self._gain_offset(meta.gain_db, meta_b.gain_db)
            else:
                self.gain_offset_b = None
            floats = x.view(np.float32) # I and Q alike: the largest of either, with no temporary arrays
            self.peak = float(max(floats.max(), -floats.min())) if len(x) else 0.0
            clip = float(pysdrlib.clip_fraction(x)) if self.peak >= pysdrlib.CLIP_LEVEL else 0.0 # nothing can clip under it
            x = self._on_one_gain(block, meta, shown)
            # behind a DDC the output hides a strong out-of-band signal that overloads the converter: meta.overload sees it
            self.clip = max(clip, meta.overload or 0.0)
            self.gain_db = meta.gain_end_db # (as the reads follow it: `gain_db` is only of a read put on a gain)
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
                self.dev.set_rx_channels(self._streamed()) # puts the stream back as it was if the radio refuses
        except Exception:
            self.channel, self.pair, self.aside = old
            raise

    def _no_group(self, what: str):
        if self.group is not None:
            raise ValueError(f"not with --device-b: the two radios receive on channel 0 ({what})")

    def set_channel(self, channel: int):
        """Show another receive channel: the radio streams it from now on, and every control and level is that channel's"""
        self._valid_channel(channel)
        self._no_group("channel")
        self._need_control()
        self._restream(int(channel), None if self.pair == int(channel) else self.pair)
        self._adopt_tuning()
        self.gain_frac = self.dev.get_rx_gain(channel=self.channel)
        self._opts = self._cal = self._reach = None
        self._next_index = None
        self.forget_gain() # the reference blocks are put on was the other channel's
        return self.channel
    def set_pair(self, channel):
        """Receive another channel together with the one shown (None, "" or "off": only the one shown), at the same instants"""
        off = channel in (None, "", "off")
        if not off:
            self._valid_channel(channel)
        if not off:
            self._no_group("pair")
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
        self.adopt(cf=self.dev.get_rx_freq(self.channel))
        self._opts = self._cal = self._reach = None
    @property
    def antenna_auto(self) -> bool:
        """The frequency picks the antenna port (the default, "auto"), until a port is chosen"""
        try:
            return self.dev is None or bool(self.dev.is_rx_antenna_auto(self.channel))
        except Exception:
            return True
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
