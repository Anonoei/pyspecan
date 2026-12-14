"""The signal chain a view's Setup shows, and the bar of what is measured: one place says them for the web, tk and console views

    chain(controller, radio)   -> [{"name": "Input", "lines": [...], "target": "source", "title": "..."}, ...]
    measurement(controller, pid) -> [{"name": "Center", "value": "100 MHz", "field": "cf", "scope": "global"}, ...]

`brief`, where given, are the lines `edit` does not already show, for a view that draws both.
`edit` (when there is something to change in place): [{"label", "key", "scope": global | plot | radio, "pid",
"value", "kind": text | select, "options"}]. `target` is where a view goes for a block's settings: `source`, `radio`, `tuning`, `trigger`, `analysis` or `display`;
`field` a setting of the controller (`scope` global) or of the plot (`scope` plot)
"""
from typing import TYPE_CHECKING

from pysdrlib import units

from ..model.sink.file import SinkFile
from ..model.sink.live import SinkLive
from ..plots.parse import fmt_hz

if TYPE_CHECKING:
    from .host import Host

CONTROL_WORDS = {"controlling": "controlling it", "watching": "watching it", "none": "no radio"}


def _option(radio: dict | None, key: str):
    for o in (radio or {}).get("options", []):
        if o["key"] == key and o.get("value") not in (None, ""):
            return o["value"]
    return None


def chain(c: "Host", radio: dict | None = None) -> list[dict]:
    """The blocks from input to display, each with what it is set to (`radio`: the sink's status, when it is a radio's)"""
    sink, model = c.sink, c.model
    plots = [(pid, c.plots.get(pid)) for pid in c.plots.visible()]
    triggers = [f"{p.NAME} {pid}: {p.settings()['trig_mode']}" for pid, p in plots if "trig_mode" in p.settings()]
    names = list(dict.fromkeys(p.NAME for _, p in plots))
    if radio and isinstance(sink, SinkLive):
        antenna = next((a["port"] for a in radio.get("antennas", []) if a.get("selected")), None)
        gain_db = getattr(sink, "gain_db", None)
        gain = f"{gain_db:.0f} dB" if gain_db is not None else str(_option(radio, "gain") or "?")
        mode = _option(radio, "gain_mode")
        front = [f"gain {gain}" + (f" ({mode})" if mode else "")]
        bandwidth = _option(radio, "bandwidth")
        if bandwidth is not None:
            front.append(f"filter {units.format(float(bandwidth), 'Hz')}")
        if _option(radio, "lo_offset") not in (None, 0, 0.0, "0"):
            front.append(f"LO offset {_option(radio, 'lo_offset')} Hz")
        if _option(radio, "ppm") not in (None, 0, 0.0, "0"):
            front.append(f"reference {_option(radio, 'ppm')} ppm")
        source = [str(radio.get("device", "")), f"on {c.HERE}" if radio.get("control") == "local" else CONTROL_WORDS.get(radio.get("control", ""), ""), f"antenna {antenna}" if antenna else ""]
        front_target = "radio"
    elif isinstance(sink, SinkFile):
        path = sink.get_path()
        source = [path.name if path else "no file", f"format {sink.get_fmt().name}"]
        front, front_target = ["samples as they were recorded"], "tuning"
    else:
        source, front, front_target = [type(sink).__name__], ["samples as they arrive"], "tuning"
    fs, nfft = sink.get_fs(), model.get_nfft()
    mode = next((o for o in (radio or {}).get("options", []) if o["key"] == "gain_mode"), None)
    front_edit = [{"label": "Gain mode", "key": "gain_mode", "scope": "radio", "value": mode["value"], "kind": "select", "options": mode["choices"]}] \
        if mode and mode.get("choices") and (radio or {}).get("control") != "watching" else []
    first = lambda key: next(((pid, p) for pid, p in plots if key in p.settings()), None) # noqa: E731
    trig_edit = [{"label": f"{p.NAME} {pid}", "key": "trig_mode", "scope": "plot", "pid": pid, "value": p.settings()["trig_mode"], "kind": "select",
                  "options": list(next(s.options for s in p.SETTINGS if s.key == "trig_mode"))} for pid, p in plots if "trig_mode" in p.settings()][:4]
    analysis_edit = []
    for key, label in (("rbw", "RBW"), ("vbw", "VBW"), ("window", "Window")):
        hit = first(key)
        if hit:
            pid, p = hit
            setting = next(s for s in p.SETTINGS if s.key == key)
            analysis_edit.append({"label": f"{label} ({p.NAME} {pid})", "key": key, "scope": "plot", "pid": pid, "value": str(p.settings()[key]),
                                  "kind": setting.kind if setting.kind == "select" else "text", **({"options": list(setting.options)} if setting.kind == "select" else {})})
    return [
        {"name": "Input", "lines": [s for s in source if s], "target": "source", "title": "where the samples come from"},
        {"name": "Front end", "lines": front, "target": front_target, "title": "how the radio receives them", "edit": front_edit},
        {"name": "Capture", "lines": [f"center {units.format(sink.get_cf(), 'Hz')}", f"rate {units.format(fs, 'Hz')}", f"FFT {nfft}",
                                      f"block {model.get_sweep_time():g} ms"], "brief": [], "target": "tuning", "title": "tuning, rate, FFT size and block time",
         "edit": [{"label": "Center", "key": "cf", "scope": "global", "value": units.format(sink.get_cf(), "Hz"), "kind": "text"},
                  {"label": "Rate", "key": "fs", "scope": "global", "value": units.format(fs, "Hz"), "kind": "text"},
                  {"label": "FFT exp", "key": "nfft_exp", "scope": "global", "value": str(nfft.bit_length() - 1), "kind": "text"},
                  {"label": "Block ms", "key": "sweep", "scope": "global", "value": "auto" if model.sweep_auto else f"{model.get_sweep_time():g}", "kind": "text"}]},
        {"name": "Trigger", "lines": triggers or ["free run"], "brief": [] if trig_edit else ["free run"], "target": "trigger", "title": "when a block is kept", "edit": trig_edit},
        {"name": "Analysis", "lines": [f"{len(plots)} plot{'' if len(plots) == 1 else 's'}", *names[:4], *([f"and {len(names) - 4} more"] if len(names) > 4 else [])],
         "target": "analysis", "title": "the plots, their processing and markers", "edit": analysis_edit},
        {"name": "Display", "lines": [f"{len(c.plots.tabs)} tab{'' if len(c.plots.tabs) == 1 else 's'}", f"shows {c.time_show:g} ms"],
         "brief": [f"{len(c.plots.tabs)} tab{'' if len(c.plots.tabs) == 1 else 's'}"], "target": "display", "title": "what is drawn, and how much history",
         "edit": [{"label": "Show ms", "key": "show", "scope": "global", "value": f"{c.time_show:g}", "kind": "text"}]},
    ]


