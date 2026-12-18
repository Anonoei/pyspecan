"""Launch layouts: which plots, in which tabs and where, with which settings, links and markers

A `LayoutSpec` is what a view starts with, and what it saves. It is a list of tabs (`TabSpec`), each one a split tree
of plots (`plots.tree`): a `Split` lays its children side by side ("h") or stacked ("v"), each taking its share of
the split (`sizes`), a leaf is a `PlotSpec`. Only the active tab's plots run. It comes from the command line, where
`--plot` adds a plot to the current row, `--row` starts a new row and `--tab` a new tab

    --plot "PSD vbw=5 unit=dBm link=a marker=peak" --plot "Spectrogram link=a" --row --plot persistence --tab DSP ...

or from a json file (`--layout`), and `PlotSet.apply` / `PlotSet.to_spec` turn it into plots and back:

    {"globals": {"cal_db": -10},
     "tabs": [
       {"name": "Main", "layout":
         {"split": "h", "sizes": [0.6, 0.4], "children": [
           {"type": "PSD", "link": "a", "settings": {"vbw": 5}, "markers": [{"kind": "peak"}]},
           {"split": "v", "children": [{"type": "Spectrogram", "link": "a"},
                                       {"type": "Persistence", "settings": {"show_max": true}}]}]}},
       {"name": "Scope", "layout": {"type": "Scope"}}]}

`sizes` may be left out (equal shares), `"active"` names the tab shown first (its index, 0 when left out). A file of
pyspecan 0.7 (`{"rows": [[plot, ...], ...]}`) loads as one tab of those rows.
"""
import json
import pathlib
import shlex
from dataclasses import dataclass, field

from .. import settings
from . import tree
from .base import PLOTS
from .settings import ANALYSIS_SETTINGS, GLOBAL_SETTINGS, HAVE_RPPS, by_key
from .tree import Split


@dataclass
class PlotSpec:
    type: str
    settings: dict = field(default_factory=dict)
    link: str | None = None
    markers: list[dict] = field(default_factory=list) # {"kind": name, **params}

@dataclass
class TabSpec:
    name: str
    root: "Split | PlotSpec | None" = None

@dataclass
class LayoutSpec:
    tabs: list[TabSpec] = field(default_factory=list)
    globals: dict = field(default_factory=dict)
    active: int = 0

    def plots(self):
        """(where, PlotSpec) of every plot, tab by tab in tree order. where: tab 1 (Main), plot 2 (PSD)"""
        for t, tab in enumerate(self.tabs):
            for i, p in enumerate(tree.leaves(tab.root)):
                yield f"tab {t + 1} ({tab.name}), plot {i + 1} ({p.type})", p

def grid(rows: list[list]):
    """A tree of rows: stacked rows of plots side by side"""
    return tree.normalize(Split("v", [Split("h", list(r)) for r in rows if r])) if any(rows) else None

def default() -> LayoutSpec:
    return LayoutSpec([TabSpec("Main", PlotSpec("PSD"))])

EXT_HINT = "plots and marker kinds from extensions need their package installed, the DSP ones pyspecan[dsp] (rpps)"

def _norm(name: str) -> str:
    return "".join(ch for ch in str(name).lower() if ch.isalnum())

def resolve_type(name: str) -> str:
    """The registered plot name for `name`, ignoring case, spaces and underscores ("power_vs_time")"""
    want = _norm(name)
    for registered in PLOTS.names():
        if _norm(registered) == want:
            return registered
    raise ValueError(f"unknown plot {name!r}, choose from: {', '.join(PLOTS.names())} ({EXT_HINT})")

# --- command line --- #
def _marker(text: str) -> dict:
    """`kind` or `kind:key=value,key=value`"""
    kind, _, rest = text.partition(":")
    out = {"kind": kind.strip()}
    for item in filter(None, (p.strip() for p in rest.split(","))):
        k, sep, v = item.partition("=")
        if not sep:
            raise ValueError(f"marker setting {item!r} must look like key=value")
        out[k.strip()] = v.strip()
    return out

def parse_plot(text: str) -> PlotSpec:
    """One --plot value: the plot name, then key=value settings. `link=` and `marker=` are reserved"""
    name, values, link, markers = [], {}, None, []
    for tok in shlex.split(text):
        key, sep, value = tok.partition("=")
        if not sep:
            if values or link or markers:
                raise ValueError(f"{text!r}: the plot name has to come before its settings")
            name.append(tok)
        elif key == "link":
            link = value
        elif key == "marker":
            markers.append(_marker(value))
        else:
            values[key] = value
    if not name:
        raise ValueError(f"{text!r}: no plot name")
    return PlotSpec(resolve_type(" ".join(name)), values, link or None, markers)


