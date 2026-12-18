"""The markers of a plot (or of a link)"""

import time

import numpy as np

from ..frame import Band, Marker, Table, TableRow, Trace
from .core import COLUMNS, MARKER_KINDS, Context, MarkerKind


class MarkerSet:
    """The markers of one plot, or of every plot of a link, M1, M2, ... in the order they were added.
    A set holds no plot: each plot evaluates it against its own trace. Not thread safe: changed only through the
    controller, under its lock"""
    def __init__(self):
        self.items: dict[str, dict] = {} # id -> {"kind": name, "params": {...}}
        self.positions: dict[str, tuple[float, float]] = {} # id -> (freq, level) of each marker as last evaluated
        self._next = 1
        self.log: list[tuple[float, str, str, float, float]] = [] # (time, marker, PASS / FAIL, margin dB, freq): limits changing verdict
        self._verdicts: dict[str, str] = {}

    def __len__(self):
        return len(self.items)

    def copy(self) -> "MarkerSet":
        out = MarkerSet()
        out.items = {mid: {"kind": it["kind"], "params": dict(it["params"])} for mid, it in self.items.items()}
        out._next = self._next
        out.log = list(self.log)
        return out

    def merge(self, other: "MarkerSet"):
        """Take in the markers of `other` under new ids. Delta markers keep pointing at their renumbered reference"""
        renamed = {}
        for mid in other.items:
            renamed[mid] = f"M{self._next}"
            self._next += 1
        for mid, it in other.items.items():
            params = dict(it["params"])
            for k, v in params.items():
                if k == "ref" and isinstance(v, str) and v.strip().upper() in renamed:
                    params[k] = renamed[v.strip().upper()]
            self.items[renamed[mid]] = {"kind": it["kind"], "params": params}

    def _kind(self, name: str) -> MarkerKind:
        return MARKER_KINDS.get(name)()

    def add(self, kind: str, **params) -> str:
        cls = MARKER_KINDS.get(kind)
        values = {}
        for s in cls.PARAMS:
            values[s.key] = s.parse(params.pop(s.key, s.default))
        if params:
            raise ValueError(f"{kind} has no setting {', '.join(params)}")
        mid = f"M{self._next}"
        self._next += 1
        self.items[mid] = {"kind": kind, "params": values}
        return mid

    def _get(self, mid: str) -> dict:
        try:
            return self.items[str(mid).upper()]
        except KeyError:
            raise ValueError(f"unknown marker {mid!r}") from None

    def set_many(self, mid: str, values: dict):
        """Change several settings of a marker at once, all or none (a drag moves its center and width together)"""
        item = self._get(mid)
        params = {s.key: s for s in MARKER_KINDS.get(item["kind"]).PARAMS}
        parsed = {}
        for key, value in values.items():
            if key not in params:
                raise ValueError(f"{item['kind']} has no setting {key!r}")
            parsed[key] = params[key].parse(value)
        item["params"].update(parsed)

    def remove(self, mid: str):
        self._get(mid)
        del self.items[str(mid).upper()]
        self._verdicts.pop(str(mid).upper(), None)

    def set(self, mid: str, key: str, value):
        item = self._get(mid)
        for s in MARKER_KINDS.get(item["kind"]).PARAMS:
            if s.key == key:
                item["params"][key] = s.parse(value)
                return
        raise ValueError(f"{item['kind']} has no setting {key!r}")

    def describe(self) -> list[dict]:
        """json-serializable markers with their editable settings, for views"""
        return [{"id": mid, "kind": it["kind"], "params": dict(it["params"]),
                 "fields": [s.to_dict() for s in MARKER_KINDS.get(it["kind"]).PARAMS],
                 "actions": list(MARKER_KINDS.get(it["kind"]).ACTIONS)} for mid, it in self.items.items()]

    @staticmethod
    def kinds() -> dict[str, list[dict]]:
        return {name: [s.to_dict() for s in cls.PARAMS] for name, cls in MARKER_KINDS.items()}

    def act(self, mid: str, action: str, ctx: Context):
        """Run marker `mid`'s action on the plot's latest trace"""
        item = self._get(mid)
        kind = self._kind(item["kind"])
        if action not in kind.ACTIONS:
            raise ValueError(f"{item['kind']} has no action {action!r}, it has: {', '.join(kind.ACTIONS) or 'none'}")
        kind.act(ctx, str(mid).upper(), item["params"], action)

    LOG_MAX = 1000

    def overall(self) -> str | None:
        """The limits together: FAIL when any limit fails now, PASS when there are limits and all pass, None without any"""
        seen = set(self._verdicts.values())
        return "FAIL" if "FAIL" in seen else "PASS" if seen else None

    def evaluate(self, ctx: Context) -> tuple[list[Marker], list[Band], list[Trace], Table | None, dict]:
        """Markers, bands and lines to draw, the table, and the numbers measured ({"M1 level": (value, unit)}), on the
        plot's latest trace. A limit that changes verdict is logged (`log`)"""
        if not self.items:
            return [], [], [], None, {}
        marks, bands, traces, rows, values = [], [], [], [], {}
        self.positions = {}
        for mid, it in self.items.items():
            kind = self._kind(it["kind"])
            res = kind.evaluate(ctx, mid, it["params"])
            if res.at is not None:
                ctx.found[mid] = res.at
                self.positions[mid] = res.at
            marks += res.marks
            bands += res.bands
            traces += res.traces
            if res.verdict is not None and self._verdicts.get(mid) != res.verdict[0]:
                self._verdicts[mid] = res.verdict[0]
                self.log.append((time.time(), mid, *res.verdict))
                del self.log[:-self.LOG_MAX]
            for name, v, unit in res.values:
                if np.isfinite(v):
                    values[f"{mid} {name}"] = (float(v), unit)
            for k, cells in enumerate(res.rows):
                rows.append(TableRow(mid if k == 0 else "", [mid, it["kind"], *cells] if k == 0 else ["", "", *cells]))
        return marks, bands, traces, Table(COLUMNS, rows), values

