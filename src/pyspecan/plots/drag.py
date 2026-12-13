"""Drawing, moving and resizing markers with a mouse, independent of the view

The python side of what the web view does in the page (app-draw.js: hitTest, dragged, commitDrag), for views drawn in
python (tk). A view maps between data and its own pixels, these functions do the rest:

- `hit_test` finds the marker, level line or band edge under the pointer
- `Drag.to` follows the pointer
- `preview` draws the dragged axis before the plot hears about it
- `commit` turns a finished drag into the marker add / set (or plot setting) to send

Points, vlines and bands are dragged along x, hlines (levels) along y. A mark whose `owner` is "" edits
a setting of the plot itself. An image's level scale (`frame.Levels`) is a two-ended slider: `scale_hit` grabs the
handle nearer the pointer, which moves along the scale's levels ("scale"), a step inside the other end.
"""
from dataclasses import dataclass, replace
from typing import Callable

from .frame import GREEN, Axis, Band, Levels

TOOLS = ("channel", "acpr", "obw", "point", "off") # what dragging over empty space draws, a click draws a point
EDGE_PX = 6     # how near (pixels) a band edge or marker has to be to grab it
MIN_DRAG_PX = 6 # a drag narrower than this draws nothing
MARK_PX = 12    # how near (pixels, vertically) a point marker's triangle has to be

@dataclass
class Drag:
    """A press on an axis: grabbing a marker ("marker"), a level line ("level", lo / hi are its y), a band
    edge ("left" / "right") or body ("move"), or drawing a new marker ("new")"""
    i: int                       # axis index
    mode: str
    lo: float
    hi: float
    owner: str = ""
    edit: str | tuple[str, str] | None = None
    start: float = 0.0           # data x where it started
    lo0: float = 0.0
    hi0: float = 0.0
    moved: bool = False
    committed: bool = False      # sent, kept on screen until the plot's answer arrives
    which: str = ""              # scale: the handle ("lo" / "hi")
    other: float = 0.0           # scale: the other handle's level
    shown: tuple[float, float] | None = None # scale: the levels it shows, held while dragging

    def __post_init__(self):
        self.lo0, self.hi0 = self.lo, self.hi

    def to(self, x: float, px_moved: float, y: float | None = None):
        """Follow the pointer to data (x, y), `px_moved`: how far in pixels it is from the start (along y
        for a level, a scale)"""
        if self.mode == "scale":
            if y is not None:
                step = (self.shown[1] - self.shown[0]) / 200 if self.shown else 0.1
                y = min(y, self.other - step) if self.which == "lo" else max(y, self.other + step)
                self.lo = self.hi = y
            self.moved = True # a press on the scale moves the handle there
            return
        if self.mode == "level":
            if y is not None:
                self.lo = self.hi = y
        elif self.mode == "left":
            self.lo = min(x, self.hi)
        elif self.mode == "right":
            self.hi = max(x, self.lo)
        elif self.mode == "move":
            dx = x - self.start
            self.lo, self.hi = self.lo0 + dx, self.hi0 + dx
        elif self.mode == "marker":
            self.lo = self.hi = x
        else: # new: lo is where it started
            self.hi = x
        self.moved = self.moved or abs(px_moved) > 2

    @property
    def span(self) -> tuple[float, float]:
        return min(self.lo, self.hi), max(self.lo, self.hi)

Px = Callable[[float], float]

def _in_y(b: Band, axis: Axis, py: float | None, level_py: Px | None) -> bool:
    """Is pixel row `py` inside the band's y span. Always, for a band without one, an axis without levels
    or an open edge on an axis without a y range"""
    if py is None or level_py is None or (b.ylo is None and b.yhi is None):
        return True
    lo = b.ylo if b.ylo is not None else axis.ymin
    hi = b.yhi if b.yhi is not None else axis.ymax
    if lo is None or hi is None:
        return True
    a, z = sorted((level_py(lo), level_py(hi)))
    return a - EDGE_PX <= py <= z + EDGE_PX

def hit_test(axis: Axis, i: int, to_px: Px, px: float, py: float | None = None, to_py: Px | None = None,
             level_py: Px | None = None) -> Drag | None:
    """The draggable mark under the pointer at pixel (px, py) of axis `i`, None for empty space.
    Point markers come first (they sit on top of bands); on an axis with levels (`to_py` given: where a
    point's triangle is drawn) the pointer has to be near the triangle too. Then level lines (`level_py`
    given: data y -> pixel), band edges (the nearer one), then band bodies, the last drawn first. A band
    with a y span is only hit inside it"""
    image = axis.image is not None or to_py is None or py is None
    for m in axis.markers:
        if not m.edit or m.kind == "hline" or abs(to_px(m.x) - px) > EDGE_PX:
            continue
        if m.kind == "vline" or image or abs(to_py(m.y) - py) <= MARK_PX: # type: ignore[misc]
            return Drag(i, "marker", m.x, m.x, m.owner, m.edit)
    if level_py is not None and py is not None:
        for m in axis.markers:
            if m.edit and m.kind == "hline" and abs(level_py(m.y) - py) <= EDGE_PX:
                return Drag(i, "level", m.y, m.y, m.owner, m.edit)
    bands = [b for b in axis.bands if b.edit and _in_y(b, axis, py, level_py)][::-1]
    for b in bands:
        a, z = to_px(b.lo), to_px(b.hi)
        near_a, near_z = abs(a - px) <= EDGE_PX, abs(z - px) <= EDGE_PX
        if near_a and (not near_z or abs(a - px) <= abs(z - px)):
            return Drag(i, "left", b.lo, b.hi, b.owner, b.edit)
        if near_z:
            return Drag(i, "right", b.lo, b.hi, b.owner, b.edit)
    for b in bands:
        if to_px(b.lo) < px < to_px(b.hi):
            return Drag(i, "move", b.lo, b.hi, b.owner, b.edit)
    return None