def tab_name(name) -> str:
    """A tab's name, stripped: not empty, at most TAB_NAME_MAX characters"""
    name = str(name).strip()
    if not name:
        raise ValueError("a tab needs a name")
    if len(name) > settings.layout.TAB_NAME_MAX:
        raise ValueError(f"a tab's name is at most {settings.layout.TAB_NAME_MAX} characters")
    return name

def parse_inline(items: list, globals: dict | None = None) -> LayoutSpec:
    """The --plot values in order, None where --row started a new row, ("tab", name) where --tab started a new tab.
    Plots before the first --tab go to a tab called "Main" (a --tab before any plot names it)"""
    tabs: list[tuple[str, list[list[PlotSpec]]]] = [("Main", [[]])]
    for item in items:
        if item is None:
            if tabs[-1][1][-1]:
                tabs[-1][1].append([])
        elif isinstance(item, tuple):
            name = tab_name(item[1])
            if len(tabs) == 1 and not any(tabs[0][1]):
                tabs[0] = (name, [[]])
            else:
                tabs.append((name, [[]]))
        else:
            tabs[-1][1][-1].append(parse_plot(item))
    return LayoutSpec([TabSpec(name, grid(rows)) for name, rows in tabs], dict(globals or {}))

# --- json --- #
_TOP_KEYS = {"tabs", "globals", "active", "rows"}
_TAB_KEYS = {"name", "layout"}
_PLOT_KEYS = {"type", "settings", "link", "markers"}

def _plot_in(where: str):
    def read(p) -> PlotSpec:
        if not isinstance(p, dict) or "type" not in p:
            raise ValueError(f"{where}: a plot is an object with a \"type\" (a split one with \"split\")")
        if extra := set(p) - _PLOT_KEYS:
            raise ValueError(f"{where}, {p['type']}: unknown key(s) {', '.join(sorted(extra))}")
        markers = p.get("markers", [])
        if not all(isinstance(m, dict) and "kind" in m for m in markers):
            raise ValueError(f"{where}, {p['type']}: a marker is an object with a \"kind\"")
        return PlotSpec(resolve_type(p["type"]), dict(p.get("settings", {})), p.get("link") or None,
                        [dict(m) for m in markers])
    return read

def _rows_in(rows) -> TabSpec:
    """A pyspecan 0.7 layout's rows, as one tab"""
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        raise ValueError("\"rows\" is a list of rows, each a list of plots")
    return TabSpec("Main", grid([[_plot_in(f"row {r + 1}")(p) for p in row] for r, row in enumerate(rows)]))

def from_dict(d: dict) -> LayoutSpec:
    if not isinstance(d, dict):
        raise ValueError("a layout is a json object with \"tabs\"")
    if extra := set(d) - _TOP_KEYS:
        raise ValueError(f"unknown layout key(s): {', '.join(sorted(extra))}")
    if "rows" in d:
        if "tabs" in d:
            raise ValueError("a layout has \"tabs\" (or the \"rows\" of pyspecan 0.7), not both")
        tabs = [_rows_in(d["rows"])]
    else:
        if not isinstance(d.get("tabs", []), list):
            raise ValueError("\"tabs\" is a list of tabs")
        tabs = []
        for t, tab in enumerate(d.get("tabs", [])):
            where = f"tab {t + 1}"
            if not isinstance(tab, dict):
                raise ValueError(f"{where}: a tab is an object with a \"name\" and a \"layout\"")
            if extra := set(tab) - _TAB_KEYS:
                raise ValueError(f"{where}: unknown key(s) {', '.join(sorted(extra))}")
            try:
                name = tab_name(tab.get("name", f"Tab {t + 1}"))
            except ValueError as e:
                raise ValueError(f"{where}: {e}") from None
            tabs.append(TabSpec(name, tree.normalize(tree.from_json(tab.get("layout"), _plot_in(where), where))))
    active = d.get("active", 0)
    if not isinstance(active, int) or isinstance(active, bool):
        raise ValueError("\"active\" is the index of the tab shown first")
    return LayoutSpec(tabs, _known_globals(dict(d.get("globals", {}))), active)

def _known_globals(globals: dict) -> dict:
    """A layout's globals without the analysis settings when rpps is missing: saved where it was installed, they
    have nothing to set here (the DSP plots themselves still fail, naming what to install)"""
    if HAVE_RPPS:
        return globals
    dsp = {s.key for s in ANALYSIS_SETTINGS}
    return {k: v for k, v in globals.items() if k not in dsp}

