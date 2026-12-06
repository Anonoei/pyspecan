"""The set of live plots of a view, and how they are laid out: tabs, each a split tree of plot ids (`plots.tree`)"""
import itertools
import threading
import time
import traceback
from dataclasses import dataclass

from . import tree
from .base import PLOTS, Plot, default_globals
from .layout import LayoutSpec, PlotSpec, TabSpec, tab_name, validate
from .settings import GLOBAL_SETTINGS, by_key
from .source import Source

WHERE = ("left", "right", "above", "below", "end", "tab")

@dataclass
class Tab:
    """A view tab: its name and its split tree of plot ids (None while empty)"""
    name: str
    root: "tree.Split | str | None" = None

class Link:
    """Plots sharing their "link" scope settings, one resolved auto ref level and one marker set"""
    def __init__(self, lid: str, values: dict, markers=None):
        self.id = lid
        self.members: list[str] = []
        self.values = values  # link scope key -> value
        self.auto = None      # the ref level "auto" resolved to, shared by the members
        self.markers = markers

def _changed(settings, values: dict) -> dict:
    """The values of `settings` that differ from their defaults"""
    return {s.key: values[s.key] for s in settings if s.key in values and values[s.key] != s.parse(s.default)}

def _marker_spec(m: dict) -> dict:
    from .markers import MARKER_KINDS  # markers import the plots
    return {"kind": m["kind"], **_changed(MARKER_KINDS.get(m["kind"]).PARAMS, m["params"])}

