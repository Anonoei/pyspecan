"""The receive controls of a radio beyond tuning: pysdrlib's (`pysdrlib.controls`, built from `Device.caps`, so no driver
is named here), with this program's own beside them. `options(sink)` is what a view shows, `apply(sink, key, value)` is
what it does, both on a live sink:

    options(sink)  -> [Control("gain", "Gain", "text", "0.50"), Control("gain:LNA", "LNA gain", "number", 16.0, unit="dB", ...),
                       Control("bandwidth", "Filter", "number", None, unit="Hz", ...), Control("dc", "DC correction", "bool", True), ...]
    apply(sink, "gain", "auto")                  # pysdrlib's search: the least gain with about the best SNR
    apply(sink, "bandwidth", "1.5M")

pysdrlib's keys: `gain` (a fraction of the range, `30dB`, `auto` or `auto-clip`, as `pysdrlib.units.parse_gain` reads it),
`gain:<STAGE>` (dB), `gain_mode`, `bandwidth` (Hz, empty: the radio's choice for the rate), `antenna` (a port, or `auto`:
the best at each frequency; the views show it in their antenna picker, not with these), `ppm` (the reference's error),
`clock`, `set:<name>` for each of the device's own settings (bias-T is `set:bias_t`, where the radio has one),
`spectrum_inversion` (put a mirrored spectrum right, where the radio's chain mirrors it) and `dc` (DC offset removal,
`Device.dc_correction`). This program's: `channel` (which receive channel is shown, for a radio with several), `pair`
(another received together with it), `gain_b` (its gain) and `lo_offset` (Hz, empty or 0: none; for a radio with
pysdrlib's DDC: its `set_rx_lo_offset`).
"""
from pysdrlib import controls as _controls
from pysdrlib import units as _units
from pysdrlib.controls import Control

SHOWN_ELSEWHERE = ("antenna",) # pysdrlib's controls the views show apart (the antenna picker)


def options(sink) -> list[Control]:
    """The controls the radio has, with their values (empty without a radio)"""
    dev = sink.dev
    if dev is None:
        return []
    found, ch = [], sink.channel
    count = sink.channels()
    if count > 1:
        found.append(Control("channel", "Channel", "choice", str(ch), choices=tuple(str(i) for i in range(count)),
                             doc="which of the radio's receive channels is shown: its gain, filter, antenna and levels are that channel's"))
        found.append(Control("pair", "Second channel", "choice", "off" if sink.pair is None else str(sink.pair),
                             choices=("off", *(str(i) for i in range(count) if i != ch)),
                             doc="receive another channel together with this one, at the same instants: the Dual Gain and Cross Spectrum plots compare them"))
        if sink.pair is not None:
            try:
                gain_b = f"{dev.get_rx_gain(channel=sink.pair):.2f}"
            except Exception: # a value that cannot be read back is shown as not set
                gain_b = None
            found.append(Control("gain_b", "Second channel gain", "text", gain_b,
                                 doc="the second channel's gain, like Gain: auto, auto-clip, a fraction of the range (0-1) or decibels (30dB). Dual Gain wants it lower than the first"))
    found += [c for c in _controls.controls(dev, ch) if c.key not in SHOWN_ELSEWHERE]
    if _has_lo_offset(dev, ch):
        found.append(Control("lo_offset", "LO offset", "number", dev.get_rx_lo_offset(ch), unit="Hz",
                             doc="keep the radio's LO this far below the center (negative: above), so its leakage and DC spike are "
                                 "off the center, or out of the band beyond half the sample rate (0: not offset). The radio runs faster"))
    return found


def _has_lo_offset(dev, channel: int) -> bool:
    """The radio has pysdrlib's DDC, which an LO offset needs"""
    try:
        return dev.get_rx_offset_range(channel) is not None
    except Exception: # one that can't say has none to offer
        return False


# what a control depends on is set before it when a state is recalled: the channels, then a stage (which only takes in manual mode)
APPLY_ORDER = {"channel": 0, "pair": 1, "gain_mode": 2}


def apply_order(key: str) -> int:
    """Sort key putting the controls others depend on first (see APPLY_ORDER)"""
    return APPLY_ORDER.get(key, len(APPLY_ORDER))


def apply(sink, key: str, value):
    """Set one control, the radio's answer (what it chose) back. Raises ValueError for a value it does not take, and what the
    radio refuses (not controlled, not supported)"""
    dev = sink.dev
    if dev is None:
        raise ValueError("no radio")
    text = value.strip() if isinstance(value, str) else value
    ch = sink.channel
    if key == "dc": # what is read from the radio, on the machine running this: kept for a radio opened again
        sink.dc_block = _controls.apply(dev, key, value, channel=ch)
        return sink.dc_block
    if key == "spectrum_inversion": # on this machine too
        return _controls.apply(dev, key, value, channel=ch)
    if key == "channel":
        return sink.set_channel(int(text))
    if key == "pair":
        return sink.set_pair(text)
    if key == "antenna": # the sink keeps whether the port is chosen or "auto"
        return sink.set_antenna(text)
    sink._need_control()
    if key == "gain_b":
        if sink.pair is None:
            raise ValueError("no second channel: set pair first")
        return dev.set_rx_gain(_units.parse_gain(text), channel=sink.pair, flush=True)
    if key == "lo_offset":
        hz = 0.0 if text in (None, "", "off") else _units.parse_hz(text) if isinstance(text, str) else float(text)
        return dev.set_rx_lo_offset(hz, channel=ch, flush=True)
    got = _controls.apply(dev, key, value, channel=ch)
    if key == "gain" or key.startswith("gain:"):
        sink.gain_frac = dev.get_rx_gain(channel=ch)
    return got