def measurement(c: "Host", pid: str | None = None) -> list[dict]:
    """What is being measured, for a bar: the tuning and block, then the plot `pid`'s RBW, VBW, reference level and trigger"""
    sink, model = c.sink, c.model
    out = [{"name": "Center", "value": units.format(sink.get_cf(), "Hz"), "field": "cf", "scope": "global"},
           {"name": "Span", "value": units.format(sink.get_fs(), "Hz"), "field": "fs", "scope": "global"}]
    plot = c.plots.get(pid) if pid is not None and pid in c.plots.plots else None
    if plot is not None:
        have = plot.settings()
        if "rbw" in have and hasattr(plot, "span_rbw"): # Zero Span: a filter's width, not an FFT's
            out.append({"name": "RBW", "value": fmt_hz(plot.span_rbw()), "field": "rbw", "scope": "plot"})
        elif "rbw" in have and "window" in have and hasattr(plot, "bin_rbw"):
            try:
                rbw = fmt_hz(plot.bin_rbw())
            except ValueError: # a Sweep's segments may each have their own
                rbw = "mixed"
            out.append({"name": "RBW", "value": rbw, "field": "rbw", "scope": "plot"})
        if "vbw" in have:
            out.append({"name": "VBW", "value": str(have["vbw"]), "field": "vbw", "scope": "plot"})
    out += [{"name": "Sweep", "value": f"{model.get_sweep_time():g} ms", "field": "sweep", "scope": "global"},
            {"name": "FFT", "value": str(model.get_nfft()), "field": "nfft_exp", "scope": "global"}]
    if plot is not None:
        have = plot.settings()
        if "ref_level" in have:
            out.append({"name": "Ref", "value": f"{have['ref_level']} {have.get('unit', '')}".strip(), "field": "ref_level", "scope": "plot"})
        if "trig_mode" in have:
            out.append({"name": "Trigger", "value": str(have["trig_mode"]), "field": "trig_mode", "scope": "plot"})
    return out
