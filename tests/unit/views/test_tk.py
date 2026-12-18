"""tkGUI: adding plots from the dropdown and rearranging them by dragging. Needs a display (xvfb-run)."""
import sys
import time

import numpy as np
import pytest

tk = pytest.importorskip("tkinter")
pytest.importorskip("matplotlib")

from conftest import with_band
from pyspecan.config import Sink, View
from pyspecan.controller.controller import GetController
from pyspecan.model.model import GetModel
from pyspecan.view.view import GetView


@pytest.fixture
def app(tmp_path):
    path = tmp_path / "capture.cf32"
    t = np.arange(20000) / 10000
    x = with_band(np.exp(2j*np.pi*1000*t), 10000, 1000, 1500)
    rng = np.random.default_rng(0) # a floor, as a capture has: rpps' survey finds nothing in a noiseless short block
    (x + 1e-3*(rng.standard_normal(len(x)) + 1j*rng.standard_normal(len(x)))).astype(np.complex64).tofile(path)
    kw = dict(path=str(path), fmt="cf32", Fs="10k", nfft=256)
    model = GetModel(Sink.FILE)(**kw)
    try:
        view = GetView(View.tkGUI, Sink.FILE)(**kw)
    except tk.TclError:
        pytest.skip("no display")
    ctrl = GetController(View.tkGUI, Sink.FILE)(model, view, **kw)
    # in the screen's corner and on top: a drop finds its plot with winfo_containing, which on Windows asks the desktop
    # what is at that point (another window, or nothing past the edge of a runner's smaller screen; see drag())
    width, height = 1200, 800
    if sys.platform == "win32": # all of it on the screen, with room for the title bar and taskbar
        width, height = min(width, view.root.winfo_screenwidth() - 20), min(height, view.root.winfo_screenheight() - 100)
    view.root.geometry(f"{width}x{height}+0+0")
    view.root.attributes("-topmost", True)
    errors = []
    view.root.report_callback_exception = lambda *a: errors.append(a)
    yield ctrl
    ctrl.quit()
    assert not errors, errors

def settle(ctrl, n=6):
    for _ in range(n):
        ctrl.view.root.update()

def wait_for(ctrl, cond, seconds=5.0):
    """Run the event loop until `cond()`: frames reach the panes on a timer"""
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        ctrl.view.root.update()
        time.sleep(0.01)
    assert cond()

def layout(ctrl):
    """The shown tab on one line: side by side joined by | and stacked by /"""
    from pyspecan.plots import tree
    return tree.outline(ctrl.plots.tabs[ctrl.plots.active].root, lambda p: ctrl.plots.get(p).NAME)

def ids(ctrl):
    return {p.NAME: pid for pid, p in ctrl.plots}

def add(ctrl, name):
    sub, k = ctrl.add_menu_items[name] # its entry in the "+ Add plot" menu's category submenu
    sub.invoke(k) # the real command
    settle(ctrl)

def drag(ctrl, pid, target, where):
    """Press on a plot's grip, move over `where` of the target, release: like the mouse"""
    grip = ctrl.panels.panes[pid].pane.lbl_grip
    frame = next(f for f, p in ctrl.panels.frames.items() if p == target)
    x, y, w, h = frame.winfo_rootx(), frame.winfo_rooty(), frame.winfo_width(), frame.winfo_height()
    at = {"left": (.1, .5), "right": (.9, .5), "above": (.5, .1), "below": (.5, .9)}[where]
    pos = dict(rootx=int(x + w*at[0]), rooty=int(y + h*at[1]))
    if sys.platform == "win32": # on the screen, which can be smaller than the window: Windows finds nothing past its edge
        pos["rootx"] = min(pos["rootx"], frame.winfo_screenwidth() - 10)  # X11 does, xvfb-run's screen is 640x480
        pos["rooty"] = min(pos["rooty"], frame.winfo_screenheight() - 10)
    fx, fy = (pos["rootx"] - x) / w, (pos["rooty"] - y) / h # still on the intended side of the target
    assert {"left": fx < .5, "right": fx > .5, "above": fy < .5, "below": fy > .5}[where], (where, pos, (x, y, w, h))
    grip.event_generate("<ButtonPress-1>", x=3, y=3, rootx=grip.winfo_rootx() + 3, rooty=grip.winfo_rooty() + 3)
    grip.event_generate("<B1-Motion>", x=3, y=3, **pos)
    grip.event_generate("<ButtonRelease-1>", x=3, y=3, **pos)
    settle(ctrl)

