import argparse
import sys

from .. import err, logger
from ..arguments import build_parser, define_args, parse
from ..config import Sink, View, config
from ..plots import layout_from_kwargs
from ..specan import SpecAn


def _list_radios(kwargs):
    from pysdrlib.options import request

    from ..model.sink.radios import list_devices, parse_servers, remote_target
    target = remote_target(request(kwargs, kwargs.get("device")).target) # -d radiohost/ and --remote radiohost both name the server
    servers = kwargs.get("servers")
    address = [target.server] if target is not None and target.server is not None else []
    print("\n".join(list_devices(address + parse_servers(servers), not kwargs.get("no_local"))))

def _main(ns: argparse.Namespace):
    kwargs = vars(ns)
    for key in ("mon_mem", "profile"):
        kwargs.pop(key)
    level, path, stamps = kwargs.pop("log_level"), kwargs.pop("log_file"), kwargs.pop("log_time")
    logger.setup(level or ("warning" if kwargs["view"] == View.CUI.name else "info"), path, stamps)
    if kwargs.pop("list"):
        try:
            return _list_radios(kwargs)
        except ValueError as e:
            sys.exit(f"pyspecan: {e}")
    view, sink = kwargs.pop("view"), kwargs.pop("sink")
    try:
        kwargs["layout"] = layout_from_kwargs(kwargs) # fail before any window opens
    except (ValueError, OSError) as e:
        sys.exit(f"pyspecan: layout: {e}")
    kwargs.pop("layout_items", None)
    SpecAn(view, sink, **kwargs)

def parse_args(argv=None, view: View = View.tkGUI) -> argparse.Namespace:
    base = define_args(view)
    pre, _ = base.parse_known_args(argv)

    v = View.get(pre.view)
    if v == View.NONE:
        raise err.UnknownOption(f"Unknown view {pre.view}")
    if pre.sink is None:
        pre.sink = Sink.LIVE.value if pre.list else Sink.FILE.value # listing is about radios
    s = Sink.get(pre.sink)
    if s == Sink.NONE:
        raise err.UnknownOption(f"Unknown sink: {pre.sink}")

    shown = View.CUI if pre.list else v # listing radios needs no window: no tkinter (the container has none)
    try:
        parser = build_parser(shown, s, base)
    except ImportError as e: # the tk view without tkinter, or without the `tk` extra
        asked = sys.argv[1:] if argv is None else argv
        if shown != View.tkGUI:
            raise
        if not {"-h", "--help"} & set(asked):
            sys.exit(f"pyspecan: the tk view can't start ({e}): install tkinter and pyspecan[tk], or use -v web or -v cui")
        parser = build_parser(View.CUI, s, base) # what there is without it
    ns = parse(parser, argv, v, s)
    ns.view, ns.sink = v.name, s.name
    config.MON_MEM = ns.mon_mem
    config.PROFILE = ns.profile
    return ns

COMMANDS = ("selftest", "evaluate", "check")   # verification (pyspecan.verify), not a view

def main():
    if len(sys.argv) > 1 and sys.argv[1] in COMMANDS:
        from ..verify.cli import main as verify_main
        sys.exit(verify_main(sys.argv[1:]))
    _main(parse_args())

def main_cui():
    _main(parse_args(view=View.CUI))
