"""Drawing a Frame's axes with matplotlib: traces, markers, bands, images, surfaces and their ticks"""
import math
import tkinter as tk
from typing import TYPE_CHECKING

import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from matplotlib.ticker import FixedLocator, FuncFormatter, ScalarFormatter
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

from ... import settings
from ...backend.mpl.color import cmap
from ...backend.mpl.plot import BlitPlot
from ...plots.format import fmt_log10
from ...plots.frame import CAMERAS, Axis, Frame, Image, fmt_time
from ...plots.parse import fmt_hz


def bars(left: np.ndarray, right: float, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """(n, 4, 2) corners of n horizontal bars from `left` to `right`, `lo` to `hi`: one array, not an object a bar"""
    right_ = np.full(len(left), right)
    return np.stack([np.stack(c, axis=1) for c in ((left, lo), (right_, lo), (right_, hi), (left, hi))], axis=1)

def hz_tick(v: float) -> str:
    """A frequency as a short tick label: 62.5k, -1.2M, 500"""
    for scale, suffix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if abs(v) >= scale:
            return f"{v / scale:.4g}{suffix}"
    return f"{v:.4g}"


DIVS = 10 # divisions across and up, as an analyzer's screen (and the web view)
DIV_LINE = (1.0, 1.0, 1.0, 0.22) # the division lines, over the data


def label_room(*labels: str) -> float:
    """The px between tick labels that keeps the widest of `labels` clear of the next"""
    return max(72.0, 8.0 * max(len(s) for s in labels) + 16.0)

def label_step(px: float, room: float) -> int:
    """Label every this many divisions: the first of 1, 2, 5, 10 leaving `room` px between labels"""
    return next((k for k in (1, 2, 5) if k * px >= room), DIVS)


def div_grid(mpl_ax, xlines: bool) -> LineCollection:
    """The division lines in axes fractions (they never move), drawn over the traces"""
    segs = [[(0.0, i / DIVS), (1.0, i / DIVS)] for i in range(1, DIVS)]
    if xlines:
        segs += [[(i / DIVS, 0.0), (i / DIVS, 1.0)] for i in range(1, DIVS)]
    return LineCollection(segs, colors=[DIV_LINE], linewidths=0.8, transform=mpl_ax.transAxes, zorder=2.5)

def mark_y(ax, v: float) -> float:
    """The level a point marker's triangle is drawn at: on the plot even when its level is off the range"""
    lo, hi = sorted(ax.get_ylim())
    v = float(min(max(v, lo), hi)) if np.isfinite(v) else float(lo)
    top = ax.transData.transform((0.0, hi))[1] - settings.tkgui_axes.MARK_TOP_PX
    if ax.transData.transform((0.0, v))[1] > top:
        v = float(ax.transData.inverted().transform((0.0, top))[1])
    return v


if TYPE_CHECKING:
    from .host import Host
else:
    Host = object


class AxesMixin(Host):
    """Methods of PlotPane (they read its `mpl`, `plot` and `ctrl`)"""
    def _build(self, frame: Frame, sig):
        if self.canvas_widget is not None:
            self.canvas_widget.destroy()
        # no pyplot: it would also make a canvas for its default backend (a hidden gtk window, say)
        fig = Figure(figsize=(5, 5), layout="constrained")
        tk_canvas = FigureCanvasTkAgg(fig, master=self.fr_canv) # becomes fig.canvas
        self.plotter = BlitPlot(fig) # type: ignore
        n = len(frame.axes)
        scales = any(ax.levels is not None for ax in frame.axes)
        gs = fig.add_gridspec(n, 2, width_ratios=(1, 0.2)) if scales else None # a level scale beside an image
        for i, ax in enumerate(frame.axes):
            where = (gs[i, 0] if ax.levels is not None else gs[i, :]) if gs is not None else (n, 1, i + 1)
            where = where if isinstance(where, tuple) else (where,)
            mpl_ax = fig.add_subplot(*where, projection="3d") if ax.projection == "3d" else fig.add_subplot(*where)
            self.plotter.add_ax(i, mpl_ax)
            if ax.levels is not None:
                sax = fig.add_subplot(gs[i, 1]) # type: ignore[index]
                sax.set_xlim(0, 1)
                sax.set_xticks([])
                sax.yaxis.tick_right()
                sax.set_autoscale_on(False)
                self.plotter.add_ax(("scale", i), sax)
            mpl_ax.set_autoscale_on(False)
            if ax.projection == "3d":
                mpl_ax.grid(True, alpha=0.2)
            else: # the division lines are an artist of their own, drawn over the data; a log x keeps matplotlib's decades
                mpl_ax.grid(False)
                if ax.xlog:
                    mpl_ax.grid(True, axis="x", alpha=0.2)
                grid = div_grid(mpl_ax, xlines=not ax.xlog)
                mpl_ax.add_collection(grid)
                self.plotter.ax(i).add_artist("grid", grid)
            if ax.projection == "3d" and ax.aspect:
                mpl_ax.set_box_aspect(ax.aspect) # type: ignore
            elif ax.square:
                mpl_ax.set_box_aspect(1)
            if not ax.image:
                mpl_ax.locator_params(axis="x", nbins=5)
                mpl_ax.locator_params(axis="y", nbins=4 if ax.projection == "3d" else 8) # (3d: slanted, the labels run into each other)
        self.plotter.canvas.draw()
        self.canvas_widget = widget = tk_canvas.get_tk_widget()
        widget.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        fig.canvas.mpl_connect("button_press_event", self._on_press)
        fig.canvas.mpl_connect("motion_notify_event", self._on_motion)
        fig.canvas.mpl_connect("button_release_event", self._on_release)
        fig.canvas.mpl_connect("figure_leave_event", self._on_leave)
        fig.canvas.mpl_connect("resize_event", self._on_resize)
        self.drag = self.hover = None
        self.sig = sig
        self.lim = {}
        self.ticks = {} # (axis, "x" / "y") -> (what sets its ticks, lo, hi), to do again at another size
        self.drawn = {}
        self._scales_gs = gs
        self._fit_narrow([i for i, ax in enumerate(frame.axes) if ax.image is not None])

    def _on_resize(self, _event=None):
        """How many ticks can be labeled depends on how many pixels the axis has"""
        self._fit_narrow(self.images)
        for make, lo, hi in self.ticks.values():
            make(lo, hi)

    def _fit_narrow(self, images):
        """Too narrow for an image beside its labels (the layout gives up and cuts them off): without the y
        title and the level scale"""
        fig = self.plotter.fig # type: ignore[union-attr]
        wide = fig.get_size_inches()[0] * fig.dpi >= settings.tkgui_axes.NARROW_PX
        for i in images:
            self.plotter.ax(i).ax.yaxis.label.set_visible(wide) # type: ignore[union-attr]
            if self.plotter.has_ax(("scale", i)): # type: ignore[union-attr]
                self.plotter.ax(("scale", i)).ax.set_visible(wide) # type: ignore[union-attr]
        if self._scales_gs is not None:
            self._scales_gs.set_width_ratios((1, 0.2 if wide else 0.001))

    def _set_lim(self, i, name, lo, hi, setter, ticks=None):
        """Change an axis limit only when it changed, every change redraws the whole canvas"""
        cache = self.lim.setdefault(i, {})
        if cache.get(name) == (lo, hi):
            return
        cache[name] = (lo, hi)
        if ticks is not None: # before the limit: setting it draws the background, ticks and all
            self.ticks[(i, name)] = (ticks, lo, hi)
            ticks(lo, hi)
        setter(lo, hi)

    def _auto(self, i, name, lo, hi, setter, ticks=None):
        """Limits for an axis the plot leaves to autorange: grow to fit, never shrink"""
        cur = self.lim.setdefault(i, {}).get(name)
        if cur is not None and cur[0] <= lo and cur[1] >= hi and (hi - lo) > 0.25 * (cur[1] - cur[0]):
            return
        pad = (hi - lo) * 0.05 or 0.5
        self._set_lim(i, name, lo - pad, hi + pad, setter, ticks)

    def _draw_axis(self, i: int, ax: Axis):
        mpl = self.plotter.ax(i) # type: ignore
        if self.lim.setdefault(i, {}).get("xlog") != ax.xlog: # before the limits: a new scale resets the ticks
            self.lim[i] = {"xlog": ax.xlog}
            mpl.ax.set_xscale("log" if ax.xlog else "linear")
        # x / y limits
        traces = ax.traces
        if ax.image is not None:
            xmin, xmax = (ax.xmin, ax.xmax) if ax.xmin is not None else (0.0, float(ax.image.data.shape[1]))
        else:
            xmin, xmax = ax.xmin, ax.xmax
        if xmin is not None and xmax is not None:
            self._set_lim(i, "x", xmin, xmax, mpl.set_xlim, self._x_ticks(ax, mpl))
        elif traces:
            xs = [np.asarray(t.x) for t in traces if t.x is not None]
            if xs:
                self._auto(i, "x", min(float(x.min()) for x in xs), max(float(x.max()) for x in xs), mpl.set_xlim)
        if ax.ymin is not None and ax.ymax is not None:
            self._set_lim(i, "y", ax.ymin, ax.ymax, mpl.set_ylim, self._y_ticks(ax, mpl))
        elif ax.image is None and traces:
            ys = [np.asarray(t.y) for t in traces]
            self._auto(i, "y", min(float(y.min()) for y in ys), max(float(y.max()) for y in ys), mpl.set_ylim, self._y_ticks(ax, mpl))
        if ax.projection == "3d" and ax.zmin is not None:
            self._set_lim(i, "z", ax.zmin, ax.zmax, mpl.ax.set_zlim) # type: ignore
        if ax.projection == "3d" and ax.camera in CAMERAS and self.lim.setdefault(i, {}).get("camera") != ax.camera:
            self.lim[i]["camera"] = ax.camera # turn to the plot's camera once: a drag turns away from it
            az, el = CAMERAS[ax.camera]
            mpl.ax.view_init(elev=el, azim=math.degrees(math.atan2(-math.cos(math.radians(az)), -math.sin(math.radians(az))))) # type: ignore
        if ax.ylabel:
            mpl.ax.set_ylabel(ax.ylabel, fontsize="small" if len(self.plotter.fig.axes) > 2 else "medium") # type: ignore[union-attr]
        if self.lim.setdefault(i, {}).get("yfmt") != ax.yfmt:
            self.lim[i]["yfmt"] = ax.yfmt
            if ax.yfmt == "log10":
                mpl.ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_log10(v)))
            elif ax.yfmt == "freq":
                mpl.ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_hz(v)))
            elif ax.yfmt == "logfreq": # y holds log10 of a frequency
                mpl.ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_hz(10.0 ** v)))
            else:
                mpl.ax.yaxis.set_major_formatter(ScalarFormatter())

        # artists
        names = set()
        for n, t in enumerate(traces):
            name = t.name or f"trace{n}"
            names.add(name)
            x = np.asarray(t.x) if t.x is not None else (np.linspace(xmin, xmax, len(t.y), endpoint=False) if xmin is not None and xmax is not None else np.arange(len(t.y)))
            if ax.projection == "3d":
                style = dict(linestyle="none", marker=".", markersize=3) if t.kind == "scatter" else dict(linestyle="solid", linewidth=t.width)
                mpl.plot3d(x, t.y, t.z, name=name, color=t.color, alpha=t.alpha, **style)
            elif t.kind == "scatter":
                mpl.scatter(x, t.y, name=name, color=t.color, marker=".", linestyle="none", linewidth=0)
            else:
                # a faded trace with hundreds of points (a scope's older sweeps) is drawn plain: smoothing its edges
                # costs a third more and does not show
                style = dict(linewidth=0.72, antialiased=False) if t.alpha < 1 and len(t.y) > 400 else dict(linewidth=t.width)
                mpl.plot(x, t.y, name=name, color=t.color, alpha=t.alpha, **style)
        if ax.image is not None:
            names.add("img")
            self._draw_image(i, ax, mpl, xmin, xmax)
        if ax.levels is not None and ax.image is not None:
            self._draw_levels(i, ax)
        if ax.surface is not None and self._draw_surface(ax, mpl):
            names.add("surf")
        names |= self._draw_marks(ax, mpl)
        if mpl.art("grid") is not None:
            names.add("grid")
        for name in self.drawn.get(i, set()) - names: # e.g. a hold trace that was switched off
            art = mpl.art(name)
            if art is not None:
                art.set_visible(False)
        for name in names:
            mpl.art(name).set_visible(True)
        self.drawn[i] = names

    def _draw_marks(self, ax: Axis, mpl) -> set:
        """Bands and markers as named artists, reused between frames (blitting only draws registered artists)"""
        names = set()
        if ax.projection == "3d":
            return self._draw_bands_3d(ax, mpl)
        level = ax.image is None or ax.ymin is not None # a y span means something
        for n, b in enumerate(ax.bands):
            name = f"band{n}"
            art = mpl.art(name)
            if art is None:
                art = Rectangle((b.lo, 0), b.hi - b.lo, 1, zorder=1)
                mpl.ax.add_patch(art)
                mpl.add_artist(name, art)
            if level and (b.ylo is not None or b.yhi is not None):
                lo, hi = sorted(mpl.ax.get_ylim())
                y0 = lo if b.ylo is None else b.ylo
                y1 = hi if b.yhi is None else b.yhi
                art.set_transform(mpl.ax.transData)
            else: # the whole height
                y0, y1 = 0.0, 1.0
                art.set_transform(mpl.ax.get_xaxis_transform())
            art.set_xy((b.lo, y0))
            art.set_width(b.hi - b.lo)
            art.set_height(y1 - y0)
            art.set_facecolor(b.color)
            art.set_alpha(b.alpha)
            art.set_edgecolor(b.color if b.edit or b.ylo is not None or b.yhi is not None else "none") # one to move, or a box
            names.add(name)
            if b.label:
                tname = f"bandt{n}"
                tr = mpl.ax.get_xaxis_transform() # x in data, y in axes fractions
                if mpl.art(tname) is None:
                    mpl.add_artist(tname, mpl.ax.text(b.lo, 0.02, "", fontsize=8, va="bottom", clip_on=True))
                txt = mpl.art(tname)
                txt.set_transform(tr)
                txt.set_position((b.lo, 0.02 + 0.07 * (n % 3))) # neighbours' labels on three lines
                txt.set_text(b.label)
                txt.set_color(b.color)
                names.add(tname)
        for n, m in enumerate(ax.markers):
            if m.kind == "hline":
                name, tname = f"hl{n}", f"hlt{n}"
                tr = mpl.ax.get_yaxis_transform() # x in axes fractions, y in data
                if mpl.art(name) is None:
                    mpl.plot([0, 1], [m.y, m.y], name=name, color=m.color, linewidth=1, linestyle=(0, (6, 3)), transform=tr)
                    mpl.add_artist(tname, mpl.ax.text(0.995, m.y, m.label, color=m.color, fontsize=8, ha="right", va="bottom",
                                                      transform=tr, clip_on=True))
                mpl.art(name).set_data([0, 1], [m.y, m.y])
                mpl.art(name).set_color(m.color)
                txt = mpl.art(tname)
                txt.set_position((0.995, m.y))
                txt.set_text(m.label)
                txt.set_color(m.color)
                names.update((name, tname))
                continue
            if m.kind == "vline":
                name = f"vl{n}"
                art = mpl.art(name)
                if art is None:
                    art = mpl.plot([m.x, m.x], [0, 1], name=name, color=m.color, linewidth=1, transform=mpl.ax.get_xaxis_transform())
                art.set_data([m.x, m.x], [0, 1])
                art.set_color(m.color)
                names.add(name)
                continue
            name = f"mk{n}"
            art = mpl.art(name)
            if art is None:
                mpl.plot([m.x], [m.y], name=name, color=m.color, marker="v", linestyle="none", markersize=7, clip_on=True)
                txt = mpl.ax.text(m.x, m.y, m.label, color=m.color, fontsize=8, ha="left", va="bottom", clip_on=True)
                mpl.add_artist(f"mkt{n}", txt)
            art = mpl.art(name)
            y = mark_y(mpl.ax, m.y) # a marker off the level range sits at the edge, as in the web view
            art.set_data([m.x], [y])
            art.set_color(m.color)
            txt = mpl.art(f"mkt{n}")
            txt.set_position((m.x, y))
            txt.set_text(m.label)
            txt.set_color(m.color)
            names.update((name, f"mkt{n}"))
        return names

    def scale_range(self, lv) -> tuple[float, float]:
        """The levels a level scale shows: its range out to whole 5 or 10 dB, so it holds still as the data moves"""
        lo, hi = lv.range()
        if lv.shown is not None:
            return lo, hi
        q = 10.0 if hi - lo > 40 else 5.0
        return float(np.floor(lo / q) * q), float(np.ceil(hi / q) * q)

    def _draw_levels(self, i: int, ax: Axis):
        """An image's level scale (frame.Levels): the histogram of its levels in the colors they get, the color map
        lo..hi, a handle at each end to drag (InteractionMixin)"""
        lv, image = ax.levels, ax.image
        if lv is None or image is None: # drawn only for an image with a level scale
            return
        sm = self.plotter.ax(("scale", i)) # type: ignore
        cm = cmap[image.cmap]
        rlo, rhi = self.scale_range(lv)
        if self.lim.setdefault(("scale", i), {}).get("y") != (rlo, rhi):
            self.lim[("scale", i)]["y"] = (rlo, rhi)
            sm.ax.set_ylim(rlo, rhi)
            self.plotter.invalidate() # type: ignore # its ticks are in the background
        span = (lv.hi - lv.lo) or 1.0
        rows = np.linspace(rhi, rlo, 256)[:, None] # the color each level gets, clipped past lo / hi
        art = sm.imshow(np.clip((rows - lv.lo) / span, 0, 1), name="cbar", cmap=cm, vmin=0, vmax=1, aspect="auto",
                        extent=(0.72, 1.0, rlo, rhi), interpolation="nearest", zorder=1)
        art.set_data(np.clip((rows - lv.lo) / span, 0, 1))
        art.set_extent((0.72, 1.0, rlo, rhi))
        counts = np.asarray(lv.counts, dtype=float)
        if len(counts):
            length = np.log1p(counts) / np.log1p(counts.max()) * 0.68 # bars from the color bar leftward, log scaled
            mids = lv.start + (np.arange(len(counts)) + 0.5) * lv.step
            colors = cm(np.clip((mids - lv.lo) / span, 0, 1))
            hist = sm.art("hist")
            if hist is None:
                hist = PolyCollection([], linewidth=0, zorder=1)
                sm.ax.add_collection(hist)
                sm.add_artist("hist", hist)
            hist.set_verts(bars(0.7 - length, 0.7, mids - lv.step / 2, mids + lv.step / 2))
            hist.set_facecolor(colors) # pyright: ignore[reportArgumentType] -- an (n, 4) RGBA array, which matplotlib's stubs leave out
        for which in ("lo", "hi"):
            v = getattr(lv, which)
            line = sm.plot([0.0, 1.0], [v, v], name=f"h{which}", color="white", linewidth=1.5, zorder=3)
            line.set_data([0.0, 1.0], [v, v])
            txt = sm.art(f"t{which}")
            if txt is None:
                txt = sm.ax.text(0.02, v, "", color="white", fontsize=8, va="bottom" if which == "hi" else "top", zorder=3)
                sm.add_artist(f"t{which}", txt)
            txt.set_position((0.02, v))
            txt.set_text(f"{v:.1f}")

    def _draw_surface(self, ax: Axis, mpl) -> bool:
        """A Surface as a matplotlib surface colored by height, made again each frame (it can not be updated).
        False when there is nothing to draw yet (a single row)"""
        old = mpl.art("surf")
        if old is not None:
            old.remove()
            del mpl.artists["surf"]
        data = np.asarray(ax.surface.data) # type: ignore[union-attr]
        rows, cols = data.shape
        if rows < 2 or cols < 2:
            return False
        x = np.linspace(ax.xmin, ax.xmax, cols) # type: ignore[arg-type]
        y = np.linspace(ax.ymin, ax.ymax, rows) # type: ignore[arg-type]
        X, Y = np.meshgrid(x, y)
        Z = ax.zmin + data / 255.0 * (ax.zmax - ax.zmin) # type: ignore[operator]
        colors = cmap[ax.surface.cmap](data / 255.0) # type: ignore[union-attr]
        surf = mpl.ax.plot_surface(X, Y, Z, facecolors=colors, rstride=1, cstride=1, linewidth=0, antialiased=False, shade=False)
        mpl.add_artist("surf", surf)
        return True

    def _draw_bands_3d(self, ax: Axis, mpl) -> set:
        """Bands on a 3d axis: boxes on the x / y floor (at zmin), the y span defaulting to the y range"""
        names = set()
        ylo, yhi = (ax.ymin, ax.ymax) if ax.ymin is not None else sorted(mpl.ax.get_ylim())
        z = ax.zmin if ax.zmin is not None else min(mpl.ax.get_zlim()) # type: ignore
        for n, b in enumerate(ax.bands):
            name = f"band3d{n}"
            y0 = ylo if b.ylo is None else b.ylo
            y1 = yhi if b.yhi is None else b.yhi
            verts = [[(b.lo, y0, z), (b.hi, y0, z), (b.hi, y1, z), (b.lo, y1, z)]]
            art = mpl.art(name)
            if art is None:
                art = Poly3DCollection(verts)
                mpl.ax.add_collection3d(art) # type: ignore
                mpl.add_artist(name, art)
            art.set_verts(verts)
            art.set_facecolor(b.color)
            art.set_edgecolor(b.color)
            art.set_alpha(b.alpha)
            names.add(name)
        return names

    def _x_ticks(self, ax: Axis, mpl):
        """What to do with the x ticks when the x range changes"""
        if ax.xfmt == "freq" and ax.xlog: # decades where the log scale puts them, labeled as frequencies
            return lambda lo, hi: mpl.ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_hz(v)))
        if ax.xfmt == "freq":
            return lambda lo, hi: self._freq_ticks(mpl, lo, hi)
        divs = lambda lo, hi: self._div_ticks(mpl.ax.xaxis, lo, hi, mpl.ax.get_window_extent().width, # noqa: E731
                                              label_room(fmt_time(lo, hi - lo), fmt_time(hi, hi - lo)) if ax.xfmt == "time" else 72)
        if ax.xfmt == "time": # one unit for every tick, picked from the span
            return lambda lo, hi: (divs(lo, hi), mpl.ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_time(v, hi - lo))))
        if ax.xlog or (ax.image is not None and ax.xmin is None): # decades where matplotlib puts them; an image's columns
            return None
        return divs

    def _freq_ticks(self, mpl, lo, hi):
        """A tick at every division, labeled (short: 62.5k, -1.2M) where there is room"""
        self._div_ticks(mpl.ax.xaxis, lo, hi, mpl.ax.get_window_extent().width, label_room(hz_tick(lo), hz_tick(hi)))
        mpl.ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: hz_tick(v)))

    def _y_ticks(self, ax: Axis, mpl):
        """What to do with the y ticks when the y range changes: a tick at every division, labeled where there is
        room (a scrolling image's rows keep matplotlib's)"""
        if ax.projection == "3d" or ax.image is not None and ax.ymin is None:
            return None # (3d: slanted, a tick a division runs into the next, matplotlib's few are kept)
        return lambda lo, hi: self._div_ticks(mpl.ax.yaxis, lo, hi, mpl.ax.get_window_extent().height, 20)

    @staticmethod
    def _div_ticks(axis, lo, hi, px, room):
        """Minor ticks at the divisions, major (labeled) ones at every step that leaves `room` px between labels"""
        ticks = np.linspace(lo, hi, DIVS + 1)
        step = label_step(px / DIVS, room)
        labeled = ticks[::step] if px >= room else ticks[DIVS // 2:DIVS // 2 + 1] # no room for both ends: the middle
        axis.set_major_locator(FixedLocator(labeled))
        axis.set_minor_locator(FixedLocator(ticks))

    def _draw_image(self, i: int, ax: Axis, mpl, xmin, xmax):
        im: Image = ax.image # type: ignore
        data = self.images[i]
        rows = data.shape[0]
        top, btm = (ax.ymax, ax.ymin) if ax.ymin is not None else (0, rows)
        extent = (*(im.x or (xmin, xmax)), btm, top)
        art = mpl.art("img")
        if art is None:
            art = mpl.imshow(
                data, name="img", cmap=cmap[im.cmap], vmin=0, vmax=255, aspect="auto", extent=extent,
                interpolation="nearest", resample=False, rasterized=True,
            )
            if ax.levels is None and (ax.ymin is not None or ax.zmin is not None): # a color bar: relative hits (a level axis), or levels zmin..zmax
                bar = self.plotter.fig.colorbar(art, ax=mpl.ax, pad=0.005, fraction=0.05) # type: ignore
                lim = self.lim.setdefault(i, {})
                lim["z"] = (ax.zmin, ax.zmax)
                bar.formatter = FuncFormatter(lambda v, _: f"{v/255:.1f}" if lim["z"][0] is None else
                                              f"{lim['z'][0] + v / 255 * (lim['z'][1] - lim['z'][0]):.4g}")
                bar.update_ticks()
                self.plotter.invalidate() # type: ignore
        else:
            art.set_data(data)
            if self.lim.get(i, {}).get("extent") != extent:
                art.set_extent(extent)
                self.lim.setdefault(i, {})["extent"] = extent
            if art.get_cmap().name != cmap[im.cmap].name:
                art.set_cmap(cmap[im.cmap])
            lim = self.lim.setdefault(i, {})
            if "z" in lim and lim["z"] != (ax.zmin, ax.zmax): # new levels: the color bar's labels (in the background)
                lim["z"] = (ax.zmin, ax.zmax)
                self.plotter.invalidate() # type: ignore
        self.lim.setdefault(i, {})["extent"] = extent
        self._set_lim(i, "y", btm, top, mpl.set_ylim)
        if im.scroll and ax.ymin is None: # rows as time back from the newest (0 at the top)
            lim = self.lim[i]
            if lim.get("span", "unset") != (im.span, rows):
                lim["span"] = (im.span, rows)
                if im.span:
                    self._div_ticks(mpl.ax.yaxis, 0, rows, mpl.ax.get_window_extent().height, 20)
                    mpl.ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_time(v / rows * im.span, im.span)))
                    mpl.ax.yaxis.set_minor_formatter(FuncFormatter(lambda v, _: ""))
                else:
                    mpl.ax.yaxis.set_major_formatter(ScalarFormatter())
                self.plotter.invalidate() # type: ignore # the ticks are in the background