def test_the_add_menu_groups_the_plots_and_adds_one(app):
    menu = app.view.tb_menu_add
    cats = [menu.entrycget(k, "label") for k in range(menu.index("end") + 1)]
    assert cats == [c for c, _ in app.plot_groups()] and cats[:2] == ["Spectrum", "Time-frequency"]
    assert sorted(app.add_menu_items) == sorted(app.plot_types) # every plot, once
    sub, k = app.add_menu_items["Persistence"]
    if sys.platform != "win32": # posting on Windows enters the native menu loop, which blocks; unposted, no entry can be active
        sub.post(10, 10) # select its entry like the pointer would: what it does shows beside the menu
        sub.activate(k)
        sub.event_generate("<<MenuSelect>>")
        settle(app)
        text = app.tooltip.label.cget("text")
        assert text.startswith("Persistence (Spectrum)") and "Data:" in text and "Use:" in text and "medium" in text
        sub.unpost()
    assert layout(app) == "PSD"
    add(app, "Spectrogram")
    assert layout(app) == "PSD / Spectrogram"
    pane = app.panels.panes[ids(app)["PSD"]].pane
    pane.lbl_grip.event_generate("<Enter>") # the plot's grip says what it does too
    settle(app)
    assert app.tooltip.label.cget("text").startswith("PSD (Spectrum)")
    pane.lbl_grip.event_generate("<Leave>")
    app.add_from_menu("not a plot")
    settle(app)
    assert layout(app) == "PSD / Spectrogram"

def test_dragging_rearranges(app):
    add(app, "Spectrogram"); add(app, "IQ"); add(app, "FFT")
    i = ids(app)
    drag(app, i["IQ"], i["PSD"], "right")
    assert layout(app) == "(PSD | IQ) / Spectrogram / FFT"
    drag(app, i["FFT"], i["Spectrogram"], "left")
    assert layout(app) == "(PSD | IQ) / (FFT | Spectrogram)"
    drag(app, i["Spectrogram"], i["PSD"], "above")
    assert layout(app) == "((Spectrogram / PSD) | IQ) / FFT" # IQ is as tall as the two beside it
    drag(app, i["PSD"], i["FFT"], "below")
    assert layout(app) == "(Spectrogram | IQ) / FFT / PSD"
    drag(app, i["IQ"], i["IQ"], "left")                 # onto itself: nothing
    assert layout(app) == "(Spectrogram | IQ) / FFT / PSD"
    assert app.panels.overlay.winfo_manager() == ""     # the drop indicator is gone

def test_a_drop_outside_any_plot_does_nothing(app):
    add(app, "IQ")
    i = ids(app)
    grip = app.panels.panes[i["IQ"]].pane.lbl_grip
    grip.event_generate("<ButtonPress-1>", x=3, y=3)
    grip.event_generate("<B1-Motion>", x=3, y=3, rootx=5000, rooty=5000)
    grip.event_generate("<ButtonRelease-1>", x=3, y=3, rootx=5000, rooty=5000)
    settle(app)
    assert layout(app) == "PSD / IQ"

def test_a_move_keeps_what_the_plots_showed(app):
    add(app, "Spectrogram")
    app.command("next"); app.command("next")
    i = ids(app)
    pane = app.panels.panes[i["Spectrogram"]]
    wait_for(app, lambda: 0 in pane.keep["images"])
    history = pane.keep["images"][0].copy()
    assert history.any()
    drag(app, i["Spectrogram"], i["PSD"], "right")
    new = app.panels.panes[i["Spectrogram"]]
    assert new is not pane and (new.keep["images"][0] == history).all()
    assert new.plotter is not None and new.plotter.fig.axes   # redrawn without waiting for a new frame
    assert len(app.panels.panes) == 2

def _menu_labels(menu):
    return [menu.entrycget(k, "label") for k in range(menu.index("end") + 1) if menu.type(k) != "separator"]

