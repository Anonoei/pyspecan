"""Listening: the demodulated audio of a block to the speakers (the optional sounddevice package) or to a WAV file

The controller feeds `Listener` every block it reads. It follows the tuning: a retune or another sample rate rebuilds the
demodulator at the same frequency, and a frequency that has left the span stops it, saying so.
"""
import wave
from collections import deque

import numpy as np

from ..measure import audio


class WavOutput:
    def __init__(self, path, rate: int):
        self.path = str(path)
        self.file = wave.open(self.path, "wb")
        self.file.setnchannels(1)
        self.file.setsampwidth(2)
        self.file.setframerate(rate)
        self.seconds = 0.0
        self.rate = rate

    def write(self, a: np.ndarray):
        self.file.writeframes((np.clip(a, -1, 1) * 32767).astype("<i2").tobytes())
        self.seconds += len(a) / self.rate

    def close(self):
        self.file.close()

class SpeakerOutput:
    """The default sound device through sounddevice's callback stream, fed from a queue. A block that comes when the queue is
    over `MAX_SECONDS` long is dropped, so a slow sound card cannot make the display wait or the delay grow"""
    MAX_SECONDS = 1.0

    def __init__(self, rate: int, device=None):
        try:
            import sounddevice  # pyright: ignore[reportMissingImports] -- optional: the audio extra
        except ImportError:
            raise ValueError("speaker output needs the sounddevice package: pip install \"pyspecan[audio]\" "
                             "(or listen to a WAV file: listen am 100M 10k out.wav)") from None
        self.rate = rate
        self.queue: deque[np.ndarray] = deque()
        self.queued = 0
        self.dropped = 0
        self.path = "the speakers"
        self.stream = sounddevice.OutputStream(samplerate=rate, channels=1, dtype="float32", callback=self._pull, device=device)
        self.stream.start()

    def _pull(self, out, frames, _time, _status):
        out[:] = 0.0
        pos = 0
        while pos < frames and self.queue:
            head = self.queue[0]
            take = min(len(head), frames - pos)
            out[pos:pos + take, 0] = head[:take]
            pos += take
            if take == len(head):
                self.queue.popleft()
            else:
                self.queue[0] = head[take:]
            self.queued -= take

    def write(self, a: np.ndarray):
        if self.queued > self.MAX_SECONDS * self.rate:
            self.dropped += len(a)
            return
        self.queue.append(np.asarray(a, dtype=np.float32))
        self.queued += len(a)

    def close(self):
        self.stream.stop()
        self.stream.close()

class Listener:
    def __init__(self, mode: str, freq: float | None, bw: float | None, output):
        self.mode, self.freq, self.bw, self.out = mode.upper(), freq, bw, output
        self.demod: audio.Demodulator | None = None

    def feed(self, x: np.ndarray, fs: float, cf: float):
        freq = cf if self.freq is None else self.freq
        offset = freq - cf
        d = self.demod
        if d is None or d.fs != fs or abs(d.offset - offset) > 0.5:
            self.demod = d = audio.Demodulator(self.mode, fs, offset, self.bw) # raises when the frequency is not in the span
        self.out.write(d.process(x))

    def close(self):
        self.out.close()
