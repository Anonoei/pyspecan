"""The tabs of a PlotSet: each a name and a split tree of plot ids, one shown at a time"""
import itertools
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import tree
from .layout import tab_name


@dataclass
class Tab:
    """A view tab: its name and its split tree of plot ids (None while empty)"""
    name: str
    root: "tree.Split | str | None" = None


class TabsMixin:
    """The tab operations of a PlotSet (they read its `tabs`, `active`, `plots` and `lock`)"""
    # the PlotSet's, declared for type checkers (an annotation alone sets nothing)
    _tabs: list[Tab]
    active: int
    lock: threading.RLock

    if TYPE_CHECKING:
        def remove(self, pid: str) -> None: ...

    def _tab(self, i) -> Tab:
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(self._tabs):
            raise ValueError(f"unknown tab {i!r}, there are {len(self._tabs)}")
        return self._tabs[i]

    def visible(self) -> list[str]:
        """The plot ids of the active tab, in tree order"""
        return tree.leaves(self._tabs[self.active].root)

    def add_tab(self, name: str | None = None) -> int:
        """Add an empty tab at the end, returns its index"""
        with self.lock:
            names = {t.name for t in self._tabs}
            if name is None:
                name = next(f"Tab {n}" for n in itertools.count(len(self._tabs) + 1) if f"Tab {n}" not in names)
            self._tabs.append(Tab(tab_name(name)))
            return len(self._tabs) - 1

    def rename_tab(self, i: int, name: str):
        with self.lock:
            self._tab(i).name = tab_name(name)

    def remove_tab(self, i: int):
        """Remove a tab and its plots. The last tab stays"""
        with self.lock:
            t = self._tab(i)
            if len(self._tabs) == 1:
                raise ValueError("the last tab can not be removed")
            for pid in tree.leaves(t.root):
                self.remove(pid)
            del self._tabs[i]
            if self.active > i or self.active == len(self._tabs):
                self.active -= 1

    def move_tab(self, i: int, to: int):
        """Move tab `i` to index `to`, the active tab stays the active one"""
        with self.lock:
            shown = self._tabs[self.active]
            t = self._tab(i)
            self._tab(to)
            del self._tabs[i]
            self._tabs.insert(to, t)
            self.active = self._tabs.index(shown)

    def show_tab(self, i: int):
        with self.lock:
            self._tab(i)
            self.active = i
