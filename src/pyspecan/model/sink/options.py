"""The options that name a radio: pysdrlib's (`pysdrlib.options.add_device_args`: --remote, --serial, --label, --init,
--arg) with `-d` as well, and read into what the sink opens

pysdrlib's takes one flag for the radio, and opens it itself; the sink opens it by its own rules (a known server, what a
server can do nearest to what was asked, reconnecting), so this adds the flags and `request` reads what they say:

    request({"device": "hackrf", "remote": "radiohost", "serial": "12"})
        -> Request(target="radiohost/hackrf", serial="12", label=None, init={}, open_args={})
"""
from dataclasses import dataclass, field

from pysdrlib import options as _options
from pysdrlib import targets as _targets

DEVICE_HELP = ("radio to use, as --list shows: a driver (uhd, hackrf@<serial>), 'auto' or nothing for the first one found, or "
               "one on a pysdrlib server: radiohost/ (it picks), radiohost/hackrf-0 (one it hosts), radiohost/hackrf (open a "
               "new one), radiohost:5556/hackrf@<serial> (one attached to it); tcp://host:port works too")

def add_device_args(parser):
    """-d/--device and, as pysdrlib's `add_device_args`, --remote, --serial, --label, --init and --arg"""
    parser.add_argument("-d", "--device", default=None, help=DEVICE_HELP)
    parser.add_argument("--remote", default=None, metavar="SERVER",
                        help="the radio is on this pysdrlib server (host, host:port or an endpoint): --remote radiohost -d hackrf is -d radiohost/hackrf")
    parser.add_argument("--serial", default=None, help="which unit of the driver, as --list shows")
    parser.add_argument("--label", default=None, help="which radio: one whose label contains this, as --list shows")
    parser.add_argument("--init", action="append", default=[], metavar="KEY=VALUE", help="device constructor argument (repeatable)")
    parser.add_argument("--arg", action="append", default=[], metavar="KEY=VALUE", help="argument to the device's open() (repeatable)")

@dataclass(frozen=True)
class Request:
    """The radio asked for: `target` the device with --remote folded in (None: not named), the unit by `serial` or `label`,
    and the settings of --init and --arg"""
    target: str | None = None
    serial: str | None = None
    label: str | None = None
    init: dict = field(default_factory=dict)
    open_args: dict = field(default_factory=dict)

def request(kwargs: dict) -> Request:
    """What the options of `add_device_args` (as a dict of their values) ask for. Raises ValueError saying which is wrong"""
    name, serial, remote = kwargs.get("device"), kwargs.get("serial"), kwargs.get("remote")
    try:
        init = dict(_options.parse_setting(i) for i in kwargs.get("init") or ())
        open_args = dict(_options.parse_setting(a) for a in kwargs.get("arg") or ())
    except ValueError as e:
        raise ValueError(f"--init / --arg: {e}") from None
    if remote is not None:
        if _targets.is_target(name) and "/" in name:
            raise ValueError("with --remote, name the radio on that server (-d hackrf), not a target")
        device, _, unit = (name or "").partition("@")
        serial = serial if serial is not None else unit or None
        try:
            name = _targets.format_target(_targets.endpoint(remote), device or None, serial if device else None)
        except ValueError as e:
            raise ValueError(f"--remote: {e}") from None
    return Request(name, serial, kwargs.get("label"), init, open_args)
