"""Links: plots sharing their "link" scope settings, markers and resolved auto ref level"""
import itertools
import threading
from typing import TYPE_CHECKING

from .base import Plot


class Link:
    """Plots sharing their "link" scope settings, one resolved auto ref level and one marker set"""
    def __init__(self, lid: str, values: dict, markers=None):
        self.id = lid
        self.members: list[str] = []
        self.values = values  # link scope key -> value
        self.auto: float | None = None    # the ref level "auto" resolved to, shared by the members whose levels compare
        self.auto_key: int | None = None  # what it was resolved for (FreqPlot.level_key)
        self.markers = markers
        self._seen: dict[int, tuple] = {} # member -> (block, fresh for, tag, peak, floor) of what it last showed

    def extremes(self, plot, tag: tuple, peak: float, floor: float) -> tuple[float, float]:
        """Note a member's peak and noise floor; the highest peak and lowest floor of the members showing now whose
        levels compare (`tag`)"""
        seq, epoch = plot.source.seq, plot.source.epoch
        self._seen[id(plot)] = ((epoch, seq), 2 * plot.every, tag, peak, floor)
        now = [v for v in self._seen.values() if v[2] == tag and v[0][0] == epoch and seq - v[0][1] <= v[1]]
        return max(v[3] for v in now), min(v[4] for v in now)


class LinksMixin:
    """The link operations of a PlotSet (they read its `plots`, `links` and `lock`)"""
    # the PlotSet's, declared for type checkers (an annotation alone sets nothing)
    _plots: dict[str, Plot]
    links: dict[str, Link]
    _link_ids: itertools.count
    lock: threading.RLock

    if TYPE_CHECKING:
        def get(self, pid: str) -> Plot: ...

    def linkable(self, pid: str) -> list[str]:
        """Plots `pid` can be linked to"""
        dom = self.get(pid).LINK_DOMAIN
        if dom is None:
            return []
        return [o for o, p in self._plots.items() if o != pid and dom == p.LINK_DOMAIN]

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
                link = Link(f"L{next(self._link_ids)}", self._link_values(other), other.own_markers)
                self.links[link.id] = link
                link.members.append(target)
                other.link = link
            for k, v in self._link_values(plot).items():
                link.values.setdefault(k, v) # a key the link lacks keeps the joining plot's value
            if link.markers is None:
                link.markers = plot.own_markers
            elif plot.own_markers is not None and plot.own_markers is not link.markers:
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
            plot.leave_link(link, last=False)
            link.members.remove(pid)
            if len(link.members) == 1:
                last = self._plots[link.members[0]]
                last.leave_link(link, last=True)
                link.members.clear()
            if not link.members:
                del self.links[link.id]