def test_the_more_menu_settings_tabs_and_closing(app):
    add(app, "IQ")
    i = ids(app)
    pane = app.panels.panes[i["IQ"]]
    pane._fill_menu()                                    # as it opens
    menu = pane.pane.menu_more
    assert _menu_labels(menu) == ["Settings…", "Export", "Move to tab", "Remove"]
    app.view.toggle_pane("inspector", False)
    menu.invoke(0)                                       # Settings…: selects it, shows the inspector
    assert app.panels.selected == i["IQ"] and app.view.pane_shown("inspector")
    assert app.panels.inspector.view.title.cget("text") == f"IQ  {i['IQ']}"
    app.panels.move_to_tab(i["IQ"], None)                # Move to tab > New tab
    settle(app)
    assert [t.name for t in app.plots.tabs] == ["Main", "Tab 2"] and app.plots.active == 1 and layout(app) == "IQ"
    assert [app.view.panel.tabs.tab(k, "text") for k in range(3)] == ["Main (1)", "Tab 2 (1)", " + "]
    pane = app.panels.panes[i["IQ"]]
    pane._fill_menu()
    pane.pane.menu_more.invoke(pane.pane.menu_more.index("end"))  # Remove
    settle(app)
    assert layout(app) == "" and i["IQ"] not in app.panels.keep and app.panels.selected is None

def test_tabs_switch_add_and_hold_their_own_plots(app):
    nb = app.view.panel.tabs
    nb.select(1)                                         # the "+" tab adds one, and shows it
    settle(app)
    assert [t.name for t in app.plots.tabs] == ["Main", "Tab 2"] and app.plots.active == 1
    add(app, "Scope")
    assert layout(app) == "Scope" and set(app.panels.panes) == {ids(app)["Scope"]} # hidden tabs keep no widgets
    nb.select(0)
    settle(app)
    assert app.plots.active == 0 and layout(app) == "PSD" and set(app.panels.panes) == {ids(app)["PSD"]}
    app.panels.rename_tab(1, "Time")
    app.panels.move_tab(1, 0)
    assert [nb.tab(k, "text") for k in range(3)] == ["Time (1)", "Main (1)", " + "] and app.plots.active == 1

def test_dropping_a_plot_on_a_tab_moves_it_there(app):
    add(app, "IQ")
    app.panels.new_tab("Other")
    app.panels.show_tab(0)
    settle(app)
    i = ids(app)
    grip = app.panels.panes[i["IQ"]].pane.lbl_grip
    nb = app.view.panel.tabs
    x = next(x for x in range(nb.winfo_width()) if nb.index(f"@{x},8") == 1) + 10 # on the label of tab "Other"
    pos = dict(rootx=nb.winfo_rootx() + x, rooty=nb.winfo_rooty() + 8)
    grip.event_generate("<ButtonPress-1>", x=3, y=3, rootx=grip.winfo_rootx() + 3, rooty=grip.winfo_rooty() + 3)
    grip.event_generate("<B1-Motion>", x=3, y=3, **pos)
    grip.event_generate("<ButtonRelease-1>", x=3, y=3, **pos)
    settle(app)
    assert layout(app) == "PSD" and app.plots.tab_of(i["IQ"]) == 1

