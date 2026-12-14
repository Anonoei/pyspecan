"""The instrument's state as a file: the layout, the model's settings and what the traces and references hold

A layout (`plots.layout`) is what to draw; a state adds what an analyzer's save / recall keeps: the tuning (fs, cf), the
FFT size, overlap and sweep time, and each plot's traces (a held or frozen trace is the point of keeping it) and stored
reference. Arrays are float32 in base64. Traces are only meaningful against the FFT size they were measured with: a
plot that comes back with another size drops them on its first block, as it does for a change of size."""
import base64
import json

import numpy as np

FORMAT = "pyspecan-state"
VERSION = 1

def encode(a) -> str:
    return base64.b64encode(np.asarray(a, dtype="<f4").tobytes()).decode("ascii")

def decode(text: str) -> np.ndarray:
    try:
        return np.frombuffer(base64.b64decode(text, validate=True), dtype="<f4").astype(np.float64)
    except Exception as e:
        raise ValueError(f"a saved trace is not valid base64 float32 data: {e}") from None

def capture_plot(plot) -> dict | None:
    """What a plot holds that a layout does not: {"traces": {"1": {...}}, "ref": {...}}, None when nothing"""
    out: dict = {}
    traces = {}
    for i, t in enumerate(getattr(plot, "_traces", ())):
        if t.data is not None:
            traces[str(i + 1)] = {"y": encode(t.data), "n": int(len(t.data)), "smoothed": bool(t.smoothed)}
    if traces:
        out["traces"] = traces
    ref = getattr(plot, "ref", None) if hasattr(plot, "ref_on") else None # (Lock-in's `ref` is a setting)
    if ref is not None:
        out["ref"] = {"freqs": encode(ref[0]), "y": encode(ref[1]), "n": int(len(ref[1])), "unit": ref[2]}
    return out or None

def restore_plot(plot, held: dict | None) -> list[str]:
    """Put saved traces and reference back into `plot`; the problems, one text each (a trace the plot no longer has)"""
    problems = []
    if not held:
        return problems
    for key, item in (held.get("traces") or {}).items():
        states = getattr(plot, "_traces", None)
        if states is None or not key.isdigit() or not 1 <= int(key) <= len(states):
            problems.append(f"{plot.NAME} has no trace {key}")
            continue
        y = decode(item["y"])
        if len(y) != item.get("n", len(y)):
            raise ValueError(f"trace {key} of a saved {plot.NAME} says {item.get('n')} points and holds {len(y)}")
        states[int(key) - 1].data, states[int(key) - 1].smoothed = y, bool(item.get("smoothed", False))
    ref = held.get("ref")
    if ref is not None:
        if not hasattr(plot, "ref_on"):
            problems.append(f"{plot.NAME} has no reference trace")
        else:
            plot.ref = (decode(ref["freqs"]), decode(ref["y"]), ref["unit"])
    return problems

def dumps(layout_dict: dict, model: dict, plots: list) -> str:
    """The state as json text: `layout_dict` (layout.to_dict), the `model` settings, and `plots`, what each plot holds in
    layout order (None for a plot with nothing)"""
    return json.dumps({"format": FORMAT, "version": VERSION, "layout": layout_dict, "model": model, "plots": plots}, indent=1)

def loads(text: str) -> dict:
    """The parsed state, ValueError for what is not one"""
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"the state is not valid json: {e}") from None
    if not isinstance(d, dict) or d.get("format") != FORMAT:
        raise ValueError("not a pyspecan state file (a layout is loaded with load_layout)")
    if d.get("version") != VERSION:
        raise ValueError(f"state version {d.get('version')!r}: this pyspecan reads version {VERSION}")
    for key in ("layout", "model", "plots"):
        if key not in d:
            raise ValueError(f"the state has no {key!r}")
    return d

def check(held: list) -> None:
    """ValueError when something a state holds can not be put back (decoded before anything is changed)"""
    if not isinstance(held, list):
        raise ValueError("the state's plots are a list")
    for item in held:
        if item is None:
            continue
        for t in (item.get("traces") or {}).values():
            if len(decode(t["y"])) != t.get("n"):
                raise ValueError("a saved trace says another number of points than it holds")
        ref = item.get("ref")
        if ref is not None:
            for part in (ref["freqs"], ref["y"]): # each decodes, or raises
                decode(part)
