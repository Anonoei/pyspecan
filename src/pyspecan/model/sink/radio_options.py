"""The receive controls of a radio beyond tuning, as the device says it has them

pysdrlib's `Device.caps` lists what a radio can do (gain stages and modes, analog filters, clock sources, its own
settings), so the controls are built from that and no driver is named here. `options(sink)` is what a view shows,
`apply(sink, key, value)` is what it does, both on a live sink:

    options(sink)  -> [Option("gain", "Gain", "text", "0.5"), Option("gain:LNA", "LNA gain", "number", 16.0, unit="dB", ...),
                       Option("bandwidth", "Filter", "number", None, unit="Hz", ...), Option("dc", "DC correction", "bool", True), ...]
    apply(sink, "gain", "auto")                  # pysdrlib's find_gain: the highest gain that does not clip
    apply(sink, "bandwidth", "1.5M")

Keys: `gain` (a fraction of the range, `30dB` or `auto`, as `pysdrlib.units.parse_gain` reads it), `gain:<STAGE>` (dB),
`gain_mode`, `bandwidth` (Hz, empty: the sample rate), `channel` (which receive channel is shown, for a radio with several), `pair` (another received together with it) and `gain_b` (its gain), `ppm` (the reference's error), `clock`, `bias_t`, `dc` (DC offset
removal, `Device.dc_correction`) and `set:<name>` for each of the device's own settings.
"""
from dataclasses import asdict, dataclass

from pysdrlib import Device as _Device
from pysdrlib import units as _units


@dataclass(frozen=True)
class Option:
    """One control. kind: `number` (min, max, step, unit), `bool`, `choice` (choices) or `text`. value: what it is now
    (None: not set, the device decides)"""
    key: str
    label: str
    kind: str
    value: object
    choices: tuple | None = None
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str = ""
    doc: str = ""

    def json(self) -> dict:
        """What a view gets: the fields that say something (`key` and `value` always)"""
        return {k: v for k, v in asdict(self).items() if k in ("key", "value") or v not in (None, "")}


def _kind(setting) -> str:
    if setting.choices is not None:
        return "choice"
    return {bool: "bool", int: "number", float: "number"}.get(setting.kind, "text")


def options(sink) -> list[Option]:
    """The controls the radio has, with their values (empty without a radio)"""
    dev = sink.dev
    if dev is None:
        return []
    caps, found, ch = dev.caps, [], sink.channel
    def add(*args, **kwargs):
        found.append(Option(*args, **kwargs))
    def safe(read, default=None):
        try:
            return read()
        except Exception: # a value that cannot be read back is shown as not set
            return default
    count = sink.channels()
    if count > 1:
        add("channel", "Channel", "choice", str(ch), choices=tuple(str(i) for i in range(count)),
            doc="which of the radio's receive channels is shown: its gain, filter, antenna and levels are that channel's")
        add("pair", "Second channel", "choice", "off" if sink.pair is None else str(sink.pair),
            choices=("off", *(str(i) for i in range(count) if i != ch)),
            doc="receive another channel together with this one, at the same instants: the Dual Gain and Cross Spectrum plots compare them")
        if sink.pair is not None:
            add("gain_b", "Second channel gain", "text", safe(lambda: f"{dev.get_rx_gain(channel=sink.pair):.2f}"),
                doc="the second channel's gain, like Gain: auto, a fraction of the range (0-1) or decibels (30dB). Dual Gain wants it lower than the first")
    stages = dev.rx_gain_stages(ch)
    add("gain", "Gain", "text", None if sink.gain_frac is None else f"{sink.gain_frac:.2f}",
        doc="auto (the highest gain that does not clip), a fraction of the range (0-1) or decibels (30dB)")
    for name, stage in stages.items():
        if len(stages) > 1 or stage.max > stage.min:
            add(f"gain:{name}", f"{name} gain", "number", safe(lambda n=name: dev.get_rx_gain_db(n, channel=ch)),
                min=stage.min, max=stage.max, step=stage.step or None, unit="dB")
    modes = dev.rx_gain_modes(ch)
    if len(modes) > 1:
        add("gain_mode", "Gain mode", "choice", safe(lambda: dev.get_rx_gain_mode(ch), modes[0]), choices=tuple(modes),
            doc="auto: the receiver sets its own gain (AGC)")
    ranges = caps.bandwidths["rx"]
    if ranges:
        add("bandwidth", "Filter", "number", safe(lambda: dev.get_rx_bandwidth(ch)), min=min(r.lo for r in ranges),
            max=max(r.hi for r in ranges), unit="Hz", doc="the analog filter, the narrowest that is at least this wide (empty: the sample rate)")
    add("ppm", "Reference error", "number", safe(lambda: dev.get_freq_correction(ch), 0.0), unit="ppm",
        doc="the error of the radio's reference clock: frequencies and rates are corrected by it")
    if caps.clock_sources:
        add("clock", "Clock", "choice", safe(dev.get_clock_source), choices=tuple(caps.clock_sources),
            doc="the reference clock source")
    if _has_bias_t(dev):
        add("bias_t", "Bias-T", "bool", sink.bias_t, doc="power on the antenna connector, for an LNA or LNB: only where what is connected takes DC")
    for name, setting in caps.settings.items():
        value = safe(lambda n=name: dev.get_setting(n, channel=ch), setting.default)
        add(f"set:{name}", _label(name), _kind(setting), value,
            choices=tuple(setting.choices) if setting.choices is not None else None, doc=setting.doc)
    add("dc", "DC correction", "bool", bool(dev.dc_correction),
        doc="remove the receiver's DC offset (the spike at the center, a slow running mean) from what it delivers, here: recordings and the kept buffer have it removed too, turn it off to keep the raw samples. A radio may also "
        "correct it in its hardware: that is its own setting below (DC offset auto)")
    return found


