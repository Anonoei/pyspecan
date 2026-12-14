"""The second radio of a group and what radios report: `SinkLive`'s mixin for `--device-b` (two radios started at one instant of
their shared clock, read together) and for the radio's events (`on_event`: losses, overloads, a stalled stream, a lock lost or
regained, heard as they happen rather than asked for), and the radios and servers there are (pysdrlib's
`RadioBrowser`). It uses what `SinkLive` holds
(`dev`, `dev_b`, `group`, `events`, ...); nothing here is used on its own."""
import time
from typing import TYPE_CHECKING, Any

import pysdrlib
from pysdrlib import devices as _devices
from pysdrlib.base.stream import SETTING_KINDS

from .radios import addresses


class GroupEvents:
    __slots__ = ()
    if TYPE_CHECKING: # what SinkLive (and Sink) hold, which this uses
        log: Any
        dev: Any
        @property
        def name(self) -> str: ...  # type: ignore[empty-body]
        dc_block: bool
        local: bool
        browse: bool
        server: Any
        servers: list[str]
        _radio_watch: Any
        _radio_watch_of: Any
        _radio_watch_lock: Any
        open_args: Any
        device_b: Any
        serial_b: Any
        group_clock: Any
        group_hardware: bool
        events: Any
        _group_lost: float
        unlocked: dict[int, str]
        _cf: float
        _Fs: float
        EVENT_KINDS: frozenset
    GROUP_LEAD = 0.5 # [s] a group starts this far past its clocks
    GROUP_LOST = "the two radios lost their common start: both are started again"

    def _start_group(self):
        """Open the second radio like the first, tuned the same, and start both at one instant of their shared clock"""
        from pysdrlib import RxGroup
        if self.dev_b is None:
            if self.open_args: # the arguments of the first (an air to share) are the second's too
                b = _devices.open_here(self.device_b, self.serial_b, label=None, init=None, open_args=self.open_args)
            else:
                b = pysdrlib.open(self.device_b, serial=self.serial_b) if self.serial_b else pysdrlib.open(self.device_b)
            try:
                b.dc_correction = self.dc_block
                b.spectrum_inversion = True
                b.set_rx_freq(self._cf, channel=0)
                b.set_rx_sample_rate(self._Fs, channel=0)
                b.set_rx_gain(None, channel=0)
                self.dev_b = b
                self._listen(b)
            except Exception:
                b.close()
                raise
        try:
            self.group = RxGroup([self.dev, self.dev_b], clock_source=self.group_clock, allow_hardware=self.group_hardware)
            self.group.start(lead=self.GROUP_LEAD)
        except Exception as e:
            self.group = None
            self._close_b()
            raise ValueError(f"--device-b: {e}") from None

    def _close_b(self):
        group, b, self.group, self.dev_b = self.group, self.dev_b, None, None
        try:
            if group is not None:
                group.stop()
            if b is not None:
                b.close()
        except Exception as e:
            self.log.warning("closing the second radio: %s", e)

    def _regroup(self):
        """The first radio was tuned: the second follows and both start again together"""
        if self.group is None or self.dev_b is None:
            return
        self.group.tune(freq=self.dev.get_rx_freq(channel=0), rate=self.dev.get_rx_sample_rate(channel=0), lead=self.GROUP_LEAD)
        self._next_index = None

    def _watching_radios(self, block: bool = True):
        """pysdrlib's `RadioBrowser` on the radios here (unless --no-local), the servers known and, with --browse, those that
        announce themselves. It keeps the list, and its `revision` moves when a radio or a server comes, goes or changes.
        block False: don't wait for the first look"""
        servers = addresses(self.server, self.servers)
        with self._radio_watch_lock:
            watch = self._radio_watch
            if watch is None:
                watch = self._radio_watch = pysdrlib.RadioBrowser(servers=servers, local=self.local, announced=self.browse, block=block)
            elif servers != self._radio_watch_of: # a radio was opened on a server not known before, or left
                watch.set_servers(servers)
            self._radio_watch_of = servers
        if block:
            watch.wait(self.RADIOS_WAIT)
        return watch

    @property
    def radios_seen(self) -> int:
        """Moves when the list of radios and servers does: a view that sees it move asks for the radios"""
        watch = self._radio_watch
        return 0 if watch is None else watch.revision

    def _stop_watching_radios(self):
        with self._radio_watch_lock:
            watch, self._radio_watch = self._radio_watch, None
            if watch is not None:
                watch.close()

    def _listen(self, dev):
        """Hear what the radio reports (losses, overloads, a stalled stream, a lock lost or regained) as it happens, in the thread that reads it:
        nothing asks the radio. A radio that can't say (a file, a stream) is left as it is"""
        try:
            dev.on_event(self._on_event, kinds=self.EVENT_KINDS)
            if self.remote: # somebody else may set its controls: the views are told
                dev.on_event(self._on_setting)
            self._listening.append(dev)
        except Exception as e:
            self.log.debug("no events from %s: %s", self.name, e)

    def _unlisten(self):
        listening, self._listening = self._listening, []
        for dev in listening:
            try:
                dev.off_event(self._on_event)
                dev.off_event(self._on_setting)
            except Exception: # the radio is closed or gone: nothing to stop
                pass

    def _on_setting(self, ev):
        """A control was set (by whoever controls the radio). In pysdrlib's news thread while nothing is read: it only notes it"""
        if ev.kind in SETTING_KINDS or ev.kind.startswith("set:"):
            self._controls_news = True

    def _on_event(self, ev):
        """A radio reported `ev` (pysdrlib's RxEvent): kept for the views, and what the operator must know is said (the status, and the log)"""
        self.events.append((time.time(), ev.kind, ev.detail or ""))
        if ev.kind == "overload":
            self.overloads += 1
        elif ev.kind == "unlocked":
            self.unlocked[0] = ev.detail or "locks"
            self.note = f"the radio lost its lock ({ev.detail}): its frequency and clock are not to be trusted"
            self.log.warning(self.note)
        elif ev.kind == "locked":
            self.unlocked.pop(0, None)
            if self.note.startswith("the radio lost its lock"):
                self.note = ""
        elif ev.kind == "stall":
            self.note = f"the stream stalled: {ev.detail}"
            self.log.warning(self.note)

    def _read_group(self, count: int, timeout: float, latest: bool = True):
        """The next `count` samples of both radios of a group, aligned: ((x, xb), (meta, meta_b)). latest: the newest, what
        queued up is left out of both by the same time, so they stay aligned. None
        when they lost their alignment: both are started again (the block is not shown)"""
        group = self.group
        assert group is not None
        got = group.read(count, timeout=timeout, latest=latest)
        self.skipped += got.skipped[0] if got.skipped else 0
        if not got.ok:
            self.dropped += max((m.dropped for m in got.meta), default=0) # samples, as one radio's are counted
            self.note, self._group_lost = self.GROUP_LOST, time.monotonic()
            self.log.warning(self.note)
            self._regroup()
            return None
        if self.note == self.GROUP_LOST and time.monotonic() - self._group_lost > 10: # long enough to have been read
            self.note = ""
        return tuple(got.samples), tuple(got.meta)
