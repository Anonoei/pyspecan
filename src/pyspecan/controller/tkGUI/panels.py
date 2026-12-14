"""View tabs, and the split tree of plot panes of the shown one

The controller's PlotSet (tabs, each a split tree of plot ids) is the source of truth. The widgets of the shown tab
are rebuilt from it after every change: nested PanedWindows for the splits, their sashes placed from the split sizes
and the sizes read back when a sash is released. tk cannot move a widget to another parent, so dragging a plot to a
new place means re-creating the panes; what a plot must keep across that lives in `keep`. Hidden tabs hold no widgets.
"""
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Literal

from ... import logger, settings
from ...plots import tree
from ...view.tkGUI.panels import Panel, PanelView
from .inspector import Inspector
from .plot import PlotPane

Edge = Literal["left", "right", "above", "below"] # the side of a plot another is docked on


class PanelController:
    def __init__(self, ctrl, panel: PanelView):
        self.log = logger.new("tkGUI.Panels")
        self.ctrl = ctrl
        self.panel = panel
        self.panes: dict[str, PlotPane] = {}
        self.frames: dict[tk.Misc, str] = {} # pane frame -> plot id, to find what is under the pointer
        self.splits: list[tuple[ttk.PanedWindow, list[int], tree.Split]] = [] # the shown tab's splits
        self.keep: dict[str, dict] = {}      # plot id -> what survives a rebuild
        self.drag: dict | None = None
        self.selected: str | None = None
        self.overlay = tk.Frame(panel.master, background="#5b9bd5")
        self._syncing = False # the notebook is being set to the state: its tab change events are ours
        self.inspector = Inspector(ctrl, ctrl.view.inspector)
        panel.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)
        panel.tabs.bind("<Button-3>", self._tab_menu)
        panel.tabs.bind("<Double-Button-1>", lambda e: self._rename_at(e.x_root, e.y_root))

    # --- structure --- #
    def add(self, name: str) -> str:
        """Add a plot under the others of the shown tab"""
        pid = self.ctrl.add_plot(name)
        self.rebuild()
        self.select(pid)
        return pid

    def remove(self, pid: str):
        self.ctrl.del_plot(pid)
        self.keep.pop(pid, None)
        self.rebuild()

    def move(self, pid: str, target: str | None, where: str, tab: int | None = None):
        self.ctrl.move_plot(pid, target, where, tab)
        self.rebuild()

    def move_to_tab(self, pid: str, tab: int | None):
        """Move a plot to tab `tab`, None: to a new tab (which is shown)"""
        def go():
            try:
                if tab is None:
                    i = self.ctrl.add_tab()
                    self.ctrl.move_plot(pid, None, "tab", i)
                else:
                    self.ctrl.move_plot(pid, None, "tab", tab)
            except ValueError as e:
                self.ctrl.show_message(str(e))
            self.rebuild()
        self.ctrl.when_idle(go)

    def retype(self, pid: str, name: str):
        try:
            self.ctrl.set_plot_type(pid, name)
        except ValueError as e:
            self.ctrl.show_message(str(e))
        keep = self.keep.get(pid, {})
        for k in ("frame", "images", "scrollers"):
            keep.pop(k, None)
        self.rebuild()

    def plot_action(self, pid: str, action: str):
        try:
            self.ctrl.plot_action(pid, action)
        except ValueError as e:
            self.ctrl.show_message(str(e))

    def rebuild(self):
        """Create the widgets of the shown tab"""
        for pane in self.panes.values():
            pane.close()
        for page in self.panel.pages:
            for child in page.winfo_children():
                child.destroy()
        self.panes, self.frames, self.splits = {}, {}, []
        for pid in [p for p in self.keep if p not in self.ctrl.plots.plots]:
            del self.keep[pid]
        plots = self.ctrl.plots
        self._syncing = True
        try:
            self.panel.set_tabs([f"{t.name} ({len(tree.leaves(t.root))})" for t in plots.tabs])
            page = self.panel.pages[plots.active]
            self.panel.tabs.select(page)
        finally:
            self._syncing = False
        root = plots.tabs[plots.active].root
        if root is None:
            ttk.Label(page, text="This tab is empty: “+ Add plot” puts a plot here, or drag one onto the tab",
                      style="Time.TLabel", anchor=tk.CENTER).pack(fill=tk.BOTH, expand=True)
        else:
            self._build(root, page, []).pack(fill=tk.BOTH, expand=True)
        if self.selected not in plots.visible():
            self.selected = None
        self.inspector.show(self.selected)
        self._mark_selected()
        self.panel.update_layout()
        self.place_sashes()

    def _build(self, node, parent, path: list[int]) -> tk.Widget:
        if not tree.is_split(node):
            return self._add_pane(parent, node)
        pw = ttk.PanedWindow(parent, orient=tk.HORIZONTAL if node.dir == "h" else tk.VERTICAL)
        for i, (child, size) in enumerate(zip(node.children, node.sizes)):
            pw.add(self._build(child, pw, [*path, i]), weight=max(1, round(size * 1000)))
        pw.bind("<ButtonRelease-1>", lambda e, pw=pw, path=list(path): self._sash_released(pw, path))
        self.splits.append((pw, list(path), node))
        return pw

    def _add_pane(self, parent, pid: str) -> tk.Widget:
        frame = ttk.Frame(parent)
        pane = Panel(self, frame)
        keep = self.keep.setdefault(pid, {})
        for widget in (pane.lbl_grip, pane.lbl_name, pane.fr_head, frame):
            widget.bind("<ButtonPress-1>", lambda e, pid=pid: self._drag_start(pid))
            widget.bind("<B1-Motion>", self._drag_move)
            widget.bind("<ButtonRelease-1>", self._drag_end)
        self.frames[frame] = pid
        self.panes[pid] = PlotPane(self.ctrl, pane, pid, keep)
        return frame

    # --- split sizes --- #
    def place_sashes(self):
        """Put every sash where the split sizes say (once the panes have their size)"""
        for pw, _path, node in self.splits:
            length = pw.winfo_width() if node.dir == "h" else pw.winfo_height()
            if length <= 1: # not drawn yet
                self.ctrl.view.root.after(50, self.place_sashes)
                return
            at = 0.0
            for i, size in enumerate(node.sizes[:-1]):
                at += size
                try:
                    pw.sashpos(i, round(at * length))
                except tk.TclError:
                    pass

    def _sash_released(self, pw: ttk.PanedWindow, path: list[int]):
        """A sash was moved: the split's sizes from where the sashes are"""
        n = len(pw.panes())
        horiz = str(pw.cget("orient")) == tk.HORIZONTAL
        length = pw.winfo_width() if horiz else pw.winfo_height()
        if n < 2 or length <= 1:
            return
        edges = [0, *(pw.sashpos(i) for i in range(n - 1)), length]
        sizes = [max(b - a, 1) for a, b in zip(edges, edges[1:])]
        try:
            self.ctrl.resize_split(self.ctrl.plots.active, path, sizes)
        except ValueError as e:
            self.ctrl.show_message(str(e))

    # --- tabs --- #
    def _tab_changed(self, _event=None):
        if self._syncing:
            return
        i = self.panel.tabs.index("current")
        plots = self.ctrl.plots
        if i == len(self.panel.pages): # the "+" tab
            self.ctrl.when_idle(self.new_tab)
        elif i != plots.active:
            self.ctrl.when_idle(lambda: self.show_tab(i))

    def show_tab(self, i: int):
        self.ctrl.show_tab(i)
        self.rebuild()

    def new_tab(self, name: str | None = None) -> int:
        i = self.ctrl.add_tab(name)
        self.rebuild()
        return i

    def rename_tab(self, i: int, name: str):
        try:
            self.ctrl.rename_tab(i, name)
        except ValueError as e:
            self.ctrl.show_message(str(e))
        self.rebuild()

    def del_tab(self, i: int):
        try:
            self.ctrl.del_tab(i)
        except ValueError as e:
            self.ctrl.show_message(str(e))
        self.rebuild()

    def move_tab(self, i: int, to: int):
        self.ctrl.move_tab(i, to)
        self.rebuild()

    def _rename_at(self, x: int, y: int):
        i = self.panel.tab_at(x, y)
        if i is None:
            return
        name = simpledialog.askstring("Rename tab", "Name", initialvalue=self.ctrl.plots.tabs[i].name, parent=self.panel.master)
        if name:
            self.ctrl.when_idle(lambda: self.rename_tab(i, name))

    def _tab_menu(self, event):
        """Right click on a tab: rename, move, remove, or a new one"""
        i = self.panel.tab_at(event.x_root, event.y_root)
        menu = tk.Menu(self.panel.tabs, tearoff=0)
        tabs = self.ctrl.plots.tabs
        if i is not None:
            menu.add_command(label="Rename…", command=lambda: self._rename_at(event.x_root, event.y_root))
            if i > 0:
                menu.add_command(label="Move left", command=lambda: self.ctrl.when_idle(lambda: self.move_tab(i, i - 1)))
            if i < len(tabs) - 1:
                menu.add_command(label="Move right", command=lambda: self.ctrl.when_idle(lambda: self.move_tab(i, i + 1)))
            if len(tabs) > 1:
                menu.add_command(label="Remove", command=lambda: self._confirm_del(i))
            menu.add_separator()
        menu.add_command(label="New tab", command=lambda: self.ctrl.when_idle(self.new_tab))
        menu.tk_popup(event.x_root, event.y_root)

    def _confirm_del(self, i: int):
        n = len(tree.leaves(self.ctrl.plots.tabs[i].root))
        if n and not messagebox.askyesno("Remove tab", f"Remove tab {self.ctrl.plots.tabs[i].name} and its {n} plot(s)?",
                                         parent=self.panel.master):
            return
        self.ctrl.when_idle(lambda: self.del_tab(i))

    # --- selection: the plot the inspector shows --- #
    def select(self, pid: str | None, show: bool = False):
        if show:
            self.ctrl.view.toggle_pane("inspector", True)
        if pid == self.selected:
            return
        self.selected = pid
        self.inspector.show(pid)
        self._mark_selected()

    def _mark_selected(self):
        for pid, pane in self.panes.items():
            pane.pane.root.config(relief=tk.SOLID if pid == self.selected else tk.GROOVE)

    # --- drag & drop --- #
    def _drag_start(self, pid: str):
        self.select(pid)
        self.drag = {"pid": pid, "drop": None}

    def drop_target(self, x: int, y: int) -> tuple[Literal["tab"], int, None] | tuple[str, Edge, tk.Misc] | None:
        """(plot id, where, frame) for the pointer at root coordinates over another plot, ("tab", index, None) over a
        tab, None elsewhere"""
        if self.drag is None:
            return None
        tab = self.panel.tab_at(x, y)
        if tab is not None:
            return "tab", tab, None
        widget = self.ctrl.view.root.winfo_containing(x, y)
        while widget is not None and widget not in self.frames:
            widget = widget.master
        if widget is None or self.frames[widget] == self.drag["pid"]:
            return None
        w, h = max(widget.winfo_width(), 1), max(widget.winfo_height(), 1)
        fx, fy = (x - widget.winfo_rootx()) / w, (y - widget.winfo_rooty()) / h
        edges: dict[Edge, float] = {"left": fx, "right": 1 - fx, "above": fy, "below": 1 - fy}
        return self.frames[widget], min(edges, key=edges.__getitem__), widget # the nearest edge

    def _drag_move(self, event):
        if self.drag is None:
            return
        self.ctrl.view.root.configure(cursor="fleur")
        target = self.drag["drop"] = self.drop_target(event.x_root, event.y_root)
        if target is None or target[2] is None: # nothing, or a tab: no bar
            self.overlay.place_forget()
            return
        _, where, frame = target # an opaque bar on the edge the plot will go to, tk widgets can't be see-through
        bar: dict[str, Any] = {
            "left": dict(relx=0, rely=0, relheight=1, width=settings.tkgui_panels.BAR, anchor=tk.NW),
            "right": dict(relx=1, rely=0, relheight=1, width=settings.tkgui_panels.BAR, anchor=tk.NE),
            "above": dict(relx=0, rely=0, relwidth=1, height=settings.tkgui_panels.BAR, anchor=tk.NW),
            "below": dict(relx=0, rely=1, relwidth=1, height=settings.tkgui_panels.BAR, anchor=tk.SW),
        }[where]
        self.overlay.place(in_=frame, **bar)
        self.overlay.lift()

    def _drag_end(self, event):
        drag, self.drag = self.drag, None
        self.overlay.place_forget()
        self.ctrl.view.root.configure(cursor="")
        if drag is None or drag["drop"] is None: # the last place the pointer was over
            return
        pid, (tid, where, _) = drag["pid"], drag["drop"]
        if tid == "tab":
            if where != self.ctrl.plots.active:
                self.ctrl.when_idle(lambda: self.move(pid, None, "tab", where))
        else:
            self.ctrl.when_idle(lambda: self.move(pid, tid, where)) # not from inside the widget's own event

    # --- drawing --- #
    def push(self, frames: dict):
        for pid, pane in self.panes.items():
            if pid in frames:
                pane.push(frames[pid])

    def render(self):
        for pane in list(self.panes.values()):
            if not self.ctrl.running: # the window is closing
                return
            pane.render()

    def refresh(self):
        """Show every plot's current values (a linked or global change reaches several plots)"""
        for pane in self.panes.values():
            pane.refresh()
        self.inspector.refresh()

    def rebuild_settings(self):
        """Rebuild the inspector, links decide which widgets are shared"""
        self.inspector.rebuild()

    def on_reset(self):
        for pane in self.panes.values():
            pane.reset()
