"""What is done with the radio's samples besides showing them: `SinkLive`'s mixin for recording to a file, sweeping across
frequencies and transmitting a stimulus to receive what comes back. It uses what `SinkLive` holds (`dev`, `recorder`, ...);
nothing here is used on its own."""
import time
from typing import TYPE_CHECKING, Any

import numpy as np
import pysdrlib


class RadioCapture:
    __slots__ = ()
    if TYPE_CHECKING: # what SinkLive (and Sink) hold, which this uses
        def __getattr__(self, name: str) -> Any: ...
    # --- recording --- #
    def start_record(self, path, note: str | None = None) -> str:
        """Write every sample received from now on to `path`: a SigMF recording (format cf32), or the samples in the format
        its extension names (.cfile, .cs16, .cu8...) with their SigMF metadata beside them (cap.cu8.sigmf-meta). It keeps
        how the radio received (pysdrlib's `get_rx_context`). `note` is what the recording says it is. Returns the path of
        the samples"""
        from pysdrlib import FileSink
        self._need_device()
        if self.recorder is not None:
            raise ValueError(f"already recording to {self.recorder.path}")
        sink = FileSink(str(path), scale=True, clip=True, rate=self._Fs, freq=self._cf, hw=self.dev.id or self.name,
                        context=self.dev.get_rx_context(self.channel), description=note)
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
            if self.recorder is not None:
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
    def tune_range(self) -> tuple[float, float] | None:
        """The lowest and highest frequency over the air the radio tunes (pysdrlib's `get_rx_freq_range`), as of at most
        OPTIONS_TTL s ago; None when it does not say, or has just the one (a shared memory stream is its publisher's)"""
        now = time.monotonic()
        if self._reach is None or now - self._reach[0] > self.OPTIONS_TTL:
            try:
                ranges = self.dev.get_rx_freq_range(self.channel) # sorted
                lo, hi = float(ranges[0].lo), float(ranges[-1].hi)
                got = (lo, hi) if hi > lo else None
            except Exception: # a device that can't say holds nothing back
                got = None
            self._reach = (now, got)
        return self._reach[1]

    def sweep_channel(self) -> int | None:
        """Another receive channel that tunes on its own (`caps.shared["freq"]` is "channel": most radios' channels share a
        synthesizer), which a sweep can use while the channel being streamed keeps streaming; None when there is none"""
        try:
            caps = self.dev.caps
            if caps.shared.get("freq") != "channel" or self.group is not None:
                return None
            others = [c for c in range(int(caps.channels.get("rx", 1) or 1)) if c not in (self.channel, self.pair)]
        except Exception:
            return None
        return others[0] if others else None

    def _carry(self, channel: int):
        """Have a running stream carry `channel` too: pysdrlib sweeps only a channel that streams. It stays carried (a
        restart for each sweep would gap the channel shown) until another channel or pair is chosen"""
        if not self.dev.state["rx"] or channel in self.dev.rx_channels: # a stopped one: pysdrlib's sweep starts and stops it
            return
        old, self.aside = self.aside, channel
        try:
            self.dev.stop_rx()
            self.dev.start_rx(channels=self._streamed())
        except Exception:
            self.aside = old
            if not self.dev.state["rx"]:
                self.dev.start_rx(channels=self._streamed())
            raise
        finally:
            self._next_index = None

    def _set_up(self, channel: int) -> float | None:
        """Ready the channel a sweep borrows: the antenna chosen as on the channel shown ("auto", or the port of the same
        name), and the gain to sweep at (the shown channel's, None: the radio can't say)"""
        dev = self.dev
        ports = dev.rx_antennas(channel)
        if len(ports) > 1:
            port = "auto" if self.antenna_auto else dev.get_rx_antenna(channel=self.channel)
            if port == "auto" or port in ports:
                dev.set_rx_antenna(port, channel=channel)
        return dev.get_rx_gain(channel=self.channel)

    def sweep(self, freqs, count: int, offset: float = 0.0, aside: bool = False):
        """Tune to each of `freqs` in turn and take `count` samples there, each received after the retune settled:
        [(frequency, samples)], mirrored and DC offset corrected as blocks are. offset: pysdrlib's, the radio's DC spike lands
        that far off the middle. The radio is tuned back after. `swept_clipped` says which steps clipped.
        aside: on another channel (`sweep_channel`), at the gain of the one shown, which is left alone; `swept_cals` then has
        that channel's level calibration at each step"""
        self._need_control()
        if self.recorder is not None and not aside:
            raise ValueError("not while recording: a sweep retunes the radio")
        channel = self.sweep_channel() if aside else self.channel
        if channel is None:
            raise ValueError("no other channel of this radio tunes on its own: sweep on the channel that streams")
        out = []
        self.swept_clipped, self.swept_cals = [], {}
        timeout = max(2.0, 4*count/float(self._Fs))
        try:
            gain = None
            if aside:
                self._carry(channel)
                gain = self._set_up(channel)
            for freq, x, meta in self.dev.sweep(list(freqs), count=int(count), timeout=timeout, meta=True, on_drop="retry", offset=offset, channel=channel, gain=gain): # type: ignore
                if aside:
                    self.swept_cals[float(freq)] = self.level_calibration(channel)
                self.dropped += meta.dropped
                # shifted back by an offset, a sample at full scale is no longer in I or Q alone: its magnitude still is
                level = np.abs(x) if offset else x
                clip = max(float(pysdrlib.clip_fraction(level)), meta.overload or 0.0)
                if clip > self.CLIP_WARN:
                    self.swept_clipped.append((float(freq), clip))
                out.append((float(freq), x))
        except Exception as e:
            if aside:
                raise ValueError(f"sweeping on channel {channel} failed ({type(e).__name__}: {e}): set Sweep on to the streaming channel") from e
            raise
        finally:
            if not aside: # the channel that streams was retuned: back, and the blocks after are not those before
                self.dev.set_rx_freq(self._cf, channel=self.channel, flush=True)
                self._next_index = None
        return out

    def can_transmit(self) -> bool:
        """This program may transmit (--allow-tx) and the radio can"""
        caps = getattr(self.dev, "caps", None)
        return bool(self.allow_tx and caps is not None and caps.channels.get("tx"))

    def stimulate(self, burst, tail: float = 0.01, timeout: float | None = None, clean: bool = False):
        """Transmit `burst` once, at the radio's sample rate and its transmit gain, and receive what comes back: (samples,
        meta) of a read that began before the burst left and ends `tail` seconds after it (the radio's own latency and the
        device under test's delay are inside it). `clean`: the transmitter is calibrated first where the radio can (`set_tx_quality`), at the price of a carrier pulse before the burst. The burst goes out at a time of the radio's clock where it keeps one
        (`caps.timed_tx`), so the delay is the same every time; the receive stream is restarted after. Only with --allow-tx:
        a transmission is the operator's to allow, and the transmitter must be cabled to what it should reach (the amplitude
        and transmit gain are the caller's, and the radio's own `tx` controls)"""
        self._need_control()
        if not self.allow_tx:
            raise ValueError("transmitting is off: start with --allow-tx, with the transmitter cabled to the receiver (or a load)")
        if self.recorder is not None:
            raise ValueError("not while recording: a stimulus restarts the receive stream")
        dev, caps = self.dev, self.dev.caps
        if not caps.channels.get("tx"):
            raise ValueError(f"{self.name} can't transmit" + (" (a pysdrlib server hosts radios that only receive unless it was started with --allow-tx)" if self.remote else ""))
        if dev.state["tx"]:
            raise ValueError("the radio is already transmitting")
        fs, burst = float(self._Fs), np.ascontiguousarray(burst, dtype=np.complex64)
        timeout = timeout or max(2.0, 4 * (len(burst) / fs + tail))
        timed = bool(getattr(caps, "timed_tx", False) and getattr(caps, "timed_start", False))
        lead = 0.02 if timed else 0.05 # [s] the receiver runs before the burst leaves, untimed: for the start to land inside it
        if abs(float(dev.get_tx_sample_rate(0)) - fs) > 1e-6 * fs:
            dev.set_tx_sample_rate(fs, 0)
        quality = "clean" if clean else "quiet"
        if dev.get_tx_quality() != quality:
            dev.set_tx_quality(quality)
        dev.stop_rx()
        try:
            if timed:
                start_rx = dev.get_time() + 0.05
                dev.start_rx(at=start_rx, channels=self._streamed())
                dev.start_tx(at=start_rx + lead)
            else:
                dev.start_rx(channels=self._streamed())
                dev.start_tx()
            dev.write(burst, timeout=timeout)
            dev.stop_tx(drain=True)
            count = int((lead + tail) * fs) + len(burst) + int(0.01 * fs)
            out = dev.read(count, timeout=timeout, meta=True, channel=self.channel)
        finally:
            if dev.state["tx"]:
                dev.stop_tx()
            if dev.state["rx"]:
                dev.stop_rx()
            dev.start_rx(channels=self._streamed())
            self._next_index = None # the blocks after it are not those before
        self.dropped += out[1].dropped
        return out
