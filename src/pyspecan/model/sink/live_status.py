"""What the views are told about the radio: `SinkLive`'s mixin for its status (control, locks, temperature, rate limit, overload),
its antenna ports and its controls (`radio_options`). It uses what `SinkLive` holds (`dev`, `clip`, `_opts`, ...); nothing here is
used on its own."""
import math
from typing import TYPE_CHECKING, Any

import pysdrlib

from ...utils.when import inactive
from . import radio_options
from .radios import radio_choices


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
        """The receive antenna ports the radio has: [{port, antenna, label, selected, inverted}], pysdrlib's `rx_antenna_info`:
        `antenna` says what is fitted on the port when the operator described it (pysdrlib server --frontends), [] when the
        radio has just the one and nothing is said of it. With several ports "auto" comes first, its label naming the port in use"""
        if self.dev is None:
            return []
        try:
            info = self.dev.rx_antenna_info(self.channel, auto=True)
        except Exception as e:
            self.log.debug("rx_antenna_info: %s", e)
            return []
        now = self.get_antenna()
        return [{"port": a["port"] or "", "antenna": pysdrlib.format_antenna(a["antenna"]) if a["antenna"] else "",
                 "label": a["label"] + (f" ({now})" if a["port"] == "auto" and now else ""),
                 "selected": bool(a["port"]) and bool(a["selected"]), "inverted": a["inverted"]}
                for a in info if a["port"] or a["antenna"] or a["inverted"]]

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
            "max_rate": self.max_rate(), "hardware": (hw := self.hardware()), "hardware_text": self.dev.describe_status(hw) if hw and self.dev is not None else "",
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
        """What the radio cannot do at the rate shown, or at `fs` (empty: nothing), in pysdrlib's words: past `max_rate` it loses
        samples (an RTL-SDR over 2.56 MS/s, a B210 with two channels streaming over half its rate)"""
        fs = self.get_fs() if fs is None else fs
        if self.dev is None or fs is None:
            return ""
        try:
            return self.dev.rate_warning(fs, len(self._streamed()))
        except Exception as e: # a radio that cannot say has no limit to warn of
            self.log.debug("rate_warning: %s", e)
            return ""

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
                "unlocked": "; ".join(self.unlocked.values()), "rate_warning": self.rate_warning(), "overloads": self.overloads, "radios_seen": self.radios_seen,
                "events": [{"time": t, "kind": k, "detail": d} for t, k, d in list(self.events)[-5:]]}

    def radios(self, here: str = "this machine") -> list[dict]:
        """Radios that can be chosen: [{label, target}], those attached here (`here`: what a view calls where pyspecan runs)
        and the servers'. With one open, "none" is last: close it and use none"""
        found = radio_choices(self._watching_radios(), here)
        if self.dev is not None:
            found.append({"label": "none (close the radio)", "target": "none"})
        return found

    def options(self) -> list[dict]:
        """The radio's controls for a view (`radio_options.options`), asked of it again when one was set (pysdrlib's
        `get_controls_revision`)"""
        try:
            rev = self.dev.get_controls_revision() if self.dev is not None else 0
            self._read_options(rev)
        except Exception as e: # a radio or server that is gone: what it last had, and the views still get the rest
            self.log.debug("controls: %s", e)
        return [] if self._opts is None else self._opts[1]

    def _read_options(self, rev):
        if self._opts is None or self._opts[0] != rev:
            found = [_control_json(o) for o in radio_options.options(self)]
            values = {o["key"]: o["value"] for o in found}
            labels = {o["key"]: o["label"] for o in found}
            for o in found:
                if o["key"] in self._notes:
                    o["note"] = self._notes[o["key"]]
            for o in found: # what a view greys out, and why
                why = inactive(o.get("when"), values, labels)
                if why:
                    o["inactive"] = why
            self._opts = (rev, found)

    def take_controls_news(self) -> bool:
        """Was a control of a radio on a server set since last asked (pysdrlib's `on_event`, read by us or not)"""
        r, self._controls_news = self._controls_news, False
        return r

    def follow_controls(self):
        """Its controller changed something while nothing is read here: take the tuning it has now"""
        if self.dev is not None and self.remote and not self.controlling:
            try:
                self._adopt_tuning()
            except Exception as e: # (the next block read says what is wrong)
                self.log.debug("following the radio: %s", e)

    def set_option(self, key: str, value):
        """Set one of the radio's controls (`radio_options`): returns what the radio chose. A change of tuning follows it"""
        try:
            got = radio_options.apply(self, key, value)
            if key == "bandwidth":
                self._bandwidth = str(value).strip() or None
        finally:
            self._opts = self._cal = self._offset = None
        self._adopt_tuning() # a reference error or clock moves what it is tuned to
        return got


def _control_json(control) -> dict:
    """A `pysdrlib.controls.Control` as a view takes it: plain strings and lists (its group and `when` come as enums and a tuple)"""
    out = control.json()
    out["group"] = str(out["group"])
    if out.get("when"):
        out["when"] = [v if isinstance(v, bool) else str(v) for v in out["when"]]
    return out
