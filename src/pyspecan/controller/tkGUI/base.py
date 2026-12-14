"""tkGUI Controller

Binds the tk widgets to the shared controller core. Plots are drawn by `PlotPane`,
frames reach the main thread through a queue (tk widgets must not be touched from
the playback thread).
"""
import collections
import signal
import threading
import time
import tkinter as tk
from tkinter import ttk

from pysdrlib import units

from ... import logger, settings
from ...backend.tk import theme as theme_tk
from ...model.model import Model
from ...plots import GLOBAL_SETTINGS
from ...plots.format import about_text
from ...plots.frame import IMAGE, LINE, SCATTER, THREE_D, Frame
from ...utils import args, dialog
from ...view.tkGUI.base import View as GUI
from ...view.tkGUI.base import ViewConfig
from ...view.tkGUI.tooltip import Tooltip
from ..base import Controller as _Controller
from ..setup import measurement
from .panels import PanelController
from .sink import Sink

LAYOUT_FILES = [("pyspecan layout", "*.json"), ("All files", "*")]

def args_ctrl(parser):
    ctrl = args.get_group(parser, "View (tkGUI)")
    ctrl.add_argument("--theme", default=ViewConfig.theme, choices=[k for k in theme_tk.theme.keys()])
    return ctrl

class Controller(_Controller):
    """tkGUI Controller"""
    FEATURES = {LINE, SCATTER, IMAGE, THREE_D}
    CONSOLE_STATUS = True

    def __init__(self, model: Model, view: GUI, sink, **kwargs):
        super().__init__(model, view, **kwargs)
        self.log = logger.new("tkGUI")
        self.view: GUI = self.view # type hints
        self.sink_ui: Sink = sink(self)
        self._queue: collections.deque = collections.deque(maxlen=64)
        self._queue_lock = threading.Lock()
        self._message_until = 0.0
        self._failing: set[str] = set() # plots whose limits fail, to say when one starts to
        self._polling = False
        self._dirty = False
        self._deferred: list = []
        self._shown: dict[str, str] = {} # what refresh put in each entry: leaving one that was edited applies it

        v = self.view
        v.tb_btn_start.config(command=self.sink_ui.start)
        v.tb_btn_stop.config(command=self.sink_ui.stop)
        v.tb_btn_reset.config(command=self.sink_ui.reset)
        for entry, key in (
            (v.tb_ent_sweep, "sweep"), (v.tb_ent_show, "show"), (v.cl_ent_fs, "fs"), (v.cl_ent_cf, "cf"),
            (v.cl_ent_nfft_exp, "nfft_exp"), (v.cl_ent_overlap, "overlap"),
        ):
            entry.bind("<Return>", lambda e, k=key: self.commit(k))
            entry.bind("<FocusOut>", lambda e, k=key: self.commit(k) if self._var(k).get() != self._shown.get(k) else None)

        style = kwargs.get("theme", ViewConfig.theme)
        theme_tk.get(style)(self.view.root) # pyright: ignore[reportCallIssue]
        v.inspector.canvas.configure(background=ttk.Style().lookup("TFrame", "background")) # a tk widget: the theme passes it by

        self.global_vars: dict[str, tk.StringVar] = {}
        self._build_globals()

        self.panels = PanelController(self, self.view.panel)
        self.tooltip = Tooltip(v.root)
        self.build_add_menu()
        v.tb_btn_layout_save.config(command=self.save_layout_dialog)
        v.tb_btn_setup.config(command=self.show_setup)
        v.tb_btn_autotune.config(command=self.autotune_clicked)
        v.tb_btn_autocouple.config(command=self.autocouple_clicked)
        v.tb_menu_presets.config(postcommand=self.fill_presets)
        v.tb_btn_layout_load.config(command=self.load_layout_dialog)
        self.panels.rebuild()

        self.refresh()
        self.view.root.protocol("WM_DELETE_WINDOW", self.quit)
        if threading.current_thread() is threading.main_thread():
            # Ctrl-C: tk's loop runs in C and would swallow the KeyboardInterrupt in a callback, quit from the loop instead
            signal.signal(signal.SIGINT, lambda *_: self.view.root.after(0, self.quit))
        self.start_stream()
        self._poll_id = self.view.root.after(settings.tkgui_base.POLL, self._poll)

    # --- core hooks --- #
    def deliver(self, frames: dict[str, Frame], status: dict):
        """Runs on the playback thread"""
        with self._queue_lock:
            self._queue.append(frames)

    def reset_plots(self):
        super().reset_plots()
        with self._queue_lock:
            self._queue.clear()
        self.panels.on_reset()

    def state_changed(self):
        self._dirty = True # the playback thread must not touch widgets, the poll shows it

    def _poll(self):
        """Main thread: draw what the playback thread produced, follow its state"""
        if not self.running or self._polling:
            return
        # drawing flushes the event loop (blitting), so other callbacks run in the middle of it,
        # including one that closes the window. Don't re-enter, and ignore widgets that went away.
        self._polling = True
        try:
            shown = set(self.panels.panes)
            if shown and shown != set(self.plots.visible()): # a preset or a recalled state (also over SCPI) changed the plots
                self.panels.keep.clear()
                self.panels.rebuild()
                self._dirty = True
            with self._queue_lock:
                queued = list(self._queue)
                self._queue.clear()
            t0 = time.perf_counter()
            for frames in queued:
                self.panels.push(frames)
            self.panels.render() # also draws panes that were rebuilt and are waiting for their last frame
            if queued:
                self.view.tb_var_draw_time.set(f"{time.perf_counter() - t0:06.3f}s")
            if self._dirty:
                self._dirty = False
                self.refresh() # the radio was retuned elsewhere, or went away
            else:
                self.draw_tb()
        except tk.TclError:
            if self.running:
                raise
        except Exception as e: # said, and the next poll is still made
            self.report_error("drawing failed", e)
        finally:
            if self.running:
                try:
                    self._poll_id = self.view.root.after(settings.tkgui_base.POLL, self._poll)
                except tk.TclError: # the window was closed in the middle
                    pass
            self._polling = False
            deferred, self._deferred = self._deferred, []
            for fn in deferred:
                fn()

    def _build_globals(self):
        """Settings every plot shares (calibration), one section per group under the source settings"""
        groups: dict[str, list] = {}
        for g in GLOBAL_SETTINGS:
            groups.setdefault(g.group, []).append(g)
        for name, items in groups.items():
            fr = ttk.LabelFrame(self.view.fr_cl, text=name)
            fr.pack(padx=2, pady=2, fill=tk.X)
            for row, g in enumerate(items):
                ttk.Label(fr, text=g.label).grid(row=row, column=0, sticky=tk.W)
                var = tk.StringVar(fr)
                ent = ttk.Entry(fr, textvariable=var, width=8)
                ent.grid(row=row, column=1, sticky=tk.E)
                ent.bind("<Return>", lambda e, k=g.key: self.apply_setting(k, self.global_vars[k].get()))
                ent.bind("<FocusOut>", lambda e, k=g.key: self.apply_setting(k, self.global_vars[k].get())
                         if self.global_vars[k].get() != str(self.plots.globals[k]) else None)
                self.global_vars[g.key] = var

    # --- widgets <- state --- #
    def show_message(self, text: str, seconds=4.0):
        self._message_until = time.monotonic() + seconds
        self.view.tb_lbl_msg.configure(text=text)

    def draw_tb(self):
        v = self.view
        status = self.get_status()
        v.tb_btn_start.config(state="disabled" if status["playing"] else "normal")
        v.tb_btn_stop.config(state="normal" if status["playing"] else "disabled")
        if time.monotonic() >= self._message_until:
            v.tb_lbl_msg.configure(text=status["message"])
        self.sink_ui.draw_tb(status)
        self.draw_measurement()
        self.check_limits()

    def check_limits(self):
        """A limit that starts to fail: the message and the bell"""
        failing = {p for p in self.plots.visible() if self.plots.get(p).MARKERS and self.plots.get(p).markers.overall() == "FAIL"}
        new = failing - self._failing
        self._failing = failing
        if new:
            self.show_message(f"Limit FAIL on {', '.join(sorted(new))}", seconds=8)
            self.view.root.bell()

    def draw_measurement(self):
        """The line under the toolbar: what the selected plot measures right now"""
        pid = self.panels.selected if hasattr(self, "panels") else None
        text = "  ".join(f"{m['name']} {m['value']}" for m in measurement(self, pid)) if pid else ""
        if text != self.view.lbl_meas.cget("text"):
            self.view.lbl_meas.config(text=text)

    def autotune_clicked(self):
        try:
            self.show_message(self.auto_tune(self.panels.selected))
        except ValueError as e:
            self.show_message(str(e), seconds=6)

    def autocouple_clicked(self):
        try:
            self.show_message(self.auto_couple(self.panels.selected))
        except ValueError as e:
            self.show_message(str(e), seconds=6)
        self.refresh()
        self.panels.rebuild_settings()

    def fill_presets(self):
        """The Presets menu as it opens: back to the start, save under a name, then each saved setup to recall or delete"""
        menu = self.view.tb_menu_presets
        menu.delete(0, tk.END)
        menu.add_command(label="Preset (back to how it started)", command=lambda: self._preset(self.preset_default))
        menu.add_command(label="Save setup as…", command=self._preset_save)
        menu.add_separator()
        for name in self.factory_presets():
            menu.add_command(label=f"Factory: {name}", command=lambda n=name: self._preset(lambda: self.recall_preset(n)))
        names = self.presets()
        if names:
            menu.add_separator()
        for name in names:
            menu.add_command(label=f"Recall {name}", command=lambda n=name: self._preset(lambda: self.recall_preset(n)))
        for name in names:
            menu.add_command(label=f"Delete {name}", command=lambda n=name: self._preset(lambda: self.delete_preset(n)))
        menu.add_separator()
        filled = self.registers()
        for n in filled:
            menu.add_command(label=f"Recall register {n}", command=lambda n=n: self._preset(lambda: self.recall_register(n)))
        save = tk.Menu(menu, tearoff=0)
        for n in range(1, 11):
            save.add_command(label=f"Register {n}" + (" (replace)" if n in filled else ""),
                             command=lambda n=n: self._preset(lambda: self.save_register(n)))
        menu.add_cascade(label="Save to register", menu=save)

    def _preset(self, fn):
        def run():
            try:
                fn()
            except ValueError as e:
                self.show_message(str(e), seconds=8)
            self.panels.keep.clear()
            self.panels.rebuild()
            self.refresh()
        self.when_idle(run) # not in the middle of drawing the panes it replaces

    def _preset_save(self):
        from tkinter import simpledialog
        name = simpledialog.askstring("Save setup", "Name for this setup", parent=self.view.root)
        if name:
            self._preset(lambda: self.save_preset(name))

    def show_setup(self):
        """The signal chain, input to display, one box per block (a click opens the pane where it is set)"""
        top = tk.Toplevel(self.view.root)
        top.title("Setup")
        top.configure(background=ttk.Style().lookup("TFrame", "background") or None)
        self._setup_fill(top)

    def _setup_fill(self, top: "tk.Toplevel"):
        """The Setup window's blocks, made again after a change"""
        if not top.winfo_exists():
            return
        for child in top.winfo_children():
            child.destroy()
        panes = {"source": "controls", "radio": "controls", "tuning": "controls", "trigger": "inspector",
                 "analysis": "inspector", "display": "inspector"}
        for block in self.get_state()["setup"]:
            fr = ttk.LabelFrame(top, text=block["name"])
            fr.pack(fill=tk.X, padx=6, pady=3)
            ttk.Label(fr, text="\n".join(block["lines"]), justify=tk.LEFT).pack(side=tk.LEFT, padx=6, pady=2)
            pane = panes.get(block["target"])
            if pane:
                ttk.Button(fr, text="Open", command=lambda p=pane: self.view.toggle_pane(p, True)).pack(side=tk.RIGHT, padx=6)
            if block.get("edit"):
                grid = ttk.Frame(fr)
                grid.pack(side=tk.RIGHT, padx=6)
                for row, e in enumerate(block["edit"]):
                    ttk.Label(grid, text=e["label"]).grid(row=row, column=0, sticky=tk.W)
                    var = tk.StringVar(grid, str(e["value"]))
                    if e["kind"] == "select":
                        w = ttk.Combobox(grid, textvariable=var, values=e["options"], state="readonly", width=12)
                        w.bind("<<ComboboxSelected>>", lambda _ev, e=e, var=var: self._setup_apply(e, var.get(), top))
                    else:
                        w = ttk.Entry(grid, textvariable=var, width=12)
                        for seq in ("<Return>", "<FocusOut>"): # leaving the field applies it too, not only Enter
                            w.bind(seq, lambda _ev, e=e, var=var: var.get() != str(e["value"]) and self._setup_apply(e, var.get(), top))
                    w.grid(row=row, column=1, sticky=tk.E)
        ttk.Button(top, text="Close", command=top.destroy).pack(pady=4)

    def _setup_apply(self, e: dict, value: str, top: "tk.Toplevel | None" = None):
        """A value changed in the Setup dialog: where it belongs (a global, a plot's, the radio's)"""
        try:
            if e["scope"] == "plot":
                self.set_plot(e["pid"], e["key"], value)
            elif e["scope"] == "radio":
                self.set_radio(e["key"], value)
            else:
                self.setting(e["key"], value)
        except Exception as err:
            self.show_message(str(err), seconds=6)
        self.refresh()
        self.panels.rebuild_settings()
        if top is not None: # once the event is done: it came from a widget that goes
            top.after_idle(self._setup_fill, top)

    def refresh(self):
        """Show the model's settings in the widgets"""
        v, m = self.view, self.model
        v.tb_var_sweep.set(f"{m.get_sweep_time():02.3f}")
        v.tb_var_show.set(f"{self.time_show:02.3f}")
        v.cl_var_fs.set(units.format(m.get_fs(), "Hz"))
        v.cl_var_cf.set(units.format(m.get_cf(), "Hz"))
        v.cl_var_nfft_exp.set(str(m.get_nfft().bit_length() - 1))
        v.cl_lbl_nfft.config(text=str(m.get_nfft()))
        v.cl_var_overlap.set(f"{m.get_overlap():.2f}")
        v.cl_lbl_block_size.configure(text=str(m.get_block_size()))
        v.cl_lbl_sweep_samples.configure(text=str(m.get_sweep_samples()))
        for key, var in self.global_vars.items():
            var.set(str(self.plots.globals[key]))
        self._shown = {k: self._var(k).get() for k in ("sweep", "show", "fs", "cf", "nfft_exp", "overlap")}
        if hasattr(self, "panels"):
            self.panels.refresh()
        self.sink_ui.draw_cl()
        self.draw_tb()

    # --- widgets -> state --- #
    def apply_setting(self, key, value):
        """Change a setting, errors go to the message label instead of the console"""
        try:
            self.setting(key, value)
        except Exception as e: # also what the radio library raises (Busy, NotController...)
            self.show_message(str(e))
        self.refresh()

    def run_command(self, cmd):
        try:
            self.command(cmd)
        except Exception as e: # also what the radio library raises (Busy, NotController...)
            self.show_message(str(e))
        self.refresh() # a command can change who controls the radio, and the settings with it

    def when_idle(self, fn):
        """Run `fn` now, or once the drawing in progress is done: drawing runs the event loop, and
        rearranging plots in the middle of it would destroy the widgets being drawn"""
        if self._polling:
            self._deferred.append(fn)
        else:
            fn()

    def save_layout_dialog(self):
        path = dialog.save_file("Save layout", LAYOUT_FILES, ".json")
        if path is None:
            return None
        try:
            path.write_text(self.save_layout() + "\n")
        except OSError as e:
            return self.show_message(f"Layout not saved: {e}")
        self.show_message(f"Saved {path.name}")

    def load_layout_dialog(self):
        path = dialog.get_file(False, "Load layout", LAYOUT_FILES)
        if path is None:
            return
        def load():
            try:
                self.load_layout(path.read_text())
            except (OSError, ValueError) as e:
                return self.show_message(f"Layout not loaded: {e}", seconds=8)
            self.panels.keep.clear()
            self.panels.rebuild()
            self.show_message(f"Loaded {path.name}")
        self.when_idle(load) # not in the middle of drawing the panes it replaces

    def build_add_menu(self):
        """The "+ Add plot" menu: a submenu per category, what a plot does shown beside its entry as it is selected"""
        menu = self.view.tb_menu_add
        menu.delete(0, "end")
        info = self.plot_info()
        self.add_menu_items = {} # plot type -> (submenu, index), for invoking an entry like a user
        for category, names in self.plot_groups():
            sub = tk.Menu(menu, tearoff=0)
            for k, name in enumerate(names):
                sub.add_command(label=name, command=lambda n=name: self.add_from_menu(n))
                self.add_menu_items[name] = (sub, k)
            sub.bind("<<MenuSelect>>", lambda _e, m=sub, n=names: self._about_entry(m, n, info))
            sub.bind("<Unmap>", lambda _e: self.tooltip.hide())
            menu.add_cascade(label=category, menu=sub)

    def _about_entry(self, menu, names, info):
        """Show what the selected entry's plot does beside the menu"""
        try:
            k = menu.index("active")
        except tk.TclError:
            k = None
        if k is None or not 0 <= k < len(names):
            self.tooltip.hide()
            return
        x = menu.winfo_rootx() + menu.winfo_width() + 4
        y = menu.winfo_rooty() + menu.yposition(k)
        self.tooltip.show(about_text(names[k], info[names[k]]), x, y)

    def add_from_menu(self, name: str):
        self.tooltip.hide()
        if name in self.plot_types:
            self.when_idle(lambda: self.panels.add(name))

    def _var(self, key) -> tk.StringVar:
        v = self.view
        return {"sweep": v.tb_var_sweep, "show": v.tb_var_show, "fs": v.cl_var_fs, "cf": v.cl_var_cf,
                "nfft_exp": v.cl_var_nfft_exp, "overlap": v.cl_var_overlap}[key]

    def commit(self, key):
        self.apply_setting(key, self._var(key).get())

    def quit(self):
        if getattr(self, "_quit", False): # the window closing and Ctrl-C can both ask
            return
        self._quit = True
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGINT, signal.default_int_handler)
        super().quit()
        try:
            self.view.root.after_cancel(self._poll_id)
        except (tk.TclError, AttributeError):
            pass
        self.view.root.quit()
        self.view.root.destroy()