def test_sashes_follow_and_set_the_split_sizes(app):
    add(app, "IQ")
    i = ids(app)
    drag(app, i["IQ"], i["PSD"], "right")
    app.plots.resize(0, [], [3, 1])
    app.panels.rebuild()
    settle(app, 12)
    pw, path, _ = app.panels.splits[0]
    assert path == [] and pw.sashpos(0) == pytest.approx(0.75 * pw.winfo_width(), abs=3)   # placed from the sizes
    pw.sashpos(0, pw.winfo_width() // 4)
    pw.event_generate("<ButtonRelease-1>")              # released: the sizes follow
    assert app.plots.tabs[0].root.sizes == pytest.approx([0.25, 0.75], abs=0.02)

def test_markers_draw_on_psd_and_spectrogram_with_a_table(app):
    add(app, "Spectrogram")
    i = ids(app)
    app.set_plot(i["PSD"], "unit", "dBFS")
    app.add_marker(i["PSD"], "peak")
    app.add_marker(i["PSD"], "channel", freq="1k", bw="500")
    app.add_marker(i["Spectrogram"], "point", freq="1k")
    app.command("next"); app.command("next")
    psd, spg = (app.panels.panes[i[n]] for n in ("PSD", "Spectrogram"))
    for pane in (psd, spg):
        wait_for(app, lambda pane=pane: pane.keep.get("frame") is not None and not pane.dirty)
    assert "RBW" in psd.lbl_readout.cget("text")
    assert psd.tree is not None and psd.tree.winfo_ismapped() and len(psd.tree.get_children()) == 3 # M1, M2 and its PSD row
    assert psd.tree_rows == ["M1", "M2", "M2"]
    assert psd.plotter.ax(0).art("mk0").get_visible() and psd.plotter.ax(0).art("band0").get_visible()
    assert spg.plotter.ax(0).art("vl0").get_visible() and len(spg.tree.get_children()) == 1
    # removing markers hides their artists and the table
    app.del_marker(i["PSD"], "M1"); app.del_marker(i["PSD"], "M2")
    app.command("next")
    wait_for(app, lambda: not psd.dirty and not psd.plotter.ax(0).art("mk0").get_visible() and not psd.tree.winfo_ismapped())
    with pytest.raises(ValueError):
        app.add_marker(i["PSD"], "nope")

def _mouse(pane, kind, f, level=None, button=1):
    """A matplotlib mouse event at frequency f (and level, default mid axis) of the pane's first axis"""
    from matplotlib.backend_bases import MouseEvent
    ax = pane.plotter.ax(0).ax
    y = level if level is not None else sum(ax.get_ylim()) / 2
    x, py = ax.transData.transform((f, y))
    ev = MouseEvent(kind, ax.figure.canvas, x, py, button=button)
    ax.figure.canvas.callbacks.process(kind, ev)

def _gesture(app, pane, f0, f1, level=None):
    _mouse(pane, "button_press_event", f0, level)
    _mouse(pane, "motion_notify_event", (f0 + f1) / 2, level)
    _mouse(pane, "motion_notify_event", f1, level)
    _mouse(pane, "button_release_event", f1, level)
    app.command("next")
    wait_for(app, lambda: pane.drag is None and not pane.dirty)

def test_markers_are_drawn_moved_and_resized_with_the_mouse(app):
    pid = ids(app)["PSD"]
    pane = app.panels.panes[pid]
    app.command("next")
    wait_for(app, lambda: pane.keep.get("frame") is not None and not pane.dirty)
    markers = app.plots.get(pid).markers
    # a drag over empty space draws a channel from the dragged span
    _gesture(app, pane, -3000, -1000)
    (mid, item), = markers.items.items()
    assert item["kind"] == "channel"
    assert abs(float(item["params"]["freq"]) + 2000) < 100 and abs(float(item["params"]["bw"]) - 2000) < 100
    band = pane.keep["frame"].axes[0].bands[0]
    # its right edge widens it, its body moves it
    _gesture(app, pane, band.hi, band.hi + 1000)
    assert abs(float(markers.items[mid]["params"]["bw"]) - 3000) < 100
    _gesture(app, pane, -2000, 0)
    assert abs(float(markers.items[mid]["params"]["freq"]) - 500) < 100
    # a drag of a few pixels draws nothing, a click with the point tool adds a point
    n = len(markers)
    _gesture(app, pane, 3000, 3001)
    assert len(markers) == n
    pane.keep["tool"] = "point"
    _gesture(app, pane, 3000, 3000)
    assert [it["kind"] for it in markers.items.values()] == ["channel", "point"]
    # the point marker moves along frequency
    pt = list(markers.items)[-1]
    m = next(m for m in pane.keep["frame"].axes[0].markers if m.owner == pt)
    lo, hi = sorted(pane.plotter.ax(0).ax.get_ylim())
    _gesture(app, pane, m.x, 4000, level=min(max(m.y, lo + 0.5), hi)) # off the range it is drawn on the edge
    assert abs(float(markers.items[pt]["params"]["freq"]) - 4000) < 100
    # nothing to draw with "off"
    pane.keep["tool"] = "off"
    _gesture(app, pane, -4500, -4000)
    assert len(markers) == 2

def test_the_scope_trigger_level_is_dragged_along_y(app):
    add(app, "Scope")
    pid = ids(app)["Scope"]
    pane = app.panels.panes[pid]
    app.command("next")
    wait_for(app, lambda: pane.keep.get("frame") is not None and not pane.dirty and pane.plotter is not None)
    ax = pane.keep["frame"].axes[0]
    assert ax.xfmt == "time" and any(m.kind == "hline" for m in ax.markers)
    t = (ax.xmin + ax.xmax) / 2
    _mouse(pane, "motion_notify_event", t, 0.0)
    assert str(pane.canvas_widget.cget("cursor")) == "sb_v_double_arrow"
    assert "t " in pane.plotter.ax(0).art("hov_t").get_text() and "s\n" in pane.plotter.ax(0).art("hov_t").get_text()
    _mouse(pane, "button_press_event", t, 0.0)
    _mouse(pane, "motion_notify_event", t, 0.25)
    _mouse(pane, "motion_notify_event", t, 0.5)
    _mouse(pane, "button_release_event", t, 0.5)
    assert app.plots.get(pid).trig_level == pytest.approx(0.5, abs=0.03)
    assert app.panels.selected == pid                                  # a press on a plot selects it
    assert float(app.panels.inspector.vars["trig_level"].get()) == pytest.approx(0.5, abs=0.03) # the inspector follows
    app.command("next")
    wait_for(app, lambda: pane.drag is None and not pane.dirty)

def test_clicking_a_found_signal_selects_it(app):
    from pyspecan.plots.settings import HAVE_RPPS
    if not HAVE_RPPS:
        pytest.skip("needs rpps (pyspecan[dsp])")
    pid = ids(app)["PSD"]
    pane = app.panels.panes[pid]
    app.add_marker(pid, "signals")
    app.command("next")
    wait_for(app, lambda: pane.keep.get("frame") is not None and not pane.dirty
             and any(b.edit and not b.owner for b in pane.keep["frame"].axes[0].bands))
    box = next(b for b in pane.keep["frame"].axes[0].bands if b.edit and not b.owner)
    centre = (box.lo + box.hi) / 2
    ax = pane.keep["frame"].axes[0] # the part of the box on screen (a noiseless capture's floor keeps the tone over the top)
    level = (max(box.ylo, ax.ymin) + min(box.yhi, ax.ymax)) / 2
    _mouse(pane, "button_press_event", centre, level)
    _mouse(pane, "button_release_event", centre, level) # a click: nothing moved
    assert abs(float(app.plots.globals["dsp_freq"]) - centre) < 1.0
    assert app.global_vars["dsp_freq"].get() == app.plots.globals["dsp_freq"] # the sidebar follows
    app.command("next")
    wait_for(app, lambda: pane.drag is None and not pane.dirty)

def test_hover_readout_follows_the_pointer(app):
    pid = ids(app)["PSD"]
    pane = app.panels.panes[pid]
    app.command("next")
    wait_for(app, lambda: pane.keep.get("frame") is not None and not pane.dirty)
    _mouse(pane, "motion_notify_event", 1000)
    text = pane.plotter.ax(0).art("hov_t")
    first = text.get_text().split("\n")[0] # "f 998.4 Hz": the pointer's frequency, to within a pixel or two
    value, unit = first.split()[1:3]
    hz = float(value) * {"Hz": 1, "kHz": 1e3}[unit]
    assert text.get_visible() and abs(hz - 1000) < 30 and "trace" in text.get_text(), text.get_text()
    assert str(pane.canvas_widget.cget("cursor")) == "crosshair"
    from matplotlib.backend_bases import LocationEvent
    canvas = pane.plotter.ax(0).ax.figure.canvas
    canvas.callbacks.process("figure_leave_event", LocationEvent("figure_leave_event", canvas, 0, 0))
    assert not text.get_visible()

def _find(widget, cls):
    """Every descendant widget of a class, depth first"""
    out = []
    for child in widget.winfo_children():
        if isinstance(child, cls):
            out.append(child)
        out += _find(child, cls)
    return out

def test_settings_sections_link_and_globals(app):
    from tkinter import ttk
    psd = ids(app)["PSD"]
    spg = app.panels.add("Spectrogram")                  # selected as it is added
    settle(app)
    insp = app.panels.inspector
    assert insp.pid == spg
    sections = [b.cget("text") for b in _find(insp.view.body, ttk.Button)]
    assert "▾ Level" in sections and "▾ Processing" in sections and "▸ Expert" not in sections # spectrogram has none
    picker = next(c for c in _find(insp.view.body, ttk.Combobox) if "none" in c.cget("values"))
    picker.set(next(v for v in picker.cget("values") if v.startswith(psd)))
    picker.event_generate("<<ComboboxSelected>>")
    settle(app)
    assert app.plots.get(psd).link is app.plots.get(spg).link is not None
    insp.vars["ref_level"].set("-25")                    # the inspector was rebuilt
    insp.commit("ref_level")
    app.panels.select(psd)
    assert app.plots.get(psd).ref_level == -25 and insp.vars["ref_level"].get() == "-25.0"
    app.global_vars["cal_db"].set("4")
    app.apply_setting("cal_db", "4")
    assert app.plots.get(psd).cal_db == 4 == app.plots.get(spg).cal_db

def test_leaving_an_edited_field_applies_it(app):
    psd = ids(app)["PSD"]
    app.panels.select(psd)
    insp = app.panels.inspector
    insp.vars["vbw"].set("7")
    insp.commit_if_changed("vbw")                  # what <FocusOut> runs
    assert app.plots.get(psd).vbw == 7
    app.view.cl_var_cf.set("1000")
    app.view.cl_ent_cf.event_generate("<FocusOut>")
    assert app.model.get_cf() == 1000
    app.view.cl_ent_fs.event_generate("<FocusOut>") # left unchanged: nothing applied, nothing reset
    assert app.model.get_cf() == 1000

def test_the_marker_table_deletes_with_the_delete_key(app):
    psd = ids(app)["PSD"]
    mid = app.add_marker(psd, "peak")
    app.command("next")
    pane = app.panels.panes[psd]
    wait_for(app, lambda: pane.tree is not None and pane.tree.winfo_ismapped())
    pane.tree.selection_set("0")
    pane.tree.focus_force()                          # keys go to the focused widget, as after a click on a row
    settle(app)
    pane.tree.event_generate("<Delete>", when="now")
    assert mid not in app.plots.get(psd).markers.items

def test_save_and_load_layout_buttons(app, tmp_path, monkeypatch):
    from pyspecan.utils import dialog
    app.panels.add("Spectrogram")
    path = tmp_path / "saved.json"
    monkeypatch.setattr(dialog, "save_file", lambda *a, **k: path)
    app.view.tb_btn_layout_save.invoke()
    assert '"Spectrogram"' in path.read_text()

    path.write_text('{"rows": [[{"type": "Scope"}, {"type": "PSD", "settings": {"vbw": 2}}]]}')
    monkeypatch.setattr(dialog, "get_file", lambda *a, **k: path)
    app.view.tb_btn_layout_load.invoke()
    settle(app)
    assert layout(app) == "Scope | PSD" and set(app.panels.panes) == set(app.plots.plots) # a file of pyspecan 0.7
    assert app.plots.get(ids(app)["PSD"]).vbw == 2.0

    path.write_text('{"rows": [[{"type": "PSD", "settings": {"vbw": -1}}]]}')
    app.view.tb_btn_layout_load.invoke()
    settle(app)
    assert layout(app) == "Scope | PSD" # a bad file changes nothing, the toolbar says why
    assert "not loaded" in app.view.tb_lbl_msg.cget("text")

def test_ctrl_c_quits(app):
    import signal
    signal.raise_signal(signal.SIGINT) # the handler only schedules the quit on tk's loop. Not os.kill: on Windows that terminates the process
    end = time.monotonic() + 20
    while app.running and time.monotonic() < end:
        try:
            app.view.root.update()
        except tk.TclError: # destroyed by the quit
            break
        time.sleep(0.01)
    assert not app.running

def test_export_writes_files(app, tmp_path):
    pid = ids(app)["PSD"]
    pane = app.panels.panes[pid]
    app.command("next")
    wait_for(app, lambda: pane.keep.get("frame") is not None and not pane.dirty)
    pane.export("csv", str(tmp_path / "psd.csv"))
    pane.export("png", str(tmp_path / "psd.png"))
    assert (tmp_path / "psd.csv").read_text().startswith("axis,label,trace,x,y")
    assert (tmp_path / "psd.png").read_bytes()[:4] == b"\x89PNG"
    pane.export("table", str(tmp_path / "t.csv")) # no markers: says so, writes nothing
    assert not (tmp_path / "t.csv").exists()

def test_a_tcp_iq_stream_shows_its_sender_and_the_rate_it_arrives_at():
    import socket
    import threading
    srv = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()
    def send(): # paced at 200 kS/s, declared as 1 MS/s
        conn, _ = srv.accept()
        with conn:
            chunk, t0 = (0.5 * np.ones(2000)).astype(np.complex64).tobytes(), time.monotonic()
            for k in range(10**6):
                if stop.is_set():
                    break
                time.sleep(max(0.0, t0 + k * 0.01 - time.monotonic()))
                conn.sendall(chunk)
    threading.Thread(target=send, daemon=True).start()
    kw = dict(tcp_host="127.0.0.1", tcp_port=srv.getsockname()[1], Fs="1M", nfft=256)
    model = GetModel(Sink.TCPIQ)(**kw)
    try:
        view = GetView(View.tkGUI, Sink.TCPIQ)(**kw)
    except tk.TclError:
        stop.set()
        model.sink.close()
        pytest.skip("no display")
    ctrl = GetController(View.tkGUI, Sink.TCPIQ)(model, view, **kw)
    try:
        v = view.sink
        settle(ctrl)
        assert str(v.cl_btn_measured.cget("state")) == "disabled" # nothing measured yet
        end = time.monotonic() + 20
        while time.monotonic() < end and not model.sink.measured_rate():
            model.sink.next(1000)
            ctrl.view.root.update()
        for _ in range(20): # a few more windows, then the panel follows the status
            model.sink.next(1000)
        ctrl.draw_tb()
        assert "arriving at 19" in v.cl_lbl_stream.cget("text") or "arriving at 20" in v.cl_lbl_stream.cget("text")
        assert "not the 1.000 MS/s declared" in v.cl_lbl_stream.cget("text")
        v.cl_btn_measured.invoke()
        assert model.get_fs() == pytest.approx(200e3, rel=0.05)
    finally:
        stop.set()
        ctrl.quit()
        srv.close()

def _scale_mouse(pane, kind, level, dblclick=False):
    """A matplotlib mouse event at `level` on the level scale beside the pane's first axis"""
    from matplotlib.backend_bases import MouseEvent
    ax = pane.plotter.ax(("scale", 0)).ax
    x, py = ax.transData.transform((0.5, level))
    ax.figure.canvas.callbacks.process(kind, MouseEvent(kind, ax.figure.canvas, x, py, button=1, dblclick=dblclick))

def test_spectrogram_level_scale_drags_the_color_range(app):
    add(app, "Spectrogram")
    sid = ids(app)["Spectrogram"]
    app.command("next"); app.command("next")
    pane = app.panels.panes[sid]
    wait_for(app, lambda: pane.keep.get("frame") is not None and not pane.dirty)
    assert pane.plotter.has_ax(("scale", 0)) and pane.plotter.ax(("scale", 0)).art("hist") is not None
    lv = pane.keep["frame"].axes[0].levels
    _scale_mouse(pane, "button_press_event", lv.hi)
    _scale_mouse(pane, "motion_notify_event", lv.hi - 15)
    _scale_mouse(pane, "button_release_event", lv.hi - 15)
    assert float(app.plots.get(sid).color_max) == pytest.approx(lv.hi - 15, abs=1.0)
    wait_for(app, lambda: not pane.dirty and pane.drag is None) # the pane drew the new range before the next click is aimed
    pane.plotter.ax(("scale", 0)).ax.figure.canvas.draw()
    lo, hi = pane.plotter.ax(("scale", 0)).ax.get_ylim() # the scale was redrawn for the new range: click where it is now, not where it was
    _scale_mouse(pane, "button_press_event", (lo + hi) / 2, dblclick=True) # both back to auto
    assert app.plots.get(sid).color_max == "auto" and app.plots.get(sid).color_min == "auto"

def test_the_toolbar_has_presets_auto_tune_and_setup(app, tmp_path, monkeypatch):
    monkeypatch.setenv("PYSPECAN_PRESETS", str(tmp_path / "presets"))
    settle(app)
    app.save_preset("mine")
    app.fill_presets()
    labels = [app.view.tb_menu_presets.entrycget(i, "label") for i in range(app.view.tb_menu_presets.index("end") + 1)
              if app.view.tb_menu_presets.type(i) == "command"]
    assert "Recall mine" in labels and "Delete mine" in labels and labels[0].startswith("Preset")
    app.view.tb_btn_autotune.invoke()
    app.view.tb_btn_setup.invoke()
    settle(app)
    tops = [w for w in app.view.root.winfo_children() if isinstance(w, tk.Toplevel)]
    assert tops and tops[-1].title() == "Setup"
    tops[-1].destroy()

def test_the_gain_entries_follow_the_gain_mode():
    kw = dict(device="sim", nfft=256)
    model = GetModel(Sink.LIVE)(**kw)
    try:
        view = GetView(View.tkGUI, Sink.LIVE)(**kw)
    except tk.TclError:
        pytest.skip("no display")
    ctrl = GetController(View.tkGUI, Sink.LIVE)(model, view, **kw)
    try:
        ctrl.set_radio("gain_mode", "manual")
        ctrl.sink_ui.draw_cl()
        sv = ctrl.view.sink
        assert str(sv.cl_ent_rx.cget("state")) == "normal"
        ctrl.set_radio("gain_mode", "track")
        ctrl.sink_ui.draw_cl()
        assert str(sv.cl_ent_rx.cget("state")) == "disabled"
        assert all(str(e.cget("state")) == "disabled" for e in sv.cl_stage_ents.values())
    finally:
        ctrl.quit()

def test_an_axis_too_narrow_for_both_end_labels_labels_the_middle():
    from matplotlib.figure import Figure

    from pyspecan.controller.tkGUI.axes import AxesMixin
    axis = Figure().add_subplot().xaxis
    AxesMixin._div_ticks(axis, 0.0, 10.0, 400, 72)
    assert list(axis.get_majorticklocs()) == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0]
    AxesMixin._div_ticks(axis, 0.0, 10.0, 50, 72)
    assert list(axis.get_majorticklocs()) == [5.0]

