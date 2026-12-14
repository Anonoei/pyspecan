"""The set of live plots of a view, and how they are laid out: tabs, each a split tree of plot ids (`plots.tree`)"""
import itertools
import threading
import time
import traceback
from collections.abc import Mapping
from types import MappingProxyType

from . import tree
from .base import PLOTS, Plot, default_globals
from .layout import LayoutSpec, PlotSpec, TabSpec, validate
from .links import Link, LinksMixin
from .settings import GLOBAL_SETTINGS, by_key
from .source import Source
from .tabs import Tab, TabsMixin
from .traces import TRACE_COLORS

WHERE = ("left", "right", "above", "below", "end", "tab")



def _changed(settings, values: dict) -> dict:
    """The values of `settings` that differ from their defaults, those a saved setup keeps (`Setting.saved`)"""
    return {s.key: values[s.key] for s in settings if s.saved and s.key in values and values[s.key] != s.parse(s.default)}

def _marker_spec(m: dict) -> dict:
    from .markers import MARKER_KINDS  # markers import the plots
    return {"kind": m["kind"], **_changed(MARKER_KINDS.get(m["kind"]).PARAMS, m["params"])}

class PlotSet(TabsMixin, LinksMixin):
    """Owns plot instances by id. Views mirror it in their own widgets.

    `tabs` are the view tabs, each a split tree of plot ids; `active` is the one shown, the only one whose plots
    `update` renders (the others keep their state and cost nothing).

    `plots`, `tabs` and `globals` are read only views. Nothing here is thread safe: the controller calls every
    method, and the markers of its plots, under its `lock`.
    """
    def __init__(self, source: Source, globals: dict | None = None):
        self.source = source
        self._block: tuple = ()   # the block the sweeps' turns were last counted at
        self._turn = 0
        self._globals = default_globals(**(globals or {}))
        self._plots: dict[str, Plot] = {}
        self._tabs: list[Tab] = [Tab("Main")]
        self.active = 0
        self.links: dict[str, Link] = {}
        self._ids = itertools.count(1)
        self._link_ids = itertools.count(1)
        self.lock = threading.RLock()

    # read-only views: the set changes through its methods (add, remove, set_global, apply...), under `lock`
    @property
    def plots(self) -> Mapping[str, Plot]:
        """The plots by id"""
        return MappingProxyType(self._plots)

    @property
    def tabs(self) -> tuple[Tab, ...]:
        """The view tabs"""
        return tuple(self._tabs)

    @property
    def globals(self) -> Mapping[str, object]:
        """The global settings' values"""
        return MappingProxyType(self._globals)

    def _new(self, name: str, **settings) -> Plot:
        return PLOTS.get(name)(self.source, globals=self._globals, **settings)

    def __iter__(self):
        return iter(list(self._plots.items()))

    def __len__(self):
        return len(self._plots)

    def get(self, pid: str) -> Plot:
        try:
            return self._plots[pid]
        except KeyError:
            raise ValueError(f"unknown plot {pid!r}") from None

    def add(self, name: str, *, tab: int | None = None, target: str | None = None, where: str = "end",
            **settings) -> str:
        """Add a plot beside `target` (`where`: "left", "right", "above", "below"), or under everything ("end") in tab
        `tab` (the active one when None). `settings`: its initial values"""
        PLOTS.get(name)
        with self.lock:
            if where != "end":
                self.get(target) # type: ignore[arg-type]
                tab = self.tab_of(target) # type: ignore[arg-type]
            t = self._tab(self.active if tab is None else tab)
            pid = f"p{next(self._ids)}"
            t.root = tree.dock(t.root, pid, target, where) # checks where and target first: nothing added on an error
            self._plots[pid] = self._new(name, **settings)
        return pid

    def remove(self, pid: str):
        with self.lock:
            self.get(pid)
            self.unlink(pid)
            del self._plots[pid]
            self._detach(pid)

    def _detach(self, pid: str):
        """Take a plot out of its tab's tree, its neighbours take its space"""
        for t in self._tabs:
            t.root = tree.remove(t.root, pid)

    def tab_of(self, pid: str) -> int:
        """The index of the tab plot `pid` is in"""
        self.get(pid)
        return next(i for i, t in enumerate(self._tabs) if pid in tree.leaves(t.root))

    def move(self, pid: str, target: str | None, where: str, tab: int | None = None):
        """Move a plot next to another one

        where: "left" / "right" / "above" / "below" docks it on that side of `target` (in target's tab), "end" puts
        it under everything in its own tab (or in `tab`), "tab" under everything in tab `tab`.
        """
        if where not in WHERE:
            raise ValueError(f"unknown place {where!r}, use {', '.join(WHERE)}")
        with self.lock:
            self.get(pid)
            if where in ("end", "tab"):
                if where == "tab" and tab is None:
                    raise ValueError("move to which tab?")
                t = self._tab(self.tab_of(pid) if tab is None else tab)
                self._detach(pid)
                t.root = tree.dock(t.root, pid)
                return
            self.get(target) # type: ignore[arg-type]
            if pid == target:
                return
            t = self._tabs[self.tab_of(target)] # type: ignore[arg-type]
            self._detach(pid)
            t.root = tree.dock(t.root, pid, target, where)

    def resize(self, tab: int, path: list[int], sizes: list[float]):
        """Set the sizes of the split at `path` of tab `tab` (fractions, normalized here)"""
        with self.lock:
            node = tree.node_at(self._tab(tab).root, list(path))
            if not tree.is_split(node):
                raise ValueError(f"no split at {list(path)}")
            node.sizes = tree.check_sizes(sizes, len(node.children))

    # --- tabs --- #







    def retype(self, pid: str, name: str):
        """Replace a plot by another type, keeping its place, paused state, link (when the new type can share it)
        and markers (when the new type carries them)"""
        cls = PLOTS.get(name)
        with self.lock:
            old = self.get(pid)
            link = old.link
            peer = next((m for m in link.members if m != pid), None) if link else None
            self.unlink(pid) # leaves `old` its own copy of the link's markers
            new = self._plots[pid] = self._new(name)
            new.enabled = old.enabled
            if peer is not None and cls.LINK_DOMAIN is not None and cls.LINK_DOMAIN == self._plots[peer].LINK_DOMAIN:
                self.link(pid, peer) # the link's markers come back with it, carrying ours too would duplicate them
            elif cls.MARKERS and old.own_markers is not None:
                new.own_markers = old.own_markers

    # --- settings --- #
    def set(self, pid: str, key: str, value):
        """Change a setting of plot `pid`, every plot sharing the value (its link, or all of them for a
        global) hears of the change"""
        with self.lock:
            plot = self.get(pid)
            if key == "enabled":
                plot.set(key, value)
                return
            s = plot.setting(key)
            if s is None:
                raise ValueError(f"unknown plot setting {key!r}")
            plot.store(s)[key] = s.parse(value)
            for other in self.sharing(pid, s):
                theirs = other.setting(key)
                if theirs is not None:
                    other.apply(theirs)

    def sharing(self, pid: str, s) -> list[Plot]:
        """The plots that see the value of setting `s` of plot `pid`"""
        plot = self.get(pid)
        if s.scope == "global":
            return list(self._plots.values())
        if s.scope == "link" and plot.link is not None:
            return [self._plots[m] for m in plot.link.members]
        return [plot]

    def set_global(self, key: str, value):
        s = by_key(GLOBAL_SETTINGS, key)
        if s is None:
            raise ValueError(f"unknown global setting {key!r}")
        with self.lock:
            self._globals[key] = s.parse(value)
            for plot in self._plots.values():
                plot.apply(s)

    # --- links --- #




    # --- layouts --- #
    def clear(self):
        """Remove every plot and tab but an empty "Main". Ids keep counting up, so a frame of an old plot never
        lands on a new one"""
        with self.lock:
            self._plots.clear()
            self._tabs = [Tab("Main")]
            self.active = 0
            self.links.clear()

    def apply(self, spec: LayoutSpec):
        """Replace every plot and tab by the ones of `spec` (see plots.layout), validate it first. Globals the
        spec leaves out go back to their defaults. Linked plots take the first member's "link" values"""
        validate(spec)
        with self.lock:
            self.clear()
            self._globals.update(default_globals(**spec.globals)) # in place, plots share the dict
            made: list[tuple[str, PlotSpec]] = []
            def make(p: PlotSpec) -> str:
                pid = f"p{next(self._ids)}"
                self._plots[pid] = self._new(p.type, **p.settings)
                made.append((pid, p))
                return pid
            self._tabs = [Tab(t.name, tree.map_leaves(t.root, make)) for t in spec.tabs]
            self.active = spec.active
            first: dict[str, str] = {} # link name -> its first plot
            for pid, p in made:
                if p.link:
                    if p.link in first:
                        self.link(pid, first[p.link])
                    else:
                        first[p.link] = pid
            for pid, p in made:
                for m in p.markers:
                    self._plots[pid].markers.add(m["kind"], **{k: v for k, v in m.items() if k != "kind"})

    def to_spec(self) -> LayoutSpec:
        """The tabs and plots as a LayoutSpec: values that differ from the defaults, links, markers, sizes"""
        with self.lock:
            names = {lid: f"link{i}" for i, lid in enumerate(self.links, 1)}
            done: set[str] = set() # links whose markers are written
            def spec(pid: str) -> PlotSpec:
                plot = self._plots[pid]
                settings = _changed(plot.SETTINGS, plot.own_values())
                markers = []
                if plot.MARKERS and (plot.link is None or plot.link.id not in done):
                    markers = [_marker_spec(m) for m in plot.markers.describe()]
                if plot.link is not None:
                    done.add(plot.link.id)
                return PlotSpec(plot.NAME, settings, names[plot.link.id] if plot.link is not None else None, markers)
            tabs = [TabSpec(t.name, tree.map_leaves(t.root, spec)) for t in self._tabs]
            defaults = default_globals()
            return LayoutSpec(tabs, {k: v for k, v in self._globals.items() if v != defaults[k]}, self.active)

    def order(self) -> list[str]:
        """The plot ids in layout order: tab by tab, each tab's tree left to right and top to bottom (the order of a
        LayoutSpec's plots, which `apply` builds them in)"""
        with self.lock:
            out: list[str] = []
            for t in self._tabs:
                tree.map_leaves(t.root, lambda pid: out.append(pid) or pid)
            return out

    def reset(self):
        with self.lock:
            for plot in self._plots.values():
                plot.reset()

    def describe(self) -> dict:
        """json-serializable plots and layout, for views"""
        with self.lock:
            return {
                "tabs": [{"name": t.name, "root": tree.to_json(t.root, str)} for t in self._tabs],
                "active": self.active,
                "links": {lid: list(link.members) for lid, link in self.links.items()},
                "globals": {"fields": [s.to_dict() for s in GLOBAL_SETTINGS], "settings": dict(self._globals)},
                "plots": {pid: {
                    "name": plot.NAME, "title": plot.TITLE,
                    "fields": plot.fields(), "settings": plot.settings(), "inactive": plot.inactive(), "notes": plot.notes(), "actions": list(plot.ACTIONS),
                    "link": plot.link.id if plot.link is not None else None, "linkable": self.linkable(pid),
                    **({"trace_colors": list(TRACE_COLORS)} if hasattr(plot, "restart_trace") else {}),
                    **({"markers": plot.markers.describe(), "marker_kinds": plot.markers.kinds()} if plot.MARKERS else {}),
                } for pid, plot in self._plots.items()},
            }

    def preview(self, samples, fraction: float, on_error=None) -> dict:
        """{pid: Frame} of the plots of the active tab that show a block while it is still arriving (see Plot.preview)"""
        frames = {}
        with self.lock:
            for pid in self.visible():
                try:
                    frame = self._plots[pid].preview(samples, fraction)
                except Exception as e:
                    if on_error:
                        on_error(f"plot {pid} ({self._plots[pid].NAME})", e)
                    continue
                if frame is not None:
                    frames[pid] = frame
        return frames

    def unfinished(self) -> list[str]:
        """The plots of the active tab with work left that another `update` goes on with (a sweep taken in turns)"""
        with self.lock:
            return [pid for pid in self.visible() if self._plots[pid].enabled and getattr(self._plots[pid], "unfinished", False)]

    def update(self, on_error=None, only=None) -> dict:
        """Run the plots of the active tab on the source's current block, returns {pid: Frame}. A plot that fails is
        skipped, on_error(what, exception) says so (without it the traceback goes to stderr: failures are not silent)"""
        frames = {}
        with self.lock:
            pids = list(self.visible())
            company = len(pids) > 1 # anything else on the radio: another plot, or another sweep
            sweeps = [pid for pid in pids if getattr(self._plots[pid], "RESTS", False)]
            block = (getattr(self.source, "epoch", 0), getattr(self.source, "seq", 0))
            if block != self._block:
                self._block = block
                self._turn += 1
            for pid in pids:
                if only is not None and pid not in only:
                    continue
                plot = self._plots[pid]
                if pid in sweeps:
                    setattr(plot, "company", company)
                    setattr(plot, "shared", len(sweeps) > 1)
                    setattr(plot, "mine", len(sweeps) < 2 or self._turn % len(sweeps) == sweeps.index(pid)) # sweeps share the radio in turns
                t0 = time.perf_counter()
                try:
                    frame = plot.update()
                except Exception as e: # one broken plot shouldn't stop the others
                    if on_error:
                        on_error(f"plot {pid} ({plot.NAME})", e)
                    else:
                        traceback.print_exc()
                    continue
                if frame is not None:
                    frame.ptime = time.perf_counter() - t0
                    frames[pid] = frame
        return frames