class PlotSet:
    """Owns plot instances by id. Views mirror it in their own widgets.

    `tabs` are the view tabs, each a split tree of plot ids; `active` is the one shown, the only one whose plots
    `update` renders (the others keep their state and cost nothing).
    """
    def __init__(self, source: Source, globals: dict | None = None):
        self.source = source
        self.globals = default_globals(**(globals or {}))
        self.plots: dict[str, Plot] = {}
        self.tabs: list[Tab] = [Tab("Main")]
        self.active = 0
        self.links: dict[str, Link] = {}
        self._ids = itertools.count(1)
        self._link_ids = itertools.count(1)
        self.lock = threading.RLock()

    def _new(self, name: str, **settings) -> Plot:
        return PLOTS.get(name)(self.source, globals=self.globals, **settings)

    def __iter__(self):
        return iter(list(self.plots.items()))

    def __len__(self):
        return len(self.plots)

    def get(self, pid: str) -> Plot:
        try:
            return self.plots[pid]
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
            self.plots[pid] = self._new(name, **settings)
        return pid

    def remove(self, pid: str):
        with self.lock:
            self.get(pid)
            self.unlink(pid)
            del self.plots[pid]
            self._detach(pid)

    def _detach(self, pid: str):
        """Take a plot out of its tab's tree, its neighbours take its space"""
        for t in self.tabs:
            t.root = tree.remove(t.root, pid)

    def tab_of(self, pid: str) -> int:
        """The index of the tab plot `pid` is in"""
        self.get(pid)
        return next(i for i, t in enumerate(self.tabs) if pid in tree.leaves(t.root))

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
            t = self.tabs[self.tab_of(target)] # type: ignore[arg-type]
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
    def _tab(self, i) -> Tab:
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(self.tabs):
            raise ValueError(f"unknown tab {i!r}, there are {len(self.tabs)}")
        return self.tabs[i]

    def visible(self) -> list[str]:
        """The plot ids of the active tab, in tree order"""
        return tree.leaves(self.tabs[self.active].root)

    def add_tab(self, name: str | None = None) -> int:
        """Add an empty tab at the end, returns its index"""
        with self.lock:
            names = {t.name for t in self.tabs}
            if name is None:
                name = next(f"Tab {n}" for n in itertools.count(len(self.tabs) + 1) if f"Tab {n}" not in names)
            self.tabs.append(Tab(tab_name(name)))
            return len(self.tabs) - 1

    def rename_tab(self, i: int, name: str):
        with self.lock:
            self._tab(i).name = tab_name(name)

    def remove_tab(self, i: int):
        """Remove a tab and its plots. The last tab stays"""
        with self.lock:
            t = self._tab(i)
            if len(self.tabs) == 1:
                raise ValueError("the last tab can not be removed")
            for pid in tree.leaves(t.root):
                self.remove(pid)
            del self.tabs[i]
            if self.active > i or self.active == len(self.tabs):
                self.active -= 1

    def move_tab(self, i: int, to: int):
        """Move tab `i` to index `to`, the active tab stays the active one"""
        with self.lock:
            shown = self.tabs[self.active]
            t = self._tab(i)
            self._tab(to)
            del self.tabs[i]
            self.tabs.insert(to, t)
            self.active = self.tabs.index(shown)

    def show_tab(self, i: int):
        with self.lock:
            self._tab(i)
            self.active = i

    def retype(self, pid: str, name: str):
        """Replace a plot by another type, keeping its place, paused state, link (when the new type can share it)
        and markers (when the new type carries them)"""
        cls = PLOTS.get(name)
        with self.lock:
            old = self.get(pid)
            link = old.link
            peer = next((m for m in link.members if m != pid), None) if link else None
            self.unlink(pid) # leaves `old` its own copy of the link's markers
            new = self.plots[pid] = self._new(name)
            new.enabled = old.enabled
            if peer is not None and cls.LINK_DOMAIN is not None and cls.LINK_DOMAIN == self.plots[peer].LINK_DOMAIN:
                self.link(pid, peer) # the link's markers come back with it, carrying ours too would duplicate them
            elif cls.MARKERS and getattr(old, "own_markers", None) is not None:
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
                if other.setting(key) is not None:
                    other.apply(other.setting(key))

    def sharing(self, pid: str, s) -> list[Plot]:
        """The plots that see the value of setting `s` of plot `pid`"""
        plot = self.get(pid)
        if s.scope == "global":
            return list(self.plots.values())
        if s.scope == "link" and plot.link is not None:
            return [self.plots[m] for m in plot.link.members]
        return [plot]

    def set_global(self, key: str, value):
        s = by_key(GLOBAL_SETTINGS, key)
        if s is None:
            raise ValueError(f"unknown global setting {key!r}")
        with self.lock:
            self.globals[key] = s.parse(value)
            for plot in self.plots.values():
                plot.apply(s)

    # --- links --- #
    def linkable(self, pid: str) -> list[str]:
        """Plots `pid` can be linked to"""
        dom = self.get(pid).LINK_DOMAIN
        if dom is None:
            return []
        return [o for o, p in self.plots.items() if o != pid and p.LINK_DOMAIN == dom]

    def link(self, pid: str, target: str) -> str:
        """Link `pid` to `target` (joining target's link if it has one), returns the link id.
        `pid` takes on the link's values; its markers join the shared set"""
        with self.lock:
            plot, other = self.get(pid), self.get(target)
            if pid == target:
                raise ValueError("can not link a plot to itself")
            if plot.LINK_DOMAIN is None or plot.LINK_DOMAIN != other.LINK_DOMAIN:
                raise ValueError(f"{plot.NAME} can not be linked to {other.NAME}")
            if plot.link is not None:
                if plot.link is other.link:
                    return plot.link.id
                self.unlink(pid)
            link = other.link
            if link is None:
                link = Link(f"L{next(self._link_ids)}", self._link_values(other), getattr(other, "own_markers", None))
                self.links[link.id] = link
                link.members.append(target)
                other.link = link
            for k, v in self._link_values(plot).items():
                link.values.setdefault(k, v) # a key the link lacks keeps the joining plot's value
            if link.markers is None:
                link.markers = getattr(plot, "own_markers", None)
            elif getattr(plot, "own_markers", None) is not None and plot.own_markers is not link.markers:
                link.markers.merge(plot.own_markers)
            link.members.append(pid)
            plot.link = link
            plot.reset()
            return link.id

    @staticmethod
    def _link_values(plot: Plot) -> dict:
        return {s.key: getattr(plot, s.key) for s in plot.SETTINGS if s.scope == "link"}

    def unlink(self, pid: str):
        """Take `pid` out of its link keeping the values and markers it had. A link left with one plot goes away"""
        with self.lock:
            plot = self.get(pid)
            link = plot.link
            if link is None:
                return
            self._leave(plot, link, last=False)
            link.members.remove(pid)
            if len(link.members) == 1:
                last = self.plots[link.members[0]]
                self._leave(last, link, last=True)
                link.members.clear()
            if not link.members:
                del self.links[link.id]

    @staticmethod
    def _leave(plot: Plot, link: Link, last: bool):
        for s in plot.SETTINGS:
            if s.scope == "link" and s.key in link.values:
                plot._cfg[s.key] = link.values[s.key]
        if link.markers is not None and hasattr(plot, "own_markers"):
            plot.own_markers = link.markers if last else link.markers.copy()
        if link.auto is not None and hasattr(plot, "_auto"):
            plot._auto = link.auto
        plot.link = None

    # --- layouts --- #
    def clear(self):
        """Remove every plot and tab but an empty "Main". Ids keep counting up, so a frame of an old plot never
        lands on a new one"""
        with self.lock:
            self.plots.clear()
            self.tabs = [Tab("Main")]
            self.active = 0
            self.links.clear()

    def apply(self, spec: LayoutSpec):
        """Replace every plot and tab by the ones of `spec` (see plots.layout), validate it first. Globals the
        spec leaves out go back to their defaults. Linked plots take the first member's "link" values"""
        validate(spec)
        with self.lock:
            self.clear()
            self.globals.update(default_globals(**spec.globals)) # in place, plots share the dict
            made: list[tuple[str, PlotSpec]] = []
            def make(p: PlotSpec) -> str:
                pid = f"p{next(self._ids)}"
                self.plots[pid] = self._new(p.type, **p.settings)
                made.append((pid, p))
                return pid
            self.tabs = [Tab(t.name, tree.map_leaves(t.root, make)) for t in spec.tabs]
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
                    self.plots[pid].markers.add(m["kind"], **{k: v for k, v in m.items() if k != "kind"})

    def to_spec(self) -> LayoutSpec:
        """The tabs and plots as a LayoutSpec: values that differ from the defaults, links, markers, sizes"""
        with self.lock:
            names = {lid: f"link{i}" for i, lid in enumerate(self.links, 1)}
            done: set[str] = set() # links whose markers are written
            def spec(pid: str) -> PlotSpec:
                plot = self.plots[pid]
                settings = _changed(plot.SETTINGS, plot.own_values())
                markers = []
                if plot.MARKERS and (plot.link is None or plot.link.id not in done):
                    markers = [_marker_spec(m) for m in plot.markers.describe()]
                if plot.link is not None:
                    done.add(plot.link.id)
                return PlotSpec(plot.NAME, settings, names[plot.link.id] if plot.link is not None else None, markers)
            tabs = [TabSpec(t.name, tree.map_leaves(t.root, spec)) for t in self.tabs]
            defaults = default_globals()
            return LayoutSpec(tabs, {k: v for k, v in self.globals.items() if v != defaults[k]}, self.active)

    def reset(self):
        with self.lock:
            for plot in self.plots.values():
                plot.reset()

    def describe(self) -> dict:
        """json-serializable plots and layout, for views"""
        with self.lock:
            return {
                "tabs": [{"name": t.name, "root": tree.to_json(t.root, str)} for t in self.tabs],
                "active": self.active,
                "links": {lid: list(link.members) for lid, link in self.links.items()},
                "globals": {"fields": [s.to_dict() for s in GLOBAL_SETTINGS], "settings": dict(self.globals)},
                "plots": {pid: {
                    "name": plot.NAME, "title": plot.TITLE,
                    "fields": plot.fields(), "settings": plot.settings(), "actions": list(plot.ACTIONS),
                    "link": plot.link.id if plot.link is not None else None, "linkable": self.linkable(pid),
                    **({"markers": plot.markers.describe(), "marker_kinds": plot.markers.kinds()} if plot.MARKERS else {}),
                } for pid, plot in self.plots.items()},
            }

    def update(self, on_error=None) -> dict:
        """Run the plots of the active tab on the source's current block, returns {pid: Frame}. A plot that fails is
        skipped, on_error(what, exception) says so (without it the traceback goes to stderr: failures are not silent)"""
        frames = {}
        with self.lock:
            for pid in self.visible():
                plot = self.plots[pid]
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