def test_moving_the_pointer_draws_only_the_crosshair_again(app, monkeypatch):
    app.command("next"); app.command("next")
    pid = ids(app)["PSD"]
    pane = app.panels.panes[pid]
    wait_for(app, lambda: pane.keep.get("frame") is not None and not pane.dirty)
    drawn = []
    monkeypatch.setattr(type(pane), "_draw_axis", lambda self, i, ax: drawn.append(i))
    box = pane.plotter.ax(0).ax.get_window_extent()
    pane.hover = (0, (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
    pane._move_hover()
    assert not drawn and pane.plotter.ax(0).art("hov_t").get_visible()

def test_a_narrow_image_gives_up_its_title_and_level_scale(app):
    add(app, "Spectrogram")
    app.command("next"); app.command("next")
    pane = app.panels.panes[ids(app)["Spectrogram"]]
    wait_for(app, lambda: pane.keep.get("frame") is not None and not pane.dirty)
    fig, scale = pane.plotter.fig, pane.plotter.ax(("scale", 0)).ax
    for width, wide in ((150, False), (500, True)):
        fig.set_size_inches(width / fig.dpi, 5)
        pane._on_resize()
        assert scale.get_visible() == wide and pane.plotter.ax(0).ax.yaxis.label.get_visible() == wide


def test_a_preset_that_changes_the_plots_and_a_radio_closed_keep_the_window_drawing(app):
    ctrl = app[0] if isinstance(app, tuple) else app
    ctrl.recall_preset("Spectrum and waterfall")
    ctrl._poll()
    assert set(ctrl.panels.panes) == set(ctrl.plots.visible())
    pid = ctrl.add_plot("Zero Span")
    ctrl.panels.selected = pid
    ctrl.draw_measurement()
    assert "RBW" in ctrl.view.lbl_meas.cget("text")
