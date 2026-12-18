import tkinter as tk
import tkinter.ttk as ttk

from .sink import Sink


class SinkLive(Sink):
    __slots__ = (
        # control panel
        "cl_var_dev", "cl_cb_dev", "cl_lbl_status", "cl_btn_claim", "cl_btn_reconnect", "cl_btn_record", "cl_lbl_live",
        "cl_var_rx", "cl_ent_rx",
        "cl_fr_stages", "cl_stage_vars", "cl_stage_ents", "cl_fr_options", "cl_option_vars", "cl_option_widgets",
        "cl_lbl_ant", "cl_var_ant", "cl_cb_ant"
    )
    def __init__(self, view, **kwargs):
        super().__init__(view, **kwargs)
        self.cl_var_dev: tk.StringVar = None # type: ignore
        self.cl_cb_dev: ttk.Combobox = None # type: ignore
        self.cl_var_rx: tk.StringVar = None # type: ignore
        self.cl_ent_rx: ttk.Entry = None # type: ignore
        self.cl_fr_stages: ttk.Frame = None # type: ignore
        self.cl_lbl_ant: ttk.Label = None # type: ignore
        self.cl_var_ant: tk.StringVar = None # type: ignore
        self.cl_cb_ant: ttk.Combobox = None # type: ignore
        self.cl_stage_vars: dict[str, tk.StringVar] = {}
        self.cl_stage_ents: dict[str, ttk.Entry] = {}
        self.cl_fr_options: ttk.Frame = None # type: ignore
        self.cl_option_vars: dict[str, tk.Variable] = {}
        self.cl_option_widgets: dict[str, tk.Widget] = {}

    def draw_cl(self, parent, row=0):
        parent.columnconfigure(1, weight=1)
        self.cl_var_dev = tk.StringVar(parent)
        ttk.Label(parent, text="Device:").grid(row=row,column=0, sticky=tk.W)
        self.cl_cb_dev = ttk.Combobox(parent, textvariable=self.cl_var_dev, width=20)
        self.cl_cb_dev.grid(row=row,column=1, sticky=tk.NSEW)
        row += 1
        self.cl_lbl_status = ttk.Label(parent, text="", wraplength=220, justify=tk.LEFT)
        self.cl_lbl_status.grid(row=row,column=0,columnspan=2, sticky=tk.W)
        row += 1
        buttons = ttk.Frame(parent)
        buttons.grid(row=row,column=0,columnspan=2, sticky=tk.EW)
        self.cl_btn_claim = ttk.Button(buttons, text="Claim")
        self.cl_btn_claim.pack(side=tk.LEFT)
        self.cl_btn_reconnect = ttk.Button(buttons, text="Reconnect")
        self.cl_btn_reconnect.pack(side=tk.LEFT, padx=4)
        self.cl_btn_record = ttk.Button(buttons, text="Record")
        self.cl_btn_record.pack(side=tk.LEFT)
        row += 1
        self.cl_lbl_live = ttk.Label(parent, text="", wraplength=220, justify=tk.LEFT) # samples lost, the recording
        self.cl_lbl_live.grid(row=row,column=0,columnspan=2, sticky=tk.W)
        row += 1
        ttk.Separator(parent, orient=tk.HORIZONTAL).grid(row=row, column=0, columnspan=2, pady=5, sticky=tk.EW)
        row += 1
        self.cl_lbl_ant = ttk.Label(parent, text="Antenna:")
        self.cl_var_ant = tk.StringVar(parent)
        self.cl_cb_ant = ttk.Combobox(parent, textvariable=self.cl_var_ant, width=20, state="readonly")
        self.cl_lbl_ant.grid(row=row,column=0, sticky=tk.W)
        self.cl_cb_ant.grid(row=row,column=1, sticky=tk.NSEW)
        row += 1
        self.cl_var_rx = tk.StringVar(parent)
        ttk.Label(parent, text="Rx Gain:").grid(row=row,column=0, sticky=tk.W)
        self.cl_ent_rx = ttk.Entry(parent, textvariable=self.cl_var_rx, width=5)
        self.cl_ent_rx.grid(row=row,column=1, sticky=tk.E)
        row += 1
        self.cl_fr_stages = ttk.Frame(parent)
        self.cl_fr_stages.columnconfigure(1, weight=1)
        self.cl_fr_stages.grid(row=row,column=0,columnspan=2, sticky=tk.NSEW)
        row += 1
        self.cl_fr_options = ttk.Frame(parent) # the radio's other controls: filter, reference error, clock, DC correction...
        self.cl_fr_options.columnconfigure(1, weight=1)
        self.cl_fr_options.grid(row=row,column=0,columnspan=2, sticky=tk.NSEW)
        return row

    def set_options(self, options):
        """Rebuild the rows of the radio's controls other than gain, from [{key, label, kind, choices, unit, group, advanced}] (in the
        order to show them): a frame per group, the advanced ones folded under a toggle. (variable, widget) by key"""
        for w in self.cl_fr_options.winfo_children():
            w.destroy()
        self.cl_option_vars, self.cl_option_widgets = {}, {}
        basic = [o for o in options if not o.get("advanced")]
        advanced = [o for o in options if o.get("advanced")]
        row = self._option_rows(self.cl_fr_options, basic, 0)
        if advanced:
            holder = ttk.Frame(self.cl_fr_options)
            holder.columnconfigure(0, weight=1)
            shown = tk.BooleanVar(self.cl_fr_options, value=False)
            def fold():
                holder.grid() if shown.get() else holder.grid_remove()
            ttk.Checkbutton(self.cl_fr_options, text="Expert", variable=shown, command=fold, style="Toolbutton").grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=(4, 0))
            holder.grid(row=row + 1, column=0, columnspan=2, sticky=tk.EW)
            self._option_rows(holder, advanced, 0)
            holder.grid_remove()
        return self.cl_option_vars, self.cl_option_widgets

    def _option_rows(self, parent, options, row):
        """The options in a frame for each group (just rows when there is one group): the next free row"""
        groups: dict[str, list] = {}
        for o in options:
            groups.setdefault(o.get("group", ""), []).append(o)
        for name, members in groups.items():
            if len(groups) > 1:
                frame = ttk.LabelFrame(parent, text=name)
                frame.columnconfigure(1, weight=1)
                frame.grid(row=row, column=0, columnspan=2, sticky=tk.EW, pady=(3, 0))
                row += 1
                at = 0
            else:
                frame, at = parent, row
            for o in members:
                unit = f" ({o['unit']})" if o.get("unit") and o["kind"] == "number" else ""
                ttk.Label(frame, text=f"{o['label']}{unit}:").grid(row=at, column=0, sticky=tk.W)
                if o["kind"] == "bool":
                    var = tk.BooleanVar(frame)
                    widget = ttk.Checkbutton(frame, variable=var)
                elif o["kind"] == "choice":
                    var = tk.StringVar(frame)
                    widget = ttk.Combobox(frame, textvariable=var, values=o["choices"], state="readonly", width=12)
                else:
                    var = tk.StringVar(frame)
                    widget = ttk.Entry(frame, textvariable=var, width=10)
                widget.grid(row=at, column=1, sticky=tk.E)
                self.cl_option_vars[o["key"]] = var
                self.cl_option_widgets[o["key"]] = widget
                at += 1
            if len(groups) == 1:
                row = at
        return row

    def set_antennas(self, labels, selected):
        """The antenna choices (hidden when the radio has none to choose from), `selected`: the label in use"""
        if not labels:
            self.cl_lbl_ant.grid_remove()
            self.cl_cb_ant.grid_remove()
            return
        self.cl_lbl_ant.grid()
        self.cl_cb_ant.grid()
        self.cl_cb_ant.config(values=labels)
        self.cl_var_ant.set(selected or "")

    def set_stages(self, stages):
        """Rebuild the gain stage entries from {name: GainStage}, as declared by the device"""
        for w in self.cl_fr_stages.winfo_children():
            w.destroy()
        self.cl_stage_vars = {}
        self.cl_stage_ents = {}
        for i, name in enumerate(stages):
            var = tk.StringVar(self.cl_fr_stages)
            ttk.Label(self.cl_fr_stages, text=f"Rx {name} Gain (dB):").grid(row=i,column=0, sticky=tk.W)
            ent = ttk.Entry(self.cl_fr_stages, textvariable=var, width=5)
            ent.grid(row=i,column=1, sticky=tk.E)
            self.cl_stage_vars[name] = var
            self.cl_stage_ents[name] = ent
        return self.cl_stage_ents
