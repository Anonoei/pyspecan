"""Reading blocks and showing them: one step or tick at a time, and the thread that plays"""
import sys
import threading
import time


class PlaybackMixin:
    """Playback of a Controller: `step` (one block, any direction), `tick` (the next while playing), the stream thread"""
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

