"""Finding radios: the servers known, what is attached here and on them, and the text that lists them for people"""
import os

import pysdrlib
from pysdrlib import err as _err
from pysdrlib import targets as _targets
from pysdrlib.base.antennas import format_antenna

from ... import logger

_log = logger.new("radios")

SERVERS_ENV = "PYSPECAN_SERVERS" # known pysdrlib servers when --servers is not given (else pysdrlib's PYSDRLIB_SERVERS)
PROBE_TIMEOUT = 2.0 # [s] a known server has to answer in when looking for a radio, else it is skipped

def parse_servers(value=None) -> list[str]:
    """Known pysdrlib servers as endpoints (pysdrlib's `targets.servers`): 'radiohost, tcp://other:5556' (commas or
    whitespace, or a list); None: $PYSPECAN_SERVERS, else $PYSDRLIB_SERVERS. An entry naming a radio is refused"""
    if value is None:
        value = os.environ.get(SERVERS_ENV) or None
    return _targets.servers(value)

def browse(on_change):
    """A pysdrlib `Browser` listening for servers that announce themselves (zeroconf), calling `on_change(addresses)` with the
    servers there are each time one comes or goes, on its own thread: nobody asks the network again. None without zeroconf
    (pysdrlib[remote]) or when the network can't be listened on: the servers known by name still serve"""
    try:
        from pysdrlib.remote.discovery import Browser
        return Browser(on_change=lambda found: on_change([s["address"] for s in found]))
    except Exception as e:
        _log.warning("not listening for pysdrlib servers: %s", e)
        return None

def remote_target(name):
    """The pysdrlib Target of `name` when it names a server ([server/]device, see pysdrlib.targets), else None"""
    if not name or name == "auto":
        return None
    t = _targets.parse_target(name)
    return t if t.server is not None else None

def addresses(*groups) -> list[str]:
    """Server endpoints (None, one, or lists of them), each once, in order"""
    out = []
    for g in groups:
        for a in ([g] if isinstance(g, str) else g or []):
            if a and _targets.endpoint(a) not in out:
                out.append(_targets.endpoint(a))
    return out


def radio_antennas(dev, channel: int = 0) -> list[dict]:
    """The receive antenna ports of an open `pysdrlib.Device` with what is fitted on each (its rx_antenna_info):
    [{port, antenna, label, selected, inverted}], [] for a lone port with nothing said about it"""
    if dev is None:
        return []
    try:
        info = dev.rx_antenna_info(channel)
    except Exception:
        return []
    out = []
    for a in info:
        port = a["port"] or ""
        text = format_antenna(a["antenna"]) if a["antenna"] else ""
        if not port and not text and not a["inverted"]:
            continue
        out.append({"port": port, "antenna": text, "selected": bool(port) and bool(a["selected"]), "inverted": a["inverted"],
                    "label": port + (f" - {text}" if text and port else text)})
    return out

# --- what radios there are --- #
def discover(servers, local=True, timeout=5.0, errors=None, raise_errors=False) -> list:
    """pysdrlib.discover over these servers (endpoints). errors: a list that gets (server, exception) for each that did
    not answer; raise_errors: raise the first instead"""
    errs = [] if errors is None else errors
    try:
        found = pysdrlib.discover(servers=list(servers), local=local, timeout=timeout, errors=errs, quiet=True)
    except ImportError as exc:
        raise ImportError("using a pysdrlib server needs pyzmq: pip install pysdrlib[remote]") from exc
    if raise_errors and errs:
        raise errs[0][1]
    return found

def choose(radios, address: str, claim: bool) -> str | None:
    """The device to use among what a server has (Radios): with `claim` a hosted one nobody controls, to watch one that
    is receiving (else any hosted one); None when it hosts nothing: the server picks a new radio (ours) to open"""
    hosted = [r for r in radios if r.state == "hosted"]
    if claim:
        free = [r for r in hosted if not r.controlled]
        if free:
            return free[0].id
        if hosted:
            raise _err.Busy(f"every radio on {_targets.short(address)} has a controller: {', '.join(r.id for r in hosted)}")
    elif hosted:
        return next((r for r in hosted if r.receiving), hosted[0]).id
    if radios:
        return None # a new radio opened for us, chosen by the server
    raise _err.NoDevice(f"{_targets.short(address)} hosts no radios and can open none")

def pick_remote(address: str, claim: bool = False, timeout: float = 5.0) -> str | None:
    """The radio to use on a server when none was named (see choose)"""
    address = _targets.endpoint(address)
    return choose(discover([address], local=False, timeout=timeout, raise_errors=True), address, claim)

def _antenna_text(a: dict) -> str:
    """One of a Radio's antennas ({port, name, antenna}) as text: `RX2: ANT500 (Whip / monopole, ...)`"""
    info = a.get("antenna")
    text = format_antenna(info) if info else (a.get("name") or "")
    return " ".join(x for x in (f"{a['port']}:" if a.get("port") else "", text) if x)

def list_devices(address: str | list[str] | None = None, local: bool = True) -> list[str]:
    """Lines describing the radios pyspecan can use, with the -d that picks each: those attached here, and those of
    pysdrlib servers (`address`: one, or a list). A server that does not answer is listed as such. local False: those
    attached here are not looked for"""
    servers = addresses(address)
    errors = []
    found = discover(servers, local=local, timeout=PROBE_TIMEOUT if len(servers) > 1 else 5.0, errors=errors)
    if len(servers) == 1 and errors: # the one server asked about: say why
        raise errors[0][1]
    down = dict(errors)
    here = [r for r in found if r.server is None]
    lines = ["attached to this machine:" if here else f"attached to this machine: {'none' if local else 'not looked for (--no-local)'}"]
    for r in here:
        lines.append(f"  {r.label:<36} -s live -d {r.target}")
        lines += [f"      antenna {_antenna_text(a)}" for a in r.antennas]
    for addr in servers:
        where = _targets.short(addr)
        if addr in down:
            lines.append(f"on the server {where}: not answering ({down[addr]})")
            continue
        radios = [r for r in found if r.server == addr]
        lines.append(f"on the server {where}:" if radios else f"on the server {where}: nothing")
        for r in radios:
            claim = "  [--claim to control]" if r.state == "hosted" and not r.controlled else ""
            lines.append(f"  {r.describe():<60} -s live -d {r.target}{claim}")
            if r.state == "hosted":
                lines += [f"      antenna {_antenna_text(a)}" for a in r.antennas]
    if not servers:
        lines.append(f"a pysdrlib server's radios: --list -d radiohost/, or name servers with --servers / ${SERVERS_ENV} / ${_targets.SERVERS_ENV}")
    return lines

def radio_choices(address: str | list[str] | None = None, here: str = "this machine", local: bool = True) -> list[dict]:
    """[{label, target}] for a device picker, `target` is what set_device takes. `address`: a server, or a list. A server
    that is down is listed with why, and no target. `here`: how the radios attached to where pyspecan runs are called (a
    browser's "this machine" is not it). local False: they are not looked for"""
    servers = addresses(address)
    errors = []
    found = discover(servers, local=local, timeout=PROBE_TIMEOUT, errors=errors)
    out = []
    for r in found:
        out.append({"label": r.describe() + (f" ({here})" if r.server is None else ""), "target": r.target})
    out += [{"label": f"{_targets.short(s)}: {e}", "target": None} for s, e in errors]
    return out

