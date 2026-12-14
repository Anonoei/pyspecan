"""The mouse on a plot: dragging markers and bands, picking a signal, the hover readout"""
from typing import TYPE_CHECKING, Any

import numpy as np

from ... import settings
from ...plots.drag import Drag, commit, hit_test, scale_hit
from ...plots.format import fmt_log10
from ...plots.frame import Frame, fmt_time
from ...plots.parse import fmt_hz
from .axes import mark_y

if TYPE_CHECKING:
    from .host import Host
else:
    Host = object


class InteractionMixin(Host):
    """Methods of PlotPane (they read its `mpl`, `plot` and `ctrl`)"""
    def _mouse_axis(self, event) -> int:
        """Index of the 2d axis under the pointer, -1 for none"""
        frame = self.keep.get("frame")
        if self.plotter is None or frame is None or event.inaxes is None:
            return -1
        for i, ax in enumerate(frame.axes):
            if ax.projection == "2d" and self.plotter.ax(i).ax is event.inaxes:
                return i
        return -1

    def _scale_axis(self, event) -> int:
        """Index of the axis whose level scale is under the pointer, -1 for none"""
        frame = self.keep.get("frame")
        if self.plotter is None or frame is None or event.inaxes is None:
            return -1
        for i, ax in enumerate(frame.axes):
            if ax.levels is not None and self.plotter.has_ax(("scale", i)) and self.plotter.ax(("scale", i)).ax is event.inaxes:
                return i
        return -1

    def _scale_level(self, i: int, py: float) -> float:
        """Pixel row -> level on axis i's level scale"""
        ax = self.plotter.ax(("scale", i)).ax # type: ignore
        lo, hi = sorted(ax.get_ylim())
        return float(min(max(ax.transData.inverted().transform((0.0, py))[1], lo), hi))

    def _on_scale_press(self, i: int, event):
        """A press on a level scale: a double click sets both ends to auto, else the nearer handle jumps to it"""
        frame = self.keep["frame"]
        lv = frame.axes[i].levels
        if event.dblclick:
            self.drag = None
            if lv.edit:
                self._set_plot({key: "auto" for key in lv.edit})
            return
        tr = self.plotter.ax(("scale", i)).ax.transData # type: ignore
        d = scale_hit(lv, i, lambda v: float(tr.transform((0.0, v))[1]), event.y)
        if d is None:
            return
        d.shown = self.scale_range(lv) # what this view shows: held while dragging
        d.to(0.0, 0.0, self._scale_level(i, event.y))
        self.drag = d
        self._redraw()

    def _can_draw(self, i: int) -> bool:
        """Can new markers be drawn on axis i (a frequency axis of a plot with markers)"""
        frame = self.keep.get("frame")
        return i >= 0 and frame is not None and self.plot.MARKERS and frame.axes[i].xfmt == "freq"

    def _hit(self, i: int, event) -> Drag | None:
        """The draggable mark under the pointer on axis i"""
        if i < 0:
            return None
        return hit_test(self.keep["frame"].axes[i], i, self._to_px(i), event.x, event.y, self._to_py(i), self._level_py(i))

    def _to_px(self, i: int):
        tr = self.plotter.ax(i).ax.transData # type: ignore
        return lambda v: float(tr.transform((v, 0.0))[0])

    def _to_py(self, i: int):
        frame = self.keep["frame"]
        if frame.axes[i].image is not None and frame.axes[i].ymin is None: # time rows, markers span them
            return None
        ax = self.plotter.ax(i).ax # type: ignore
        return lambda v: float(ax.transData.transform((0.0, mark_y(ax, v)))[1]) # where the triangle is drawn

    def _level_py(self, i: int):
        """data y -> pixel y, None on an axis without levels"""
        frame = self.keep["frame"]
        if frame.axes[i].image is not None and frame.axes[i].ymin is None:
            return None
        tr = self.plotter.ax(i).ax.transData # type: ignore
        return lambda v: float(tr.transform((0.0, v))[1])

    def _data_xy(self, i: int, px: float, py: float) -> tuple[float, float]:
        """Pixel -> data, clamped to the axis"""
        ax = self.plotter.ax(i).ax # type: ignore
        x, y = ax.transData.inverted().transform((px, py))
        (x0, x1), (y0, y1) = sorted(ax.get_xlim()), sorted(ax.get_ylim())
        return float(min(max(x, x0), x1)), float(min(max(y, y0), y1))

    def _cursor(self, name: str):
        if self.canvas_widget is not None and str(self.canvas_widget.cget("cursor")) != name:
            self.canvas_widget.config(cursor=name)

    def _on_press(self, event):
        self.ctrl.panels.select(self.pid)
        if event.button != 1 or self.drag is not None:
            return
        si = self._scale_axis(event)
        if si >= 0:
            self._on_scale_press(si, event)
            return
        i = self._mouse_axis(event)
        if i < 0:
            return
        d = self._hit(i, event)
        x, y = self._data_xy(i, event.x, event.y)
        if d is None:
            if self.keep["tool"] == "off" or not self._can_draw(i):
                return
            d = Drag(i, "new", x, x)
        d.start = y if d.mode == "level" else x
        self.drag = d
        if d.mode == "move":
            self._cursor("fleur")

    def _on_motion(self, event):
        d = self.drag
        if d is not None and not d.committed and d.mode == "scale":
            d.to(0.0, 0.0, self._scale_level(d.i, event.y))
            self._redraw()
            return
        if d is not None and not d.committed:
            x, y = self._data_xy(d.i, event.x, event.y)
            if d.mode == "level":
                d.to(x, event.y - self._level_py(d.i)(d.start), y) # type: ignore[misc]
            else:
                d.to(x, event.x - self._to_px(d.i)(d.start))
            self.hover = (d.i, event.x, event.y)
            self._redraw()
            return
        i = self._mouse_axis(event)
        self.hover = (i, event.x, event.y) if i >= 0 else None
        cursor = ""
        hit = self._hit(i, event)
        if self._scale_axis(event) >= 0:
            self._cursor("sb_v_double_arrow")
            return
        if hit is not None:
            cursor = {"move": "fleur", "level": "sb_v_double_arrow"}.get(hit.mode, "sb_h_double_arrow")
        elif self._can_draw(i) and self.keep["tool"] != "off":
            cursor = "crosshair"
        self._cursor(cursor)
        self._move_hover()

    def _on_release(self, event):
        d = self.drag
        if event.button != 1 or d is None or d.committed:
            return
        to_px = self._to_px(d.i)
        lo, hi = d.span
        action = commit(self.keep["tool"], d, d.mode == "scale" or abs(to_px(hi) - to_px(lo)) >= settings.drag.MIN_DRAG_PX)
        if action is None:
            self.drag = None
        else:
            d.committed = True # keep showing where it was dropped until a frame shows it (or a moment passes)
            op, what, params = action
            if op == "add":
                ok = self._marker_op(lambda: self.ctrl.add_marker(self.pid, what, **params))
            elif op == "plot":
                ok = self._marker_op(lambda: self._set_plot(params))
            else:
                ok = self._marker_op(lambda: self.ctrl.set_marker_params(self.pid, what, params))
            if not ok:
                self.drag = None
            else:
                self.pane.master.after(1500, lambda: self._expire(d))
        self._cursor("")
        self._redraw()

    def _set_plot(self, params: dict):
        """A dragged (or clicked) mark of the plot itself: its settings. The widgets follow, the sidebar's too: a
        found signal's box sets the global analysis settings"""
        for key, value in params.items():
            self.ctrl.set_plot(self.pid, key, value)
        self.ctrl.refresh()

    def _expire(self, d: Drag):
        if self.drag is d:
            self.drag = None
            self._redraw()

    def _on_leave(self, _event):
        self.hover = None
        if self.drag is None:
            self._cursor("")
            self._move_hover()

    def _hover_text(self, frame: Frame, i: int, x: float, y: float) -> str:
        ax = frame.axes[i]
        if ax.xfmt == "freq":
            fx, name = fmt_hz, "f"
        elif ax.xfmt == "time":
            x0, x1 = self.plotter.ax(i).ax.get_xlim() # type: ignore
            fx, name = (lambda v: fmt_time(v, x1 - x0)), "t"
        else:
            fx, name = (lambda v: f"{v:.4g}"), "x"
        d = self.drag
        if d is not None and d.i == i and d.mode not in ("marker", "level"):
            lo, hi = d.span
            lines = [f"{fx(lo)} – {fx(hi)}", f"width {fx(hi - lo)}   center {fx((lo + hi) / 2)}"]
        else:
            lines = [f"{name} {fx(x)}"]
        if ax.image is None:
            unit = str(getattr(self.plot, "unit", "") or "")
            fy = (fmt_log10 if ax.yfmt == "log10" else fmt_hz if ax.yfmt == "freq" else (lambda v: fmt_hz(10.0 ** v))
                  if ax.yfmt == "logfreq" else (lambda v: f"{v:.2f}"))
            lines.append(f"cursor {fy(y)} {unit}".strip())
            if ax.traces and d is None:
                t = ax.traces[-1] # the plot's own trace is the last one
                ty = np.asarray(t.y)
                if len(ty):
                    if t.x is not None:
                        k = int(np.argmin(np.abs(np.asarray(t.x) - x)))
                    else:
                        x0, x1 = self.plotter.ax(i).ax.get_xlim() # type: ignore
                        k = int(round((x - x0) / ((x1 - x0) or 1.0) * len(ty))) # spaced as _draw_axis draws them
                    lines.append(f"trace  {fy(float(ty[min(max(k, 0), len(ty) - 1)]))} {unit}".strip())
        return "\n".join(lines)

    def _draw_hover(self, frame: Frame):
        """Dashed crosshair and a readout of the pointer, named artists so blitting draws them"""
        for i, ax in enumerate(frame.axes):
            if ax.projection != "2d":
                continue
            mpl = self.plotter.ax(i) # type: ignore
            show = self.hover is not None and self.hover[0] == i
            if mpl.art("hov_t") is None:
                if not show:
                    continue
                style: dict[str, Any] = dict(color="white", alpha=0.35, linewidth=1, linestyle=(0, (3, 3)))
                mpl.add_artist("hov_v", mpl.ax.axvline(0, **style))
                mpl.add_artist("hov_h", mpl.ax.axhline(0, **style))
                mpl.add_artist("hov_t", mpl.ax.text(0.99, 0.98, "", transform=mpl.ax.transAxes, ha="right", va="top",
                                                    fontsize=8, color="#eee", zorder=5,
                                                    bbox=dict(facecolor="#0a0a0a", alpha=0.8, edgecolor="#555")))
            v, h, t = mpl.art("hov_v"), mpl.art("hov_h"), mpl.art("hov_t")
            if not show:
                for art in (v, h, t):
                    art.set_visible(False)
                continue
            x, y = self._data_xy(i, self.hover[1], self.hover[2]) # type: ignore
            v.set_xdata([x, x])
            h.set_ydata([y, y])
            t.set_text(self._hover_text(frame, i, x, y))
            v.set_visible(True)
            h.set_visible(ax.image is None)
            t.set_visible(True)