def _plot_out(p: PlotSpec) -> dict:
    item: dict = {"type": p.type}
    if p.link:
        item["link"] = p.link
    if p.settings:
        item["settings"] = dict(p.settings)
    if p.markers:
        item["markers"] = [dict(m) for m in p.markers]
    return item

def to_dict(spec: LayoutSpec) -> dict:
    d: dict = {}
    if spec.globals:
        d["globals"] = dict(spec.globals)
    if spec.active:
        d["active"] = spec.active
    d["tabs"] = [{"name": t.name, "layout": tree.to_json(t.root, _plot_out)} for t in spec.tabs]
    return d

def loads(text: str) -> LayoutSpec:
    try:
        return from_dict(json.loads(text))
    except json.JSONDecodeError as e:
        raise ValueError(f"layout is not valid json: {e}") from None

def load(path) -> LayoutSpec:
    return loads(pathlib.Path(path).read_text())

def dumps(spec: LayoutSpec) -> str:
    return json.dumps(to_dict(spec), indent=2)

# --- checks --- #
def validate(spec: LayoutSpec, plot_types=None):
    """Raise ValueError naming the first thing in `spec` that can not be built.
    `plot_types`: the plot names the view can draw (all when None)"""
    from .markers import MARKER_KINDS
    if not spec.tabs:
        raise ValueError("the layout has no tabs")
    if not any(True for _ in spec.plots()):
        raise ValueError("the layout has no plots")
    if not 0 <= spec.active < len(spec.tabs):
        raise ValueError(f"\"active\" is a tab index, 0 to {len(spec.tabs) - 1}")
    for t, tab in enumerate(spec.tabs):
        tab_name(tab.name)
        for path, split in tree.splits(tab.root):
            where = f"tab {t + 1} ({tab.name}), split {path}"
            if split.dir not in tree.DIRS:
                raise ValueError(f"{where}: a split is \"h\" or \"v\", not {split.dir!r}")
            if len(split.children) < 2:
                raise ValueError(f"{where}: a split has at least two children")
            try:
                tree.check_sizes(split.sizes, len(split.children))
            except ValueError as e:
                raise ValueError(f"{where}: {e}") from None
    for key, value in spec.globals.items():
        s = by_key(GLOBAL_SETTINGS, key)
        if s is None:
            raise ValueError(f"unknown global setting {key!r}, choose from: {', '.join(g.key for g in GLOBAL_SETTINGS)}")
        s.parse(value)
    domains: dict[str, tuple[str, str]] = {} # link name -> (domain, first member)
    for where, p in spec.plots():
        try:
            cls = PLOTS.get(p.type)
            if plot_types is not None and p.type not in plot_types:
                raise ValueError("this view can not draw it")
            migrated = cls.migrate(p.settings) # keys of an older version, in place: the spec is what gets applied
            if migrated is not p.settings:
                p.settings.clear()
                p.settings.update(migrated)
            for key, value in p.settings.items():
                s = by_key(cls.SETTINGS, key)
                if s is None:
                    if by_key(GLOBAL_SETTINGS, key) is not None:
                        raise ValueError(f"{key} is shared by every plot, give it under \"globals\" (or --{key})")
                    raise ValueError(f"no setting {key!r}, it has: {', '.join(s.key for s in cls.SETTINGS) or 'none'}")
                s.parse(value)
            if p.link:
                if cls.LINK_DOMAIN is None:
                    raise ValueError("it can not be linked")
                dom, first = domains.setdefault(p.link, (cls.LINK_DOMAIN, where))
                if dom != cls.LINK_DOMAIN:
                    raise ValueError(f"can not share link {p.link!r} with {first}")
            if p.markers and not cls.MARKERS:
                raise ValueError("it does not carry markers")
            for m in p.markers:
                params = {k: v for k, v in m.items() if k != "kind"}
                if m["kind"] not in MARKER_KINDS:
                    raise ValueError(f"unknown marker kind {m['kind']!r}, choose from: "
                                     f"{', '.join(MARKER_KINDS.names())} ({EXT_HINT})")
                kind = MARKER_KINDS.get(m["kind"])
                for key, value in params.items():
                    s = by_key(kind.PARAMS, key)
                    if s is None:
                        raise ValueError(f"marker {m['kind']} has no setting {key!r}")
                    s.parse(value)
        except ValueError as e:
            raise ValueError(f"{where}: {e}") from None