def scale_hit(levels: Levels, i: int, level_py: Px, py: float) -> Drag | None:
    """The handle of a level scale nearer pixel row `py` (`level_py`: level -> pixel row on the scale), None when
    its levels can not be changed"""
    if not levels.edit:
        return None
    which = "hi" if abs(level_py(levels.hi) - py) <= abs(level_py(levels.lo) - py) else "lo"
    v = levels.hi if which == "hi" else levels.lo
    return Drag(i, "scale", v, v, edit=levels.edit[1] if which == "hi" else levels.edit[0], which=which,
                other=levels.lo if which == "hi" else levels.hi, shown=levels.range())

def preview(axis: Axis, drag: Drag | None, i: int) -> Axis:
    """`axis` (axis `i`) with what is being dragged where the pointer is. The axis given is not changed"""
    if drag is None or drag.i != i:
        return axis
    if drag.mode == "scale":
        return axis if axis.levels is None else replace(axis, levels=replace(axis.levels, shown=drag.shown, **{drag.which: drag.lo}))
    lo, hi = drag.span
    if drag.mode == "new":
        return replace(axis, bands=[*axis.bands, Band(lo, hi, GREEN, 0.15, "", edit=("freq", "bw"))])
    if drag.mode == "marker":
        return replace(axis, markers=[replace(m, x=drag.lo) if _same(m, drag) and m.kind != "hline" else m for m in axis.markers])
    if drag.mode == "level":
        return replace(axis, markers=[replace(m, y=drag.lo) if _same(m, drag) and m.kind == "hline" else m for m in axis.markers])
    # only the band grabbed: a plot's own boxes (found signals) share owner and settings, so it is the one of them
    # nearest where the grabbed one was
    same = [j for j, b in enumerate(axis.bands) if b.owner == drag.owner and b.edit and b.edit[1] == drag.edit[1]] # type: ignore[index]
    if not same:
        return axis
    centre, width = (drag.lo0 + drag.hi0) / 2, abs(drag.hi0 - drag.lo0)
    k = min(same, key=lambda j: abs((axis.bands[j].lo + axis.bands[j].hi) / 2 - centre) + abs(abs(axis.bands[j].hi - axis.bands[j].lo) - width))
    return replace(axis, bands=[replace(b, lo=lo, hi=hi) if j == k else b for j, b in enumerate(axis.bands)])

def _same(m, drag: Drag) -> bool:
    return bool(m.edit) and m.owner == drag.owner and m.edit == drag.edit

def settled(axis: Axis, drag: Drag) -> bool:
    """Does `axis` (a frame drawn after the drag was sent) show the dropped geometry, so the preview can go.
    Markers snap to bins, so near is enough: within half a percent of the axis"""
    if drag.mode == "new":
        return True
    if drag.mode == "scale":
        return axis.levels is not None and abs(getattr(axis.levels, drag.which) - drag.lo) <= 0.2
    tol = abs((axis.xmax or 0.0) - (axis.xmin or 0.0)) * 0.005 or 1.0
    if drag.mode == "marker":
        return any(_same(m, drag) and abs(m.x - drag.lo) <= tol for m in axis.markers)
    if drag.mode == "level":
        ytol = abs((axis.ymax or 0.0) - (axis.ymin or 0.0)) * 0.005 or 1e-9
        return any(_same(m, drag) and abs(m.y - drag.lo) <= ytol for m in axis.markers)
    lo, hi = drag.span
    return any(b.owner == drag.owner and b.edit and abs(b.lo - lo) <= tol and abs(b.hi - hi) <= tol for b in axis.bands)

def hz(v: float) -> str:
    """A plain number of Hz, marker settings parse it like "1.2M" """
    return f"{v:.1f}"

def num(v: float) -> str:
    """A plain number for a level setting"""
    return f"{v:.6g}"

def commit(tool: str, drag: Drag, wide: bool) -> tuple[str, str, dict] | None:
    """What a finished drag means: ("add", kind, params), ("set", marker id, params), ("plot", "", settings)
    for a mark of the plot itself, or None for nothing. `wide`: the drag covered at least MIN_DRAG_PX pixels.
    A plain click on an existing marker does nothing, on a box of the plot's (a found signal) it applies the box"""
    lo, hi = drag.span
    if drag.mode == "new":
        if tool == "point" and not wide:
            return "add", "point", {"freq": hz(drag.hi)}
        if tool in ("channel", "acpr", "obw") and wide:
            key = "span" if tool == "obw" else "bw"
            return "add", tool, {"freq": hz((lo + hi) / 2), key: hz(hi - lo)}
        return None
    if not drag.moved:
        if drag.mode in ("move", "left", "right") and not drag.owner and isinstance(drag.edit, tuple): # a click on a box of the plot picks it (a narrow one is all edge)
            return "plot", "", {drag.edit[0]: hz((lo + hi) / 2), drag.edit[1]: hz(max(hi - lo, 1.0))}
        return None
    op = "set" if drag.owner else "plot"
    if drag.mode == "scale":
        return "plot", "", {drag.edit: f"{drag.lo:.1f}"} # type: ignore[dict-item]
    if drag.mode == "level":
        return op, drag.owner, {drag.edit: num(drag.lo)} # type: ignore[dict-item]
    if drag.mode == "marker":
        return op, drag.owner, {drag.edit: hz(drag.lo)} # type: ignore[dict-item]
    center, width = drag.edit # type: ignore[misc]
    return op, drag.owner, {center: hz((lo + hi) / 2), width: hz(max(hi - lo, 1.0))}
