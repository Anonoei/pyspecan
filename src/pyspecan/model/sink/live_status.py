"""What the views are told about the radio: `SinkLive`'s mixin for its status (control, locks, temperature, rate limit, overload),
its antenna ports and its controls (`radio_options`). It uses what `SinkLive` holds (`dev`, `clip`, `_opts`, ...); nothing here is
used on its own."""
import math
import time
from typing import TYPE_CHECKING, Any

from pysdrlib import units as _units

from ...utils.notes import asked_note
from ...utils.when import inactive
from . import radio_options
from .radios import addresses, radio_antennas, radio_choices


class RadioStatus:
    __slots__ = ()
    if TYPE_CHECKING: # what SinkLive (and Sink) hold, which this uses
        def __getattr__(self, name: str) -> Any: ...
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

    def inverted(self) -> bool:
        """The radio's spectrum comes mirrored on the port in use (a converter with its LO above the signal), and pysdrlib's
        read puts it right (`spectrum_inversion`, unless turned off)"""
        try:
            return bool(self.dev.get_rx_inverted(self.channel)) and bool(self.dev.spectrum_inversion)
        except Exception:
            return False

    # --- antennas --- #
    def antennas(self) -> list[dict]:
        """The receive antenna ports the radio has: [{port, antenna, label, selected, inverted}]. `antenna` says what is fitted
        on the port when the operator described it (pysdrlib server --frontends), [] when the radio has just the one. With
        several ports "auto" comes first (the default: the port best at each frequency, the one in use in its label), and is
        the one selected until a port is chosen"""
        ports = radio_antennas(self.dev, self.channel)
        if len(ports) < 2:
            return ports
        now = next((a["port"] for a in ports if a["selected"]), None)
        auto = {"port": "auto", "antenna": "", "selected": self.antenna_auto, "inverted": False,
                "label": "auto" + (f" ({now})" if now else "")}
        return [auto, *({**a, "selected": a["selected"] and not self.antenna_auto} for a in ports)]

    def status(self) -> dict:
        """What the views show about the radio"""
        control = "local" if not self.remote else ("controlling" if self.controlling else "watching")
        if self.dev is None:
            control = "none"
        return {
            "control": control, "device": self.name, "server": self.server, "id": self.dev.id if self.dev is not None else None,
            **self.live_status(),
            "can_claim": self.remote and not self.controlling, "inverted": self.inverted(),
            "antennas": self.antennas(), "antenna": self.get_antenna(), "antenna_auto": self.antenna_auto,
            "max_rate": self.max_rate(), "hardware": (hw := self.hardware()), "hardware_text": hardware_text(hw),
            "options": self.options(),
        }

    def max_rate(self) -> float | None:
        """The highest sample rate to count on from the radio with the channels it streams now (`caps.max_rate`), None when it is
        not known or there is no radio"""
        caps = getattr(self.dev, "caps", None)
        if caps is None:
            return None
        try:
            return caps.max_rate(len(self._streamed()))
        except Exception as e: # a radio that cannot say has no limit to warn of
            self.log.debug("max_rate: %s", e)
            return None

    def rate_warning(self, fs: float | None = None) -> str:
        """What the radio cannot do at the rate shown, or at `fs` (empty: nothing). Past `max_rate` it loses samples: an RTL-SDR over 2.56 MS/s,
        a B210 with two channels streaming over half its rate"""
        top, fs = self.max_rate(), self.get_fs() if fs is None else fs
        if top is None or fs is None or fs <= top * (1 + 1e-9):
            return ""
        channels = len(self._streamed())
        return (f"{_units.format(fs, 'Hz')} is over the {_units.format(top, 'Hz')} {self.name} can keep up with"
                + (f" streaming {channels} channels" if channels > 1 else "") + ": expect lost samples")

    def hardware(self) -> dict | None:
        """The radio's own account of itself (`Device.status`): its clock source, locks, temperature, time, when its transmitter
        was calibrated and its settings; None without a radio, or one that cannot say"""
        if self.dev is None:
            return None
        try:
            return self.dev.status()
        except Exception as e:
            self.log.debug("status: %s", e)
            return None

    def live_status(self) -> dict:
        """What changes block to block: how far behind, samples lost (by the radio) and skipped (to show the newest), the radio's
        clock at the last block (radios that keep one), the recording"""
        return {"lag": round(self.lag, 3), "skipped": self.skipped, "dropped": self.dropped, "hw_time": self.hw_time,
                "clip": round(self.clip, 6), "peak_dbfs": None if self.peak <= 0 else round(20 * math.log10(self.peak), 1),
                "channel": self.channel, "gain_db": self.gain_db, "overload": self.overload(), "idle": bool(self._idle),
                "recording": self.recording(), "record_error": self.record_error, "gapless": self.gapless,
                "unlocked": "; ".join(self.unlocked.values()), "rate_warning": self.rate_warning(), "overloads": self.overloads, "servers": self.servers_seen,
                "events": [{"time": t, "kind": k, "detail": d} for t, k, d in list(self.events)[-5:]]}

    def radios(self, here: str = "this machine") -> list[dict]:
        """Radios that can be chosen: [{label, target}], those attached here (`here`: what a view calls where pyspecan runs)
        and the servers'. With one open, "none" is last: close it and use none"""
        found = radio_choices(addresses(self.server, self.servers, self.advertised), here, self.local)
        if self.dev is not None:
            found.append({"label": "none (close the radio)", "target": "none"})
        return found

    def options(self) -> list[dict]:
        """The radio's controls for a view (`radio_options.options`), as of at most OPTIONS_TTL s ago, or since the last change made here"""
        now = time.monotonic()
        if self._opts is None or now - self._opts[0] > self.OPTIONS_TTL:
            found = [{**o.json(), **radio_options.placement(o.key)} for o in radio_options.options(self)]
            values = {o["key"]: o["value"] for o in found}
            labels = {o["key"]: o["label"] for o in found}
            for o in found:
                if o["key"] in self._notes:
                    o["note"] = self._notes[o["key"]]
            for o in found: # what a view greys out, and why
                why = inactive(o.get("when"), values, labels)
                if why:
                    o["inactive"] = why
            self._opts = (now, found)
        return self._opts[1]

    def set_option(self, key: str, value):
        """Set one of the radio's controls (`radio_options`): returns what the radio chose. A change of tuning follows it"""
        try:
            got = radio_options.apply(self, key, value)
            note = asked_note(_number(value), got, lambda v: f"{v:.6g}") if isinstance(got, (int, float)) and not isinstance(got, bool) else None
            if note:
                self._notes[key] = note
            else:
                self._notes.pop(key, None)
            if key == "bandwidth":
                self._bandwidth = str(value).strip() or None
        finally:
            self._opts = self._cal = self._offset = None
        self._adopt_tuning() # a reference error or clock moves what it is tuned to
        return got


def _number(value):
    """A value as given (a number, `30`, `3k`, `2.4 GHz`) as a float, None for what is not one"""
    try:
        return float(value)
    except (TypeError, ValueError):
        try:
            return float(_units.parse_hz(value))
        except Exception:
            return None


def hardware_text(hw: dict | None) -> str:
    """One line of what `Device.status` says about the radio: the clock, whether the reference and the LO are locked, the temperature
    and when the transmitter was calibrated (what it has no meaning for is left out)"""
    if not hw:
        return ""
    parts = []
    if hw.get("clock_source"):
        parts.append(f"clock {hw['clock_source']}")
    for key, label in (("ref_locked", "reference"), ("lo_locked", "LO")):
        if hw.get(key) is None or (key == "ref_locked" and hw.get("clock_source") == "internal"): # an internal clock has no reference to lock to
            continue
        parts.append(f"{label} {'locked' if hw[key] else 'NOT LOCKED'}")
    if hw.get("temperature") is not None:
        parts.append(f"{hw['temperature']:.0f} °C")
    if hw.get("tx_calibrated") is not None:
        parts.append(f"transmitter calibrated at {_units.format(hw['tx_calibrated'], 'Hz')}")
    return " · ".join(parts)
