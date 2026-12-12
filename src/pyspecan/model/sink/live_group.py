"""The second radio of a group and what radios report: `SinkLive`'s mixin for `--device-b` (two radios started at one instant of
their shared clock, read together) and for the radio's events (`on_event`: losses, overloads, a stalled stream, a lock lost or
regained, heard as they happen rather than asked for) and the servers a `--browse` hears come and go. It uses what `SinkLive` holds
(`dev`, `dev_b`, `group`, `events`, ...); nothing here is used on its own."""
import time
from typing import TYPE_CHECKING, Any

import pysdrlib
from pysdrlib import devices as _devices


class GroupEvents:
    __slots__ = ()
    if TYPE_CHECKING: # what SinkLive (and Sink) hold, which this uses
        log: Any
        dev: Any
        @property
        def name(self) -> str: ...  # type: ignore[empty-body]
        dc_block: bool
        open_args: Any
        device_b: Any
        serial_b: Any
        group_clock: Any
        group_hardware: bool
        events: Any
        unlocked: dict[int, str]
        _cf: float
        _Fs: float
        EVENT_KINDS: frozenset
    GROUP_LEAD = 0.5 # [s] a group starts this far past its clocks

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
        self.group.stop()
        self.dev_b.set_rx_sample_rate(self.dev.get_rx_sample_rate(channel=0), channel=0, flush=True)
        self.dev_b.set_rx_freq(self.dev.get_rx_freq(channel=0), channel=0, flush=True)
        self.group.start(lead=self.GROUP_LEAD)
        self._next_index = None

    def _advertised(self, found: list[str]):
        """The servers on the network changed (on the browser's thread)"""
        self.advertised = list(found)
        self.servers_seen += 1

    def _stop_browse(self):
        browser, self._browser = self._browser, None
        if browser is not None:
            try:
                browser.close()
            except Exception as e:
                self.log.debug("closing the server browser: %s", e)

    def _listen(self, dev):
        """Hear what the radio reports (losses, overloads, a stalled stream, a lock lost or regained) as it happens, in the thread that reads it:
        nothing asks the radio. A radio that can't say (a file, a stream) is left as it is"""
        try:
            dev.on_event(self._on_event, kinds=self.EVENT_KINDS)
            self._listening.append(dev)
        except Exception as e:
            self.log.debug("no events from %s: %s", self.name, e)

    def _unlisten(self):
        listening, self._listening = self._listening, []
        for dev in listening:
            try:
                dev.off_event(self._on_event)
            except Exception: # the radio is closed or gone: nothing to stop
                pass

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

    def _read_group(self, count: int, timeout: float):
        """The next `count` samples of both radios of a group, aligned: ((x, xb), (meta, meta_b)). What queued up beyond a
        second is read from both and left out (the same amount, so they stay aligned), the show goes on from the newest. None
        when they lost their alignment: both are started again (the block is not shown)"""
        group, fs, dev_b = self.group, float(self._Fs), self.dev_b
        assert group is not None and dev_b is not None
        ahead = min(self.dev.wait_available(0, channel=0), dev_b.wait_available(0, channel=0)) - count
        if ahead > fs:
            group.read(int(ahead - 0.1 * fs), timeout=timeout)
            self.skipped += int(ahead - 0.1 * fs)
        got = group.read(count, timeout=timeout)
        if not got.ok:
            self.dropped += sum(len(m.gaps) for m in got.meta)
            self.note = "the two radios lost their common start: both are started again"
            self.log.warning(self.note)
            self._regroup()
            return None
        return tuple(got.samples), tuple(got.meta)
