"""PlotPane: draws any Frame with matplotlib, under a compact header (the settings are in the inspector)

Plots know nothing about tk or matplotlib, they declare their settings and
return Frames. This is the only place the tk view draws them, so a new plot
in `pyspecan.plots` shows up here without any tk code.
"""
import tkinter as tk
from tkinter import filedialog, ttk

import numpy as np

from ...backend.mpl.plot import BlitPlot
from ...plots import Scroller
from ...plots.drag import TOOLS, Drag, preview, settled
from ...plots.format import export_filename
from ...plots.frame import Frame
from ...view.tkGUI.panels import Panel
from .axes import AxesMixin
from .interact import InteractionMixin
from .table import MarkerTableMixin


def _signature(frame: Frame):
    """What decides the figure's layout, the figure is rebuilt when it changes"""
    return tuple((ax.projection, ax.image is not None, ax.square, ax.aspect, ax.levels is not None) for ax in frame.axes)


EXPORTS = (("csv", "Traces (CSV)"), ("table", "Table (CSV)"), ("json", "Frame (JSON)"), ("png", "Image (PNG)"))


class PlotPane(AxesMixin, InteractionMixin, MarkerTableMixin):
    """One plot in a panel pane

    The widgets are rebuilt whenever plots are rearranged, so what must survive that (the latest
    frame, scrolling image histories) lives in `keep`, which the panel controller holds per plot.
    """
    def __init__(self, ctrl, pane: Panel, pid: str, keep: dict | None = None):
        self.ctrl = ctrl
        self.pane = pane
        self.pid = pid
        self.plot = ctrl.plots.get(pid)
        self.keep = keep if keep is not None else {}
        self.plotter: BlitPlot | None = None
        self.canvas_widget: tk.Canvas | None = None
        self.sig = None
        self.scrollers: dict[int, Scroller] = self.keep.setdefault("scrollers", {})
        self.images: dict[int, np.ndarray] = self.keep.setdefault("images", {}) # full image per axis
        self.dirty = self.keep.get("frame") is not None # a frame is waiting to be drawn
        self.lim: dict[int, dict] = {}
        self.drawn: dict[int, set] = {}
        self.drag: Drag | None = None # a marker being drawn, moved or resized with the mouse
        self.hover: tuple[int, float, float] | None = None # (axis, x, y pixels) of the pointer over an axis
        self.keep.setdefault("tool", TOOLS[0])
        pane.lbl_name.config(text=f"{self.plot.NAME}  {pid}")
        tip = getattr(ctrl, "tooltip", None)
        if tip is not None: # what the plot does, on its grip
            from ...plots.format import about_text
            for w in (pane.lbl_grip, pane.lbl_name):
                tip.attach(w, lambda: about_text(self.plot.NAME, type(self.plot).about()))

        self.btn_enable = pane.btn_enable
        self.btn_enable.config(command=self.toggle)
        self.lbl_time = pane.lbl_time
        pane.btn_more.config(command=self._open_menu)
        self.show_enabled()

        # packed first so the canvas can not take its space
        self.lbl_readout = ttk.Label(pane.fr_main, text="", justify=tk.LEFT, anchor=tk.W)
        self.lbl_readout.bind("<Configure>", lambda e: self.lbl_readout.config(wraplength=max(e.width, 50)))
        self.tree: ttk.Treeview | None = None # the marker table, built with the first rows
        self.tree_rows: list[str] = [] # marker id of every tree row
        self.table_sig = None
        self.fr_canv = ttk.Frame(pane.fr_main)
        self.fr_canv.pack(fill=tk.BOTH, expand=True)
        self.lbl_lo = ttk.Label(pane.fr_main, text="V")
        self.lbl_hi = ttk.Label(pane.fr_main, text="^")

    def _open_menu(self):
        from ...view.tkGUI.panels import popup_below
        self._fill_menu()
        popup_below(self.pane.btn_more, self.pane.menu_more)

    def _fill_menu(self):
        """The ⋯ menu, filled as it opens (the tabs to move to change)"""
        m, panels = self.pane.menu_more, self.ctrl.panels
        m.delete(0, tk.END)
        m.add_command(label="Settings…", command=lambda: panels.select(self.pid, show=True))
        for action in self.plot.ACTIONS:
            m.add_command(label=action, command=lambda a=action: panels.plot_action(self.pid, a))
        exp = tk.Menu(m, tearoff=0)
        for what, label in EXPORTS:
            exp.add_command(label=label, command=lambda w=what: self.export(w))
        m.add_cascade(label="Export", menu=exp)
        tabs = tk.Menu(m, tearoff=0)
        for i, t in enumerate(self.ctrl.plots.tabs):
            if i != self.ctrl.plots.active:
                tabs.add_command(label=t.name, command=lambda i=i: panels.move_to_tab(self.pid, i))
        tabs.add_command(label="New tab", command=lambda: panels.move_to_tab(self.pid, None))
        m.add_cascade(label="Move to tab", menu=tabs)
        m.add_separator()
        m.add_command(label="Remove", command=lambda: self.ctrl.when_idle(lambda: panels.remove(self.pid)))

    def export(self, what: str, path: str | None = None):
        """Save the latest frame: "csv" its traces, "table" its marker table, "json" all of it, "png" the figure.
        Asks where unless `path` is given"""
        ext = {"csv": ".csv", "table": ".csv", "json": ".json", "png": ".png"}[what]
        if path is None:
            path = filedialog.asksaveasfilename(parent=self.pane.master, defaultextension=ext,
                                                initialfile=export_filename(self.plot.NAME, what, ext.lstrip(".")))
            if not path:
                return
        try:
            if what == "png":
                if self.plotter is None:
                    raise ValueError("nothing drawn yet")
                self.plotter.fig.savefig(path, facecolor=self.plotter.fig.get_facecolor())
            else:
                text = self.ctrl.export(self.pid, what) # first: nothing is written when there is nothing to export
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            self.ctrl.show_message(f"Saved {path}")
        except (ValueError, OSError) as e:
            self.ctrl.show_message(str(e))





    def refresh(self):
        self.plot = self.ctrl.plots.get(self.pid)
        self.show_enabled()

    def show_enabled(self):
        self.btn_enable.config(text="⏸" if self.plot.enabled else "▶")
        self.pane.lbl_name.config(foreground="" if self.plot.enabled else "gray")

    def toggle(self):
        self.ctrl.set_plot(self.pid, "enabled", not self.plot.enabled)
        self.show_enabled()

    def reset(self):
        self.scrollers.clear()
        self.images.clear()
        self.keep["frame"] = None
        self.dirty = False

    # --- drawing --- #
    def push(self, frame: Frame):
        """Take in a frame without drawing it, scrolling images must see every frame"""
        self.keep["frame"] = frame
        self.dirty = True
        d = self.drag
        if d is not None and d.committed and d.i < len(frame.axes) and settled(frame.axes[d.i], d):
            self.drag = None
        for i, ax in enumerate(frame.axes):
            if ax.image is not None:
                self.images[i] = self.scrollers.setdefault(i, Scroller()).apply(ax.image)

    def render(self):
        """Draw the latest pushed frame"""
        frame = self.keep.get("frame")
        if frame is None or not self.dirty:
            return
        sig = _signature(frame)
        if sig != self.sig:
            self._build(frame, sig)
        title = frame.title if frame.title and frame.title != self.plot.NAME else ""
        self.lbl_time.config(text=f"{title}  {frame.ptime * 1000:.1f} ms".strip())
        self._readout(frame)
        self._table(frame)
        offscale = {a.offscale for a in frame.axes}
        for lbl, which, rely in ((self.lbl_lo, "below", 0.9), (self.lbl_hi, "above", 0.1)):
            if which in offscale:
                lbl.place(relx=0.2, rely=rely, width=20, height=20)
                lbl.lift()
            elif lbl.winfo_ismapped():
                lbl.place_forget()
        for i, ax in enumerate(frame.axes):
            self._draw_axis(i, preview(ax, self.drag, i))
        self._draw_hover(frame)
        self.plotter.update() # type: ignore
        self.dirty = False

    def _readout(self, frame: Frame):
        text = "   ".join(f"{k}: {v}" for k, v in frame.readout)
        if text == self.lbl_readout.cget("text"):
            return
        self.lbl_readout.config(text=text)
        if text and not self.lbl_readout.winfo_ismapped():
            self.lbl_readout.pack(side=tk.BOTTOM, fill=tk.X, before=self.fr_canv)
        elif not text and self.lbl_readout.winfo_ismapped():
            self.lbl_readout.pack_forget()








    # --- mouse: draw, move and resize markers (the logic is plots/drag.py, shared in spirit with the web view) --- #














    def _redraw(self):
        """Draw the latest frame again, with the drag and hover readout, between frames"""
        frame = self.keep.get("frame")
        if frame is None or self.plotter is None or _signature(frame) != self.sig:
            return
        for i, ax in enumerate(frame.axes):
            self._draw_axis(i, preview(ax, self.drag, i))
        self._draw_hover(frame)
        self.plotter.update()

    def _move_hover(self):
        """The crosshair at the pointer's new place, over the plot as it was drawn: a pointer moves far more often
        than frames come, and drawing every trace again each time costs many times as much"""
        frame = self.keep.get("frame")
        if frame is None or self.plotter is None or self.dirty or _signature(frame) != self.sig:
            return # a frame waiting to be drawn brings the crosshair with it
        self._draw_hover(frame)
        self.plotter.update_overlay()






    def close(self):
        """Release the figure, the widgets go with their frame"""
        self.plotter = None
