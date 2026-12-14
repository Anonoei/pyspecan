"""Split trees: how the plots of a tab share its area

A tab's area is a tree. A leaf is one plot (a plot id in a `PlotSet`, a `PlotSpec` in a `LayoutSpec`), a `Split` lays
its children side by side ("h", left to right) or stacked ("v", top to bottom), each taking its fraction (`sizes`) of
the split's length. So a plot can be as tall as two stacked ones beside it:

    Split("h", ["p1", Split("v", ["p2", "p3"])], [0.6, 0.4])     p1 | p2
                                                                 p1 | p3

Trees are kept normal (`normalize`): no split with one child, no split inside a split of the same direction, sizes
summing to 1. Leaves are compared with ==, the plot ids of a tree are unique. A split is addressed by its path, the
child indexes from the root ([] is the root, [1] its second child).
"""
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import TypeGuard

DIRS = ("h", "v")
EDGES = {"left": ("h", 0), "right": ("h", 1), "above": ("v", 0), "below": ("v", 1)} # where -> (direction, after)

@dataclass
class Split:
    dir: str                              # "h": children left to right, "v": top to bottom
    children: list
    sizes: list[float] = field(default_factory=list) # fractions of the split's length, equal when left empty

    def __post_init__(self):
        if not self.sizes and self.children:
            self.sizes = [1 / len(self.children)] * len(self.children)

def is_split(node) -> TypeGuard["Split"]:
    return isinstance(node, Split)

def leaves(node) -> list:
    """The leaves left to right, top to bottom"""
    if node is None:
        return []
    if is_split(node):
        return [leaf for c in node.children for leaf in leaves(c)]
    return [node]

def map_leaves(node, fn: Callable):
    """A copy of the tree with every leaf replaced by fn(leaf), in `leaves` order"""
    if node is None:
        return None
    if is_split(node):
        return Split(node.dir, [map_leaves(c, fn) for c in node.children], list(node.sizes))
    return fn(node)

def normalize(node):
    """Drop empty children (None), collapse a split of one child, merge a child split of the same direction into its
    parent (its children keep their share), sizes summing to 1"""
    if not is_split(node):
        return node
    children, sizes = [], []
    for c, s in zip(node.children, node.sizes):
        c = normalize(c)
        if c is None:
            continue
        if is_split(c) and c.dir == node.dir:
            total = sum(c.sizes) or 1
            children.extend(c.children)
            sizes.extend(s * cs / total for cs in c.sizes)
        else:
            children.append(c)
            sizes.append(s)
    if not children:
        return None
    if len(children) == 1:
        return children[0]
    total = sum(sizes)
    sizes = [s / total for s in sizes] if total > 0 else [1 / len(sizes)] * len(sizes)
    return Split(node.dir, children, sizes)

def remove(node, leaf):
    """The tree without `leaf`, its neighbours take its space"""
    if node is None:
        return None
    if not is_split(node):
        return None if node == leaf else node
    return normalize(Split(node.dir, [remove(c, leaf) for c in node.children], list(node.sizes)))

def dock(node, leaf, target=None, where: str = "end"):
    """The tree with `leaf` added beside `target`: on its "left" / "right" / "above" / "below" half, or "end" under
    everything (no target needed). Beside a target in a split of the same direction it shares the target's space,
    otherwise the target's place is split in two"""
    if where == "end":
        if node is None:
            return leaf
        n = len(node.children) if is_split(node) and node.dir == "v" else 1
        return normalize(Split("v", [node, leaf], [n / (n + 1), 1 / (n + 1)]))
    if where not in EDGES:
        raise ValueError(f"unknown place {where!r}, use {', '.join([*EDGES, 'end'])}")
    d, after = EDGES[where]
    found = False

    def go(n):
        nonlocal found
        if is_split(n):
            if n.dir == d and target in n.children:
                found = True
                i = n.children.index(target)
                children, sizes = list(n.children), list(n.sizes)
                sizes[i] /= 2
                children.insert(i + after, leaf)
                sizes.insert(i + after, sizes[i])
                return Split(d, children, sizes)
            return Split(n.dir, [go(c) for c in n.children], list(n.sizes))
        if n == target:
            found = True
            return Split(d, [target, leaf] if after else [leaf, target])
        return n
    out = normalize(go(node))
    if not found:
        raise ValueError(f"{target!r} is not in this tab")
    return out

def outline(node, name: Callable = str) -> str:
    """The tree on one line: side by side joined by " | ", stacked by " / ", nested splits in parentheses.
    "(p1 | p2) / p3": p1 and p2 side by side, over p3"""
    if node is None:
        return ""
    if not is_split(node):
        return name(node)
    sep = " | " if node.dir == "h" else " / "
    return sep.join(f"({outline(c, name)})" if is_split(c) else name(c) for c in node.children)

def node_at(node, path: list[int]):
    """The node at `path` (child indexes from the root)"""
    for i in path:
        if not is_split(node) or not 0 <= i < len(node.children):
            raise ValueError(f"no split at {list(path)}")
        node = node.children[i]
    return node

def check_sizes(sizes, n: int) -> list[float]:
    """`sizes` for a split of n children, normalized; raises ValueError naming what is wrong"""
    if not isinstance(sizes, (list, tuple)) or len(sizes) != n:
        raise ValueError(f"a split of {n} needs {n} sizes")
    try:
        out = [float(s) for s in sizes]
    except (TypeError, ValueError):
        raise ValueError("sizes are numbers") from None
    if any(not s > 0 or s == float("inf") for s in out):
        raise ValueError("sizes are positive numbers")
    total = sum(out)
    return [s / total for s in out]

def splits(node, path=()) -> Iterator[tuple[list[int], "Split"]]:
    """(path, Split) of every split, outer first"""
    if is_split(node):
        yield list(path), node
        for i, c in enumerate(node.children):
            yield from splits(c, (*path, i))

# --- json: a split is {"split": "h" | "v", "sizes": [...], "children": [...]}, a leaf is whatever leaf_out gives --- #
def to_json(node, leaf_out: Callable):
    if node is None:
        return None
    if is_split(node):
        return {"split": node.dir, "sizes": [round(s, 4) for s in node.sizes],
                "children": [to_json(c, leaf_out) for c in node.children]}
    return leaf_out(node)

_SPLIT_KEYS = {"split", "sizes", "children"}

def from_json(d, leaf_in: Callable, where: str = "layout"):
    """The tree of `d` with every leaf read by leaf_in(leaf json), shapes checked"""
    if d is None:
        return None
    if isinstance(d, dict) and "split" in d:
        if extra := set(d) - _SPLIT_KEYS:
            raise ValueError(f"{where}: unknown split key(s) {', '.join(sorted(extra))}")
        if d["split"] not in DIRS:
            raise ValueError(f"{where}: a split is \"h\" (side by side) or \"v\" (stacked), not {d['split']!r}")
        children = d.get("children")
        if not isinstance(children, list) or not children:
            raise ValueError(f"{where}: a split has a list of children")
        sizes = check_sizes(d["sizes"], len(children)) if d.get("sizes") is not None else []
        return Split(d["split"], [from_json(c, leaf_in, where) for c in children], sizes)
    return leaf_in(d)