_ACRONYMS = {"dc": "DC", "iq": "IQ", "rf": "RF", "if": "IF", "bb": "BB", "agc": "AGC", "lna": "LNA", "pps": "PPS", "gpio": "GPIO"}

def _label(name: str) -> str:
    """`dc_offset_auto` -> `DC offset auto`"""
    words = [_ACRONYMS.get(w, w) for w in name.split("_")]
    return " ".join(words)[:1].upper() + " ".join(words)[1:]


def _has_bias_t(dev) -> bool:
    """A driver that implements it (a radio on a server is asked: it says so when its radio has none)"""
    cls = type(dev)
    return cls._set_bias_t is not _Device._set_bias_t or cls.set_bias_t is not _Device.set_bias_t


def show(value) -> str:
    """A control's value as text for a status line: on / off, a number without trailing digits"""
    return "" if value is None else "on" if value is True else "off" if value is False else f"{value:g}" if isinstance(value, float) else str(value)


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
    if key == "dc": # what is read from the radio, on the machine running this
        sink.dc_block = _bool(value)
        dev.dc_correction = sink.dc_block
        return sink.dc_block
    if key == "channel":
        return sink.set_channel(int(text))
    if key == "pair":
        return sink.set_pair(text)
    sink._need_control()
    ch = sink.channel
    if key == "gain_b":
        if sink.pair is None:
            raise ValueError("no second channel: set pair first")
        return dev.set_rx_gain(_units.parse_gain(text), channel=sink.pair, flush=True)
    if key == "gain":
        got = dev.set_rx_gain(_units.parse_gain(text), channel=ch, flush=True)
        sink.gain_frac = dev.get_rx_gain(channel=ch)
        return got
    if key.startswith("gain:"):
        got = dev.set_rx_gain_db(float(text), stage=key[5:], channel=ch, flush=True)
        sink.gain_frac = dev.get_rx_gain(channel=ch)
        return got
    if key == "gain_mode":
        return dev.set_rx_gain_mode(str(text), channel=ch)
    if key == "bandwidth":
        return dev.set_rx_bandwidth(None if text in (None, "", "auto") else _units.parse_hz(text), channel=ch)
    if key == "ppm":
        return dev.set_freq_correction(float(text), channel=ch)
    if key == "clock":
        return dev.set_clock_source(str(text))
    if key == "bias_t":
        dev.set_bias_t(_bool(value))
        sink.bias_t = _bool(value)
        return sink.bias_t
    if key.startswith("set:"):
        name = key[4:]
        spec = dev.caps.settings.get(name)
        if spec is None:
            raise ValueError(f"the radio has no setting {name!r} (it has {', '.join(dev.caps.settings) or 'none'})")
        return dev.set_setting(name, _bool(value) if spec.kind is bool else text, channel=ch)
    raise ValueError(f"unknown radio option {key!r}")


def _bool(value) -> bool:
    if isinstance(value, str):
        low = value.strip().lower()
        if low not in ("1", "0", "on", "off", "true", "false", "yes", "no"):
            raise ValueError(f"expected on or off, not {value!r}")
        return low in ("1", "on", "true", "yes")
    return bool(value)
