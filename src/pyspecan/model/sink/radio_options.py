"""The receive controls of a radio beyond tuning: pysdrlib's (`pysdrlib.controls`, built from `Device.caps`, so no driver
is named here), with this program's own beside them. `options(sink)` is what a view shows, `apply(sink, key, value)` is
what it does, both on a live sink:

    options(sink)  -> [Control("gain", "Gain", "text", "0.50"), Control("gain:LNA", "LNA gain", "number", 16.0, unit="dB", ...),
                       Control("bandwidth", "Filter", "number", None, unit="Hz", ...), Control("dc", "DC correction", "bool", True), ...]
    apply(sink, "gain", "auto")                  # pysdrlib's search: the least gain with about the best SNR
    apply(sink, "bandwidth", "1.5M")

pysdrlib's keys (`pysdrlib.controls` lists them with what each takes): `gain`, `gain:<STAGE>`, `gain_mode`, `headroom_db`,
`bandwidth`, `antenna` (the views show it in their antenna picker, not with these), `lo_offset`, `ppm`, `clock`, `set:<name>`
(bias-T is `set:bias_t`), `spectrum_inversion` and `dc`. This program's: `channel` (which receive channel is shown, for a
radio with several), `pair` (another received together with it) and `gain_b` (its gain).
"""
from pysdrlib import controls as _controls
from pysdrlib import units as _units
from pysdrlib.controls import Control

SHOWN_ELSEWHERE = ("antenna",) # pysdrlib's controls the views show apart (the antenna picker)
GROUP_ORDER = ("Tuning", "Gain", "Clock", "DDC", "Corrections", "Radio") # pysdrlib's `controls.Group`, as a view orders them


def options(sink) -> list[Control]:
    """The controls the radio has, with their values (empty without a radio)"""
    dev = sink.dev
    if dev is None:
        return []
    found, ch = [], sink.channel
    count = sink.channels()
    if count > 1 and sink.group is None: # (a group receives on channel 0 of each)
        found.append(Control("channel", "Channel", "choice", str(ch), choices=tuple(str(i) for i in range(count)), group="Tuning",
                             doc="which of the radio's receive channels is shown: its gain, filter, antenna and levels are that channel's"))
        found.append(Control("pair", "Second channel", "choice", "off" if sink.pair is None else str(sink.pair),
                             choices=("off", *(str(i) for i in range(count) if i != ch)), group="Tuning", advanced=True,
                             doc="receive another channel together with this one, at the same instants: the Dual Gain and Cross Spectrum plots compare them"))
        if sink.pair is not None:
            try:
                gain_b = f"{dev.get_rx_gain(channel=sink.pair):.2f}"
            except Exception: # a value that cannot be read back is shown as not set
                gain_b = None
            found.append(Control("gain_b", "Second channel gain", "text", gain_b, group="Gain", when=("gain_mode", "manual"),
                                 doc="the second channel's gain, like Gain: auto, auto-clip, a fraction of the range (0-1) or decibels (30dB). Dual Gain wants it lower than the first"))
    found += [c for c in _controls.controls(dev, ch) if c.key not in SHOWN_ELSEWHERE]
    return found


# what a control depends on is set before it when a state is recalled: the channels, then a stage (which only takes in manual mode)
APPLY_ORDER = {"channel": 0, "pair": 1, "gain_mode": 2, "headroom_db": 3, "set:ddc": 4, "lo_offset": 5} # (the offset needs the converter on)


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
    if key == "antenna": # through the sink, which takes the frequency the port gives
        return sink.set_antenna(text)
    sink._need_control()
    if key == "gain_b":
        if sink.pair is None:
            raise ValueError("no second channel: set pair first")
        return dev.set_rx_gain(_units.parse_gain(text), channel=sink.pair, flush=True)
    got, note = _controls.apply_noted(dev, key, value, channel=ch)
    if note: # what the radio made of a number, shown beside the control
        sink._notes[key] = note
    else:
        sink._notes.pop(key, None)
    if key == "gain" or key.startswith("gain:") or key == "gain_mode":
        sink.gain_frac = dev.get_rx_gain(channel=ch)
        sink.forget_gain()
    return got
