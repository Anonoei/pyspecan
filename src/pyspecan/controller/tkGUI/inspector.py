"""The inspector: the selected plot's settings, markers, link and export in one column beside the plots

One collapsible section per settings group (rarely used ones folded under "Expert"), then the markers (which act on
the row selected in the plot's marker table), the link and the plot's actions. Section open states are kept per plot.
"""
import tkinter as tk
from tkinter import ttk

from ...plots.drag import TOOLS
from ...view.tkGUI.panels import InspectorView
from .plot import EXPORTS


class Inspector:
    def __init__(self, ctrl, view: InspectorView):
        self.ctrl = ctrl
        self.view = view
        self.pid: str | None = None
        self.vars: dict[str, tk.Variable] = {}
        self.show(None)

    @property
    def pane(self):
        """The selected plot's PlotPane (its marker table, export)"""
        return self.ctrl.panels.panes.get(self.pid) if self.pid is not None else None

    def show(self, pid: str | None):
        """Show plot `pid`'s settings (None: nothing selected)"""
        if pid is not None and pid not in self.ctrl.plots.plots:
            pid = None
        self.pid = pid
        self.rebuild()

    def rebuild(self):
        v = self.view
        v.clear()
        self.vars = {}
        self.autos = {} # key -> BooleanVar of its Auto switch
        self.labels = {} # key -> (its label widget, the label without a note)
        self.gated = {} # key -> its widget, for the settings with a `when`
        if self.pid is None or self.pid not in self.ctrl.plots.plots:
            self.pid = None
            v.title.config(text="Inspector")
            ttk.Label(v.body, text="Select a plot to see its settings:\nclick it, or Settings… in its ⋯ menu.",
                      justify=tk.LEFT, style="Time.TLabel").pack(side=tk.TOP, anchor=tk.W, pady=8)
            return
        plot = self.ctrl.plots.get(self.pid)
        v.title.config(text=f"{plot.NAME}  {self.pid}")
        parent = v.body
        self._type_picker(parent, plot)
        values = plot.settings()
        linked = plot.link is not None
        groups: dict[str, list[dict]] = {}
        for f in plot.fields():
            groups.setdefault(f["group"], []).append(f)
        for name, fields in groups.items():
            body = self._section(parent, name)
            basic = [f for f in fields if not f["advanced"]]
            adv = [f for f in fields if f["advanced"]]
            for row, f in enumerate(basic):
                self._field(body, row, f, values, linked)
            if adv:
                more = self._section(body, f"{name} advanced", text="Expert", row=len(basic), default=False)
                for row, f in enumerate(adv):
                    self._field(more, row, f, values, linked)
        if plot.MARKERS:
            self._marker_controls(self._section(parent, "Markers"), plot)
        if self.ctrl.plots.linkable(self.pid) or plot.link is not None:
            self._link_picker(self._section(parent, "Link"), plot)
        self._actions(self._section(parent, "Actions & export"), plot)

    def _sections(self) -> dict:
        return self.ctrl.panels.keep.setdefault(self.pid, {}).setdefault("sections", {})

    def _section(self, parent, key: str, text: str | None = None, row: int | None = None, default=True) -> ttk.Frame:
        """A titled section whose body the title button shows and hides, open state survives rebuilds"""
        opened = self._sections()
        opened.setdefault(key, default)
        outer = ttk.Frame(parent)
        if row is None:
            outer.pack(side=tk.TOP, fill=tk.X, pady=(2, 0))
        else:
            outer.grid(row=row, column=0, columnspan=2, sticky=tk.EW)
        body = ttk.Frame(outer, padding=(8, 0, 0, 2))
        body.columnconfigure(1, weight=1)
        btn = ttk.Button(outer, style="Toolbutton")
        def show():
            btn.config(text=("▾ " if opened[key] else "▸ ") + (text or key))
            if opened[key]:
                body.pack(side=tk.TOP, fill=tk.X)
            else:
                body.pack_forget()
        def toggle():
            opened[key] = not opened[key]
            show()
        btn.config(command=toggle)
        btn.pack(side=tk.TOP, anchor=tk.W)
        show()
        return body

    def _field(self, parent, row: int, f: dict, values: dict, linked: bool):
        key, kind = f["key"], f["kind"]
        label = f["label"] + (" 🔗" if linked and f["scope"] == "link" else "")
        lbl = ttk.Label(parent, text=label)
        lbl.grid(row=row, column=0, sticky=tk.W)
        self.labels[key] = (lbl, label)
        if kind == "check":
            var = tk.BooleanVar(parent, bool(values[key]))
            w = ttk.Checkbutton(parent, variable=var, command=lambda k=key: self.commit(k))
        elif kind == "select":
            var = tk.StringVar(parent, str(values[key]))
            w = ttk.Combobox(parent, textvariable=var, values=f["options"], state="readonly", width=10)
            w.bind("<<ComboboxSelected>>", lambda e, k=key: self.commit(k))
        else:
            var = tk.StringVar(parent, str(values[key]))
            w = ttk.Entry(parent, textvariable=var, width=11)
            w.bind("<Return>", lambda e, k=key: self.commit(k))
            w.bind("<FocusOut>", lambda e, k=key: self.commit_if_changed(k)) # leaving the field keeps what was typed
        self.vars[key] = var
        w.grid(row=row, column=1, sticky=tk.E)
        if f.get("auto") and kind == "text":
            self._auto_switch(parent, row, key, var, values[key])
        if f.get("when"):
            self.gated[key] = w
            self._apply_when()
        self._apply_notes()

    def _auto_switch(self, parent, row: int, key: str, var, now):
        """Auto / manual beside a setting that takes a value or "auto": ticked, the plot chooses"""
        last = [str(now)] if str(now) != "auto" else []
        on = tk.BooleanVar(parent, str(now) == "auto")
        def toggle():
            if on.get():
                if var.get() != "auto":
                    last[:] = [var.get()]
                var.set("auto")
            else:
                var.set(last[0] if last else "")
            if var.get():
                self.commit(key)
        ttk.Checkbutton(parent, text="Auto", variable=on, command=toggle).grid(row=row, column=2, sticky=tk.W)
        self.autos[key] = on

    def _apply_notes(self):
        """What a setting was asked for against what it got (`Plot.notes`) under its label"""
        if self.pid is None or self.pid not in self.ctrl.plots.plots:
            return
        notes = self.ctrl.plots.get(self.pid).notes()
        for key, (lbl, base) in self.labels.items():
            lbl.config(text=f"{base}\n{notes[key]}" if key in notes else base)

    def _apply_when(self):
        """Grey out (not hide) the fields the plot's current mode does not use, the plot says which (`Plot.inactive`)"""
        if self.pid is None or self.pid not in self.ctrl.plots.plots:
            return
        off = self.ctrl.plots.get(self.pid).inactive()
        for key, w in self.gated.items():
            w.state(["disabled" if key in off else "!disabled"])

    def _type_picker(self, parent, plot):
        fr = ttk.Frame(parent, padding=(8, 2, 0, 2))
        fr.pack(side=tk.TOP, fill=tk.X)
        fr.columnconfigure(1, weight=1)
        ttk.Label(fr, text="Type").grid(row=0, column=0, sticky=tk.W)
        var = tk.StringVar(fr, plot.NAME)
        box = ttk.Combobox(fr, textvariable=var, values=self.ctrl.plot_types, state="readonly", width=16)
        box.grid(row=0, column=1, sticky=tk.E)
        pid = self.pid
        def pick(_e):
            if var.get() != self.ctrl.plots.get(pid).NAME:
                self.ctrl.when_idle(lambda: self.ctrl.panels.retype(pid, var.get()))
        box.bind("<<ComboboxSelected>>", pick)

    def _link_picker(self, parent, plot):
        """Link this plot to another of its domain, they then share level / processing settings and markers"""
        plots = self.ctrl.plots
        targets = plots.linkable(self.pid)
        ttk.Label(parent, text="Link").grid(row=0, column=0, sticky=tk.W)
        names = {f"{t} {plots.get(t).NAME}": t for t in targets}
        link = plot.link
        current = f"{link.id}: " + ", ".join(m for m in link.members if m != self.pid) if link else "none"
        var = tk.StringVar(parent, current)
        box = ttk.Combobox(parent, textvariable=var, values=["none", *names], state="readonly", width=14)
        box.grid(row=0, column=1, sticky=tk.E)
        pid = self.pid
        def pick(_e):
            choice = var.get()
            try:
                if choice == "none":
                    self.ctrl.unlink_plot(pid)
                elif choice in names:
                    self.ctrl.link_plot(pid, names[choice])
            except ValueError as e:
                self.ctrl.show_message(str(e))
            self.ctrl.when_idle(self.ctrl.panels.rebuild_settings)
        box.bind("<<ComboboxSelected>>", pick)

    def _on_pane(self, fn):
        """fn(the plot's pane), while it has one (it is shown)"""
        pane = self.pane
        if pane is not None:
            fn(pane)

    def _marker_controls(self, parent, plot):
        pane = self.pane
        ttk.Label(parent, text="Add marker").grid(row=0, column=0, sticky=tk.W)
        var = tk.StringVar(parent, "")
        box = ttk.Combobox(parent, textvariable=var, values=list(plot.markers.kinds()), state="readonly", width=10)
        box.grid(row=0, column=1, sticky=tk.E)
        pid = self.pid
        def add(_e):
            self._on_pane(lambda p: p._marker_op(lambda: self.ctrl.add_marker(pid, var.get())))
            var.set("")
        box.bind("<<ComboboxSelected>>", add)
        keep = self.ctrl.panels.keep.setdefault(pid, {})
        keep.setdefault("tool", TOOLS[0])
        ttk.Label(parent, text="Drag draws").grid(row=1, column=0, sticky=tk.W)
        tool = tk.StringVar(parent, keep["tool"])
        draw = ttk.Combobox(parent, textvariable=tool, values=list(TOOLS), state="readonly", width=10)
        draw.grid(row=1, column=1, sticky=tk.E)
        draw.bind("<<ComboboxSelected>>", lambda _e: keep.__setitem__("tool", tool.get()))
        self.vars["_tool"] = tool
        ttk.Label(parent, text="The row selected in the table under the plot\n(Delete removes it, a double click edits it):",
                  style="Time.TLabel", justify=tk.LEFT).grid(
            row=2, column=0, columnspan=2, sticky=tk.W, pady=(4, 0))
        btns = ttk.Frame(parent)
        btns.grid(row=3, column=0, columnspan=2, sticky=tk.W)
        ttk.Button(btns, text="Edit", command=lambda: self._on_pane(lambda p: p._edit_marker())).pack(side=tk.LEFT)
        ttk.Button(btns, text="Delete", command=lambda: self._on_pane(lambda p: p._marker_op(
            lambda: self.ctrl.del_marker(pid, p._selected())))).pack(side=tk.LEFT)
        peaks = ttk.Frame(parent) # the selected marker's actions (a peak marker's next peak)
        peaks.grid(row=4, column=0, columnspan=2, sticky=tk.W)
        for action, label in (("prev", "▲"), ("next", "▼"), ("left", "◀"), ("right", "▶"), ("to center", "→C"), ("to ref", "→R")):
            ttk.Button(peaks, text=label, width=3 if len(label) == 1 else 4,
                       command=lambda a=action: self._on_pane(lambda p: p._marker_op(
                           lambda: self.ctrl.marker_action(pid, p._selected(), a)))).pack(side=tk.LEFT)
        if pane is None: # not shown (another tab): nothing to select rows in
            for w in (*btns.winfo_children(), *peaks.winfo_children()):
                if isinstance(w, ttk.Button):
                    w.state(["disabled"])

    def _actions(self, parent, plot):
        row = ttk.Frame(parent)
        row.grid(row=0, column=0, columnspan=2, sticky=tk.W)
        for action in plot.ACTIONS:
            ttk.Button(row, text=action, command=lambda a=action: self.ctrl.panels.plot_action(self.pid, a)).pack(side=tk.LEFT)
        exp = ttk.Menubutton(parent, text="Export ▾")
        menu = tk.Menu(exp, tearoff=0)
        for what, label in EXPORTS:
            menu.add_command(label=label, command=lambda w=what: self.pane.export(w) if self.pane else None)
        exp.config(menu=menu)
        exp.grid(row=1, column=0, sticky=tk.W, pady=(2, 0))

    def commit(self, key):
        """Apply a widget's value to the plot, the widgets show what the plots really hold afterwards"""
        try:
            self.ctrl.set_plot(self.pid, key, self.vars[key].get())
        except ValueError as e:
            self.ctrl.show_message(str(e))
        self.ctrl.panels.refresh()

    def commit_if_changed(self, key):
        if self.pid in self.ctrl.plots.plots and self.vars[key].get() != str(self.ctrl.plots.get(self.pid).settings()[key]):
            self.commit(key)

    def refresh(self):
        """Show the selected plot's current values (a linked or global change reaches it too)"""
        if self.pid is None or self.pid not in self.ctrl.plots.plots:
            return
        values = self.ctrl.plots.get(self.pid).settings()
        for key, var in self.vars.items():
            if key in values:
                var.set(values[key])
        for key, on in self.autos.items():
            on.set(str(values.get(key)) == "auto")
        self._apply_when()
        self._apply_notes()
