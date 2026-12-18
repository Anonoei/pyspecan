"""Reading blocks and showing them: one step or tick at a time, and the thread that plays"""
import datetime as dt
import sys
import threading
import time
from typing import TYPE_CHECKING

from pysdrlib import units

from ..model.sink.file import SinkFile
from ..model.sink.live import SinkLive
from ..utils.time import strfmt_td
from .console import ConsoleLine

if TYPE_CHECKING:
    from .host import Host
else:
    Host = object


class PlaybackMixin(Host):
    """Playback of a Controller: `step` (one block, any direction), `tick` (the next while playing), the stream thread"""
    def step(self, forward=True) -> bool:
        """Read one block and run the plots on it, returns False if no data was available"""
        sink = self.sink
        self.model.floor_nfft = self.source.needed_nfft # a plot with its own RBW may transform with more than the model's FFT
        count = self.model.get_block_size()
        if not forward:
            self.source.reset() # the carried samples are no longer adjacent
        if forward:
            valid = sink.next(count, self._preview) if isinstance(sink, SinkLive) else sink.next(count)
        elif isinstance(sink, SinkFile):
            valid = sink.prev(count)
        else:
            raise ValueError("sink does not support going back")
        if not valid:
            return False
        if sink.take_retuned(): # a radio controlled elsewhere was retuned: what was carried is from the old tuning
            self.source.reset()
            self.plots.reset()
            self.state_changed()
        elif sink.take_changed(): # the radio switched its antenna port or gain by itself: the views show the new one
            self.state_changed()
        self.source.tick(sink.contiguous)
        self.deliver(self.render(), self.get_status())
        if self.trigrec is not None:
            self._feed_trigrec()
        if self.keeper is not None:
            self._feed_keeper()
        if self.listener is not None:
            self._feed_listener()
        if self.console is not None:
            self.console.frame()
        return True

    def _preview(self, samples, fraction: float):
        """A long block is arriving: the plots that can show part of one do"""
        frames = self.plots.preview(samples, fraction, self.report_error)
        if frames:
            self.deliver(frames, self.get_status())

    def _feed_keeper(self):
        """Give the buffer this block. A rate too high for the time kept stops it holding (said once), until the rate is lower"""
        keeper = self.keeper
        if keeper is None:
            return
        try:
            changed = keeper.feed(self.source.samples, self.source.fs, self.source.cf, bool(self.sink.contiguous))
        except Exception as e:
            self.report_error("keeping samples failed", e)
            return
        if changed and keeper.refused:
            self.report_error("keeping samples stopped", ValueError(keeper.refused))

    def _feed_trigrec(self):
        """Give the trigger recorder this block, and whether anything triggered on it. A failure turns it off, says so"""
        rec = self.trigrec
        if rec is None:
            return
        try:
            fired = bool(self.source.external) or any(getattr(self.plots.get(pid), "fired", False) for pid in self.plots.visible())
            said = rec.feed(self.source.samples, self.source.fs, self.source.cf, fired)
            if said:
                self.message = said
                self.log.info("%s", said)
        except Exception as e:
            self.trigrec = None
            try:
                rec.close()
            except Exception:
                pass
            self.report_error("trigger recording stopped", e)

    def _feed_listener(self):
        """Give the listener this block. A failure (the frequency left the span, the sound device went) stops it, says so"""
        listener = self.listener
        if listener is None:
            return
        try:
            listener.feed(self.source.samples, self.source.fs, self.source.cf)
        except Exception as e:
            self.listener = None
            try:
                listener.close()
            except Exception:
                pass
            self.report_error("listening stopped", e)

    YIELD = 0.005 # [s] the least the playback thread lets go of the controller between two blocks

    def tick(self) -> bool:
        """One playback step paced to `show`, returns False when playback stopped (end of data, error)"""
        t0 = time.perf_counter()
        with self.lock:
            if not self.playing:
                return False
            if self.message.startswith("ERROR"): # a plot that failed once: gone when the next block renders cleanly
                self.message = ""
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
        # a block that took longer than the pace still leaves the lock for a moment: a thread waiting for it (a button pressed,
        # a plot added) is not woken in time when the next block takes it back at once, and waits as long as blocks run long
        time.sleep(max(self.time_show / 1000 - (time.perf_counter() - t0), self.YIELD))
        return True

    def report_error(self, what: str, error: Exception):
        """Failures must not be silent: the logger is off by default, so also print to stderr"""
        import traceback
        traceback.print_exception(error, file=sys.stderr)
        self.log.error("%s: %s", what, error)
        self.message = f"ERROR: {type(error).__name__}: {error}"

    def watch_idle(self):
        """Give the radio up when nobody has watched for `idle_after` seconds, and take it back when somebody does"""
        if self.idle_after is None:
            return
        if self.can_stream():
            self._quiet_since = None
            if self.idled:
                self.wake_radio()
        elif not self.idled:
            now = time.monotonic()
            if self._quiet_since is None:
                self._quiet_since = now
            elif now - self._quiet_since >= self.idle_after:
                self.idle_radio()

    def idle_radio(self):
        with self.lock:
            try:
                self.idled = self.sink.idle()
            except Exception as e:
                self.report_error("giving the radio up", e)
                self.idled = False
            if self.idled:
                self.log.info("nobody watching for %g s: the radio is given up", self.idle_after)
            self._quiet_since = time.monotonic() # not given up (recording, a radio watched only, a file): ask again later
        self.state_changed()

    def wake_radio(self):
        with self.lock:
            self.idled = False
            try:
                self.sink.wake()
                self.log.info("somebody is watching: the radio is taken again")
            except Exception as e: # a radio another program took: it is watched, and the page says so
                self.log.warning("taking the radio again: %s", e)
                self.message = f"ERROR: the radio was taken while idle: {e}"
            self.sink.resume()
        self.state_changed()

    def _stream(self):
        paused = False
        while self.running:
            try:
                self.watch_idle()
                self.watch_radios()
                self.watch_controls(not self.playing or not self.can_stream())
                if not self.playing or not self.can_stream():
                    paused = True
                    if self.console is not None:
                        self.console.update()
                    if not self.playing and self.can_stream() and self.go_on():
                        time.sleep(self.YIELD)
                    else:
                        time.sleep(0.05)
                    continue
                if paused:
                    paused = False
                    with self.lock:
                        self.sink.resume()
                self.tick()
            except Exception as e: # whatever it was, the thread goes on: without it nothing plays until a restart
                self.report_error("playback failed", e)
                time.sleep(0.5)

    def go_on(self) -> bool:
        """While stopped, another turn for what the plots left unfinished (a sweep longer than one), False when none has"""
        with self.lock:
            left = self.plots.unfinished()
            if not left or self.playing:
                return False
            self.deliver(self.render(left), self.get_status())
        return True

    _radios_told = 0 # the sink's count of changes to the radios there are, as the views were last told of it
    def watch_radios(self):
        """A radio or a server came, went or changed: the views are told, playing or not (with no radio open, nothing else would)"""
        seen = getattr(self.sink, "radios_seen", 0)
        if seen != self._radios_told:
            self._radios_told = seen
            self.state_changed()

    def watch_controls(self, paused: bool):
        """A radio on a server had a control set: the views are told, also when nothing is being read"""
        if self.sink.take_controls_news():
            with self.lock:
                if paused: # (playing, the blocks say what changed)
                    self.sink.follow_controls()
            self.state_changed()

    def can_stream(self) -> bool:
        """Views with nobody to show frames to (no browser connected) pause playback"""
        return True

    def console_parts(self) -> list[str]:
        """What the line on the terminal says besides the state, the tuning and the frame rate"""
        sink = self.sink
        parts = []
        live = sink.live_status() # a radio: how far behind it is, what it lost, what is recorded
        if live is not None:
            parts.append(f"lag {live['lag']:.2f} s")
            if live.get("overload"):
                parts.append("OVERLOAD")
            if live.get("unlocked"):
                parts.append("NOT LOCKED")
            if live.get("rate_warning"):
                parts.append("RATE TOO HIGH")
            if not hasattr(self, "radios_listed"):
                self.radios_listed = live.get("radios_seen") # what there was when it began is not news
            if live.get("radios_seen") != self.radios_listed:
                parts.append("radios changed: `radios` lists them") # until it does
            if live["dropped"] or live["skipped"]:
                parts.append(f"lost {units.format(live['dropped'], '')}, skipped {units.format(live['skipped'], '')}")
            if live["recording"]:
                parts.append(f"recording {live['recording']['seconds']:.0f} s")
        elif isinstance(sink, SinkFile):
            parts.append(f"{strfmt_td(dt.timedelta(seconds=sink.cur_time()))} / {strfmt_td(dt.timedelta(seconds=sink.tot_time()))}")
        return parts

    def start_console(self, show=None, stream=None):
        """Show the line on the terminal while playing (`show` None: only when stderr is a terminal)"""
        if self.console is None:
            self.console = ConsoleLine(self, show, stream).__enter__()

    def stop_console(self):
        console, self.console = self.console, None
        if console is not None:
            console.__exit__(None, None, None)

    def start_stream(self):
        if self.CONSOLE_STATUS and not self.no_status:
            self.start_console()
        self.thread = threading.Thread(target=self._stream, name="stream", daemon=True)
        self.thread.start()

    QUIT_WAIT = 3.0 # [s] the stream thread gets to finish its block (a radio read waits at most 2 s) before the sink closes

    def quit(self):
        self.running = False
        self.playing = False
        self.stop_console()
        if self.scpi is not None:
            self.scpi.stop()
            self.scpi = None
        if self.vxi11 is not None:
            self.vxi11.stop()
            self.vxi11 = None
        if self.hislip is not None:
            self.hislip.stop()
            self.hislip = None
        t = self.thread
        if t is not None and t is not threading.current_thread() and t.is_alive():
            t.join(timeout=self.QUIT_WAIT) # closing the radio under a read in progress would fail that read
        try:
            self.sink.close() # a radio on a server is detached from, not left streaming
        except Exception as e:
            self.log.warning("closing the sink: %s", e)

