"""Finding radios: the servers known, what is attached here and on them, and the text that lists them for people"""
import os
import re

import pysdrlib
from pysdrlib import err as _err
from pysdrlib import targets as _targets
from pysdrlib import units
from pysdrlib.base.antennas import format_antenna

SERVERS_ENV = "PYSPECAN_SERVERS" # known pysdrlib servers when --servers is not given (else pysdrlib's PYSDRLIB_SERVERS)
PROBE_TIMEOUT = 2.0 # [s] a known server has to answer in when looking for a radio, else it is skipped

def parse_servers(value=None) -> list[str]:
    """Known pysdrlib servers as endpoints: 'radiohost, tcp://other:5556' (commas or whitespace, or a list); None:
    $PYSPECAN_SERVERS, else $PYSDRLIB_SERVERS. An entry naming a radio is refused, duplicates are dropped"""
    if value is None:
        value = os.environ.get(SERVERS_ENV) or os.environ.get(_targets.SERVERS_ENV, "")
    parts = value if isinstance(value, (list, tuple)) else re.split(r"[,\s]+", str(value))
    out = []
    for part in (str(x).strip().rstrip("/") for x in parts):
        if not part:
            continue
        rest = part.split("://", 1)[1] if "://" in part else part
        if "@" in rest or ("/" in rest and not part.startswith("ipc://")):
            raise ValueError(f"a known server is an address without a radio (radiohost, host:port, tcp://host:port), got {part!r}")
        server = _targets.endpoint(part)
        if server not in out:
            out.append(server)
    return out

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
        found = pysdrlib.discover(servers=list(servers), local=local, timeout=timeout, errors=errs)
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

def _state_text(r) -> str:
    return ("receiving" if r.receiving else "idle") + (", controlled" if r.controlled else ", free")

def list_devices(address: str | list[str] | None = None) -> list[str]:
    """Lines describing the radios pyspecan can use, with the -d that picks each: those attached here, and those of
    pysdrlib servers (`address`: one, or a list). A server that does not answer is listed as such"""
    servers = addresses(address)
    errors = []
    found = discover(servers, local=True, timeout=PROBE_TIMEOUT if len(servers) > 1 else 5.0, errors=errors)
    if len(servers) == 1 and errors: # the one server asked about: say why
        raise errors[0][1]
    down = dict(errors)
    here = [r for r in found if r.server is None]
    lines = ["attached to this machine:" if here else "attached to this machine: none"]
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
            if r.state == "hosted":
                tuned = f"{units.format(r.extra.get('cf', 0), 'Hz')} / {units.format(r.extra.get('Fs', 0), 'Hz')}"
                lines.append(f"  {r.id:<12} {r.driver:<14} {tuned} {_state_text(r):<22} -s live -d {r.target}"
                             + ("" if r.controlled else "  [--claim to control]"))
                lines += [f"      antenna {_antenna_text(a)}" for a in r.antennas]
            elif r.state == "attached":
                lines.append(f"  {r.driver:<12} {r.label:<28} attached, not open  -s live -d {r.target}")
            else:
                lines.append(f"  {r.driver:<12} (opens a new one)  -s live -d {r.target}")
    if not servers:
        lines.append(f"a pysdrlib server's radios: --list -d radiohost/, or name servers with --servers / ${SERVERS_ENV} / ${_targets.SERVERS_ENV}")
    return lines

def radio_choices(address: str | list[str] | None = None) -> list[dict]:
    """[{label, target}] for a device picker, `target` is what set_device takes. `address`: a server, or a list. A server
    that is down is listed with why, and no target"""
    servers = addresses(address)
    errors = []
    found = discover(servers, local=True, timeout=PROBE_TIMEOUT, errors=errors)
    out = []
    for r in found:
        where = "this machine" if r.server is None else _targets.short(r.server)
        if r.server is None:
            label = f"{r.label} (this machine)"
        elif r.state == "hosted":
            label = f"{r.id} {r.driver} ({_state_text(r)}) on {where}"
        elif r.state == "attached":
            label = f"{r.label} (attached, not open)"
        else:
            label = f"open a new {r.driver} on {where}"
        out.append({"label": label, "target": r.target})
    out += [{"label": f"{_targets.short(s)}: {e}", "target": None} for s, e in errors]
    return out

