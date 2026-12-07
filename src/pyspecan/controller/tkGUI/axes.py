"""Drawing a Frame's axes with matplotlib: traces, markers, bands, images, surfaces and their ticks"""
import tkinter as tk

import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from matplotlib.ticker import FuncFormatter, ScalarFormatter
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

from ...backend.mpl.color import cmap
from ...backend.mpl.plot import BlitPlot
from ...plots.format import fmt_log10
from ...plots.frame import Axis, Frame, Image, fmt_time
from ...plots.parse import fmt_hz


def hz_tick(v: float) -> str:
    """A frequency as a short tick label: 62.5k, -1.2M, 500"""
    for scale, suffix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if abs(v) >= scale:
            return f"{v / scale:.4g}{suffix}"
    return f"{v:.4g}"


MARK_TOP_PX = 22 # a point marker's triangle stays this far below the top, so its label shows

def mark_y(ax, v: float) -> float:
    """The level a point marker's triangle is drawn at: on the plot even when its level is off the range"""
    lo, hi = sorted(ax.get_ylim())
    v = float(min(max(v, lo), hi)) if np.isfinite(v) else float(lo)
    top = ax.transData.transform((0.0, hi))[1] - MARK_TOP_PX
    if ax.transData.transform((0.0, v))[1] > top:
        v = float(ax.transData.inverted().transform((0.0, top))[1])
    return v


class AxesMixin:
    """Methods of PlotPane (they read its `mpl`, `plot` and `ctrl`)"""
    def _build(self, frame: Frame, sig):
        if self.canvas_widget is not None:
            self.canvas_widget.destroy()
        # no pyplot: it would also make a canvas for its default backend (a hidden gtk window, say)
        fig = Figure(figsize=(5, 5), layout="constrained")
        FigureCanvasTkAgg(fig, master=self.fr_canv) # becomes fig.canvas
        self.plotter = BlitPlot(fig) # type: ignore
        n = len(frame.axes)
        for i, ax in enumerate(frame.axes):
            mpl_ax = fig.add_subplot(n, 1, i + 1, projection="3d") if ax.projection == "3d" else fig.add_subplot(n, 1, i + 1)
            self.plotter.add_ax(i, mpl_ax)
            mpl_ax.set_autoscale_on(False)
            mpl_ax.grid(True, alpha=0.2)
            if ax.projection == "3d" and ax.aspect:
                mpl_ax.set_box_aspect(ax.aspect) # type: ignore
            elif ax.square:
                mpl_ax.set_box_aspect(1)
            if not ax.image:
                mpl_ax.locator_params(axis="x", nbins=5)
                mpl_ax.locator_params(axis="y", nbins=8)
        self.plotter.canvas.draw()
        self.canvas_widget = self.plotter.canvas.get_tk_widget() # type: ignore
        self.canvas_widget.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        for name, fn in (("button_press_event", self._on_press), ("motion_notify_event", self._on_motion),
                         ("button_release_event", self._on_release), ("figure_leave_event", self._on_leave)):
            fig.canvas.mpl_connect(name, fn)
        self.drag = self.hover = None
        self.sig = sig
        self.lim = {}
        self.drawn = {}

    def _set_lim(self, i, name, lo, hi, setter, ticks=None):
        """Change an axis limit only when it changed, every change redraws the whole canvas"""
        cache = self.lim.setdefault(i, {})
        if cache.get(name) == (lo, hi):
            return
        cache[name] = (lo, hi)
        setter(lo, hi)
        if ticks is not None:
            ticks(lo, hi)

    def _auto(self, i, name, lo, hi, setter):
        """Limits for an axis the plot leaves to autorange: grow to fit, never shrink"""
        cur = self.lim.setdefault(i, {}).get(name)
        if cur is not None and cur[0] <= lo and cur[1] >= hi and (hi - lo) > 0.25 * (cur[1] - cur[0]):
            return
        pad = (hi - lo) * 0.05 or 0.5
        self._set_lim(i, name, lo - pad, hi + pad, setter)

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
            self._set_lim(i, "y", ax.ymin, ax.ymax, mpl.set_ylim)
        elif ax.image is None and traces:
            ys = [np.asarray(t.y) for t in traces]
            self._auto(i, "y", min(float(y.min()) for y in ys), max(float(y.max()) for y in ys), mpl.set_ylim)
        if ax.projection == "3d" and ax.zmin is not None:
            self._set_lim(i, "z", ax.zmin, ax.zmax, mpl.ax.set_zlim) # type: ignore
        if ax.ylabel:
            mpl.ax.set_ylabel(ax.ylabel)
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
                mpl.plot(x, t.y, name=name, color=t.color, linewidth=t.width, alpha=t.alpha)
        if ax.image is not None:
            names.add("img")
            self._draw_image(i, ax, mpl, xmin, xmax)
        if ax.surface is not None and self._draw_surface(ax, mpl):
            names.add("surf")
        names |= self._draw_marks(ax, mpl)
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
            art.set_edgecolor("none")
            names.add(name)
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
        if ax.xfmt == "time": # one unit for every tick, picked from the span
            return lambda lo, hi: mpl.ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_time(v, hi - lo)))
        return None

    def _freq_ticks(self, mpl, lo, hi):
        """As many ticks as fit the axis' width (up to 5), labeled short: 62.5k, -1.2M"""
        width = mpl.ax.get_window_extent().width
        n = int(np.clip(width // 85 + 1, 2, 5))
        ticks = np.linspace(lo, hi, n)
        mpl.ax.set_xticks(ticks, [hz_tick(f) for f in ticks])

    def _draw_image(self, i: int, ax: Axis, mpl, xmin, xmax):
        im: Image = ax.image # type: ignore
        data = self.images[i]
        rows = data.shape[0]
        top, btm = (ax.ymax, ax.ymin) if ax.ymin is not None else (0, rows)
        extent = (xmin, xmax, btm, top)
        art = mpl.art("img")
        if art is None:
            art = mpl.imshow(
                data, name="img", cmap=cmap[im.cmap], vmin=0, vmax=255, aspect="auto", extent=extent,
                interpolation="nearest", resample=False, rasterized=True,
            )
            if ax.ymin is not None: # a level axis gets a color bar, in relative hits
                bar = self.plotter.fig.colorbar(art, ax=mpl.ax, pad=0.005, fraction=0.05) # type: ignore
                bar.formatter = FuncFormatter(lambda v, _: f"{v/255:.1f}")
                bar.update_ticks()
                self.plotter.canvas.draw() # type: ignore
        else:
            art.set_data(data)
            if self.lim.get(i, {}).get("extent") != extent:
                art.set_extent(extent)
                self.lim.setdefault(i, {})["extent"] = extent
            if art.get_cmap().name != cmap[im.cmap].name:
                art.set_cmap(cmap[im.cmap])
        self.lim.setdefault(i, {})["extent"] = extent
        self._set_lim(i, "y", btm, top, mpl.set_ylim)
