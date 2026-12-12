"""A plot's marker table: selecting a row, editing and acting on its marker"""
import tkinter as tk
from tkinter import simpledialog, ttk
from typing import TYPE_CHECKING

from ...plots.frame import Frame

if TYPE_CHECKING:
    from .host import Host
else:
    Host = object


class MarkerTableMixin(Host):
    """Methods of PlotPane (they read its `mpl`, `plot` and `ctrl`)"""
    def _marker_op(self, fn) -> bool:
        """Run a marker change, showing what went wrong, True when it worked"""
        ok = True
        try:
            fn()
        except (ValueError, TypeError) as e:
            self.ctrl.show_message(str(e))
            ok = False
        self.table_sig = None # redraw the table with the next frame
        return ok

    def _selected(self) -> str:
        if self.tree is None or not self.tree.selection():
            raise ValueError("select a marker in the table first")
        return self.tree_rows[int(self.tree.selection()[0])]

    def _edit_marker(self):
        """key=value for the selected marker's settings (see its kind in the marker command)"""
        try:
            mid = self._selected()
        except ValueError as e:
            self.ctrl.show_message(str(e))
            return
        item = self.plot.markers.items[mid]
        keys = ", ".join(f"{k}={v!r}" for k, v in item["params"].items())
        text = simpledialog.askstring(f"{mid} ({item['kind']})", f"key=value\n{keys}", parent=self.pane.master)
        if text and "=" in text:
            key, value = text.split("=", 1)
            self._marker_op(lambda: self.ctrl.set_marker(self.pid, mid, key.strip(), value.strip()))

    def _table(self, frame: Frame):
        t = frame.table
        sig = None if t is None else (tuple(t.columns), tuple((r.id, tuple(r.cells)) for r in t.rows))
        if sig == self.table_sig:
            return
        self.table_sig = sig
        if t is None or not t.rows:
            if self.tree is not None and self.tree.winfo_ismapped():
                self.tree.pack_forget()
            return
        if self.tree is None:
            self.tree = ttk.Treeview(self.pane.fr_main, show="headings", selectmode="browse")
            self.tree.bind("<Delete>", lambda e: self._marker_op(lambda: self.ctrl.del_marker(self.pid, self._selected())))
            self.tree.bind("<Double-Button-1>", lambda e: self._edit_marker())
        self.tree.config(columns=[str(i) for i in range(len(t.columns))], height=min(len(t.rows), 8))
        for i, name in enumerate(t.columns):
            self.tree.heading(str(i), text=name)
            self.tree.column(str(i), width=40 if i == 0 else 100, stretch=i == len(t.columns) - 1)
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        self.tree_rows, owner = [], ""
        for k, r in enumerate(t.rows):
            owner = r.id or owner
            self.tree_rows.append(owner)
            self.tree.insert("", tk.END, iid=str(k), values=r.cells)
        if keep and self.tree.exists(keep[0]):
            self.tree.selection_set(keep[0])
        if not self.tree.winfo_ismapped():
            self.tree.pack(side=tk.BOTTOM, fill=tk.X, before=self.fr_canv)
