"""The web view in a real browser: the add dropdown, drag & drop docking, split sizes, view tabs, the ⋯ menu and the
inspector. Skipped without playwright + a chromium."""
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from conftest import with_band

sync_api = pytest.importorskip("playwright.sync_api")
httpx = pytest.importorskip("httpx")
pytest.importorskip("fastapi")

ROOT = Path(__file__).resolve().parent.parent

def _browser(p):
    for exe in (None, shutil.which("chromium"), shutil.which("chromium-browser"), shutil.which("google-chrome")):
        try:
            return p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()
        except Exception:
            continue
    pytest.skip("no chromium available")

def _serve(args, env, log):
    """A web server on a free port, waited for until it answers. One that dies or stays silent (seen on a Windows runner) is
    started once more on another port; then the test fails with what it printed"""
    for _ in range(2):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with log.open("a") as out: # a file, not a pipe: an unread pipe fills and blocks the server
            proc = subprocess.Popen([sys.executable, "-m", "pyspecan", "-v", "web", "-p", str(port), *args], env=env, stdout=out, stderr=out)
        until = time.monotonic() + 60
        while proc.poll() is None and time.monotonic() < until:
            try:
                httpx.get(f"http://127.0.0.1:{port}/api/status")
                return proc, port
            except Exception:
                time.sleep(0.1)
        proc.kill()
        proc.wait(timeout=5)
    pytest.fail(f"the server did not start:\n{log.read_text(errors='replace')[-3000:]}")

# one xdist worker runs this file, in order: the tests share a page, and many go on from what an earlier one left on it
pytestmark = pytest.mark.xdist_group("web_browser")

@pytest.fixture(scope="module")
def page(tmp_path_factory):
    capture = tmp_path_factory.mktemp("data") / "capture.cf32"
    t = np.arange(250_000) / 250_000
    with_band(np.exp(2j*np.pi*20_000*t) + 0.1*np.random.default_rng(0).standard_normal(t.size), 250_000, 20_000, 10_000).astype(np.complex64).tofile(capture)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYSPECAN_PRESETS=str(tmp_path_factory.mktemp("presets")))
    proc, port = _serve(["-f", str(capture), "-F", "cf32", "-fs", "250k", "-n", "512"], env, tmp_path_factory.mktemp("log") / "server.txt")
    try:
        with sync_api.sync_playwright() as p:
            browser = _browser(p)
            pg = browser.new_page(viewport={"width": 1500, "height": 900})
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(f"http://127.0.0.1:{port}/")
            pg.wait_for_selector(".plot")
            yield pg
            assert not errors, errors
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=5)

def layout(page):
    """The shown tab as drawn, on one line: side by side joined by " | ", stacked by " / ", nested splits in parentheses"""
    return page.evaluate("""() => {
        const out = (e) => e.classList.contains('plot') ? e.querySelector('.plot-name').textContent
            : [...e.children].filter((c) => !c.classList.contains('gutter'))
                .map((c) => c.classList.contains('split') ? `(${out(c)})` : out(c)).join(e.classList.contains('h') ? ' | ' : ' / ');
        const root = document.querySelector('#panels .tree-root');
        return root && !root.classList.contains('empty-tab') ? out(root) : ''; }""")

def outline(node):
    """A saved layout's tree, as `layout` gives it"""
    if "split" not in node:
        return node["type"]
    sep = " | " if node["split"] == "h" else " / "
    return sep.join(f"({outline(c)})" if "split" in c else outline(c) for c in node["children"])

def plot(page, name):
    return page.locator(".plot", has=page.locator(f".plot-header b:text-is('{name}')"))

def select(page, name):
    """Click a plot's name: the inspector shows it"""
    plot(page, name).locator(".plot-name").click()
    page.wait_for_function("(n) => selected && state.plots[selected].name === n && document.querySelector('#inspector .insp-head b').textContent === n", arg=name)

def menu(page, name, item):
    """Pick `item` of a plot's ⋯ menu"""
    plot(page, name).locator("[id^=menu-]").click()
    page.locator(f"#popup-menu .menu-item:text-is('{item}')").click()

def stop(page):
    if page.locator("#btn-stop").is_enabled():
        page.click("#btn-stop") # earlier tests may leave it playing, or at the end of the file

AT = {"left": (.1, .5), "right": (.9, .5), "above": (.5, .1), "below": (.5, .9)}

def drop(page, src, dst, where):
    box = plot(page, dst).bounding_box()
    plot(page, src).locator(".plot-header .grip").drag_to(plot(page, dst), target_position={"x": AT[where][0]*box["width"], "y": AT[where][1]*box["height"]})
    page.wait_for_timeout(400)

def add_plot(page, name):
    """Add a plot from the "+ Add plot" menu, like a user: open it, click the plot"""
    page.click("#btn-add-plot")
    page.locator(f".add-menu-item[data-name='{name}']").click()

def test_add_menu_groups_and_describes_the_plots(page):
    page.click("#btn-add-plot")
    assert page.locator("#add-menu").is_visible()
    cats = page.eval_on_selector_all(".add-menu-cat", "c => c.map(x => x.textContent)")
    order = page.evaluate("state.categories")
    assert cats[:5] == ["Spectrum", "Time-frequency", "Time domain", "Measurements", "Analog demodulation"] # grouped, in order
    assert cats == [c for c in order if c in cats]
    group = lambda c: page.evaluate("(c) => [...document.querySelectorAll('.add-menu-group')].find(g => g.firstChild.textContent === c)"
                                    ".querySelectorAll('.add-menu-item').length", c)
    assert group("Spectrum") == 6 and group("Time-frequency") == 12
    page.locator(".add-menu-item[data-name='Persistence']").hover()
    card = page.inner_text("#add-menu-info")
    assert card.startswith("Persistence") and "Data" in card and "Shows" in card and "Use" in card and "Cost" in card
    assert "medium, about 6x a PSD" in card
    assert page.get_attribute(".add-menu-item[data-name='PSD']", "title") is None # the card says it, no tooltip over it
    page.keyboard.press("Escape")
    assert not page.locator("#add-menu").is_visible()
    title = page.get_attribute(".plot-header .plot-name", "title") # the plot's name in its header says the same
    assert title.startswith("PSD (Spectrum)") and "Use:" in title

def test_add_dropdown_then_drag_and_drop(page):
    for name in ("Spectrogram", "IQ", "Persistence"):
        add_plot(page, name)
        page.wait_for_function(f"[...document.querySelectorAll('.plot-header b')].some(b => b.textContent === '{name}')")
    assert layout(page) == "PSD / Spectrogram / IQ / Persistence"
    assert not page.locator("#add-menu").is_visible() # a pick closes the menu

    drop(page, "IQ", "PSD", "right")
    assert layout(page) == "(PSD | IQ) / Spectrogram / Persistence"
    drop(page, "Persistence", "Spectrogram", "left")
    assert layout(page) == "(PSD | IQ) / (Persistence | Spectrogram)"
    drop(page, "Spectrogram", "PSD", "above")
    assert layout(page) == "((Spectrogram / PSD) | IQ) / Persistence"   # IQ is as tall as the two beside it
    drop(page, "Spectrogram", "IQ", "below")
    assert layout(page) == "(PSD | (IQ / Spectrogram)) / Persistence"
    drop(page, "Spectrogram", "Spectrogram", "left")     # onto itself
    assert layout(page) == "(PSD | (IQ / Spectrogram)) / Persistence"

def test_gutters_resize_and_the_sizes_stay(page):
    split = page.locator("#panels .split.h").first          # PSD beside IQ over spectrogram
    gutter = split.locator(":scope > .gutter").first
    psd = plot(page, "PSD").bounding_box()
    g = gutter.bounding_box()
    page.mouse.move(g["x"] + 2, g["y"] + g["height"] / 2)
    page.mouse.down()
    page.mouse.move(g["x"] - psd["width"] / 2, g["y"] + g["height"] / 2, steps=6)
    page.mouse.up()
    page.wait_for_function("Math.abs(state.tabs[state.active].root.children[0].sizes[0] - 0.25) < 0.05")
    assert plot(page, "PSD").bounding_box()["width"] == pytest.approx(psd["width"] / 2, rel=0.1)
    gutter.dblclick()                                         # back to equal shares
    page.wait_for_function("Math.abs(state.tabs[state.active].root.children[0].sizes[0] - 0.5) < 0.01")
    assert plot(page, "PSD").bounding_box()["width"] == pytest.approx(psd["width"], rel=0.05)

def test_view_tabs_switch_rename_and_hold_their_plots(page):
    stop(page)
    tabs = lambda: page.eval_on_selector_all("#tabbar .tab .tab-name", "e => e.map((x) => x.textContent)")
    assert tabs() == ["Main"]
    page.click("#btn-tab-add")
    page.wait_for_function("state.tabs.length === 2 && state.active === 1")
    assert tabs() == ["Main", "Tab 2"] and layout(page) == "" and page.locator(".empty-tab").is_visible()
    page.locator("#tabbar .tab").nth(1).dblclick()           # rename in place
    page.locator(".tab-rename").fill("Time")
    page.locator(".tab-rename").press("Enter")
    page.wait_for_function("state.tabs[1].name === 'Time'")
    add_plot(page, "Scope")                                    # into the shown tab
    page.wait_for_function("state.tabs[1].root !== null")
    assert layout(page) == "Scope"
    page.click("#btn-next")
    page.wait_for_function("Object.keys(runtime).some((id) => state.plots[id].name === 'Scope' && runtime[id].frame)")
    page.locator("#tabbar .tab").nth(0).click()
    page.wait_for_function("state.active === 0")
    assert layout(page) == "(PSD | (IQ / Spectrogram)) / Persistence"
    sid = page.evaluate("Object.keys(state.plots).find((k) => state.plots[k].name === 'Scope')")
    frames = page.evaluate("(id) => runtime[id].frame.ptime", sid)
    page.click("#btn-next")
    page.wait_for_timeout(400)
    assert page.evaluate("(id) => runtime[id].frame.ptime", sid) == frames  # a hidden tab's plots don't run

    # a plot dragged onto a tab moves there, the ⋯ menu moves it back
    plot(page, "IQ").locator(".plot-header .grip").drag_to(page.locator("#tabbar .tab").nth(1))
    page.wait_for_function("typeof state.tabs[1].root === 'object' && state.tabs[1].root !== null")
    assert layout(page) == "(PSD | Spectrogram) / Persistence"
    page.locator("#tabbar .tab").nth(1).click()
    page.wait_for_function("state.active === 1")
    assert layout(page) == "Scope / IQ"
    menu(page, "IQ", "Main")
    page.wait_for_function("typeof state.tabs[1].root === 'string'")

    # removing a tab with plots asks first
    page.locator("#tabbar .tab").nth(1).locator(".tab-close").click()
    confirm = page.locator("#tabbar .tab-confirm")
    assert confirm.inner_text() == "Remove 1 plot?"
    confirm.click()
    page.wait_for_function("state.tabs.length === 1 && state.active === 0")
    assert not any(p["name"] == "Scope" for p in page.evaluate("Object.values(state.plots)"))
    assert layout(page) == "(PSD | Spectrogram) / Persistence / IQ"
    drop(page, "IQ", "Spectrogram", "below")
    assert layout(page) == "(PSD | (Spectrogram / IQ)) / Persistence"

def test_maximize_fills_the_tab(page):
    plot(page, "Persistence").locator("button[title^='fill the tab']").click()
    assert layout(page) == "Persistence" and page.locator(".plot").count() == 1
    plot(page, "Persistence").locator("button[title^='fill the tab']").click()
    assert layout(page) == "(PSD | (Spectrogram / IQ)) / Persistence"

def test_new_row_strip_and_indicators(page):
    assert not page.locator(".drop-tail").is_visible()
    box = plot(page, "PSD").locator(".plot-header").bounding_box()
    page.mouse.move(box["x"] + 60, box["y"] + 8)
    page.mouse.down()
    page.mouse.move(box["x"] + 80, box["y"] + 60, steps=4)
    page.wait_for_timeout(200)
    assert page.locator(".drop-tail").is_visible()
    target = plot(page, "Persistence").bounding_box()    # measured now, the strip shifted the layout
    x, y = target["x"] + target["width"]*.85, target["y"] + target["height"]/2
    page.mouse.move(x, y, steps=6); page.mouse.move(x + 1, y); page.wait_for_timeout(250)
    assert page.locator(".plot.drop-right").count() == 1
    strip = page.locator(".drop-tail").bounding_box()
    x, y = strip["x"] + strip["width"]/2, strip["y"] + strip["height"]/2
    page.mouse.move(x, y, steps=6); page.mouse.move(x + 1, y); page.wait_for_timeout(250)
    assert page.locator(".drop-tail.drop-end").count() == 1
    page.mouse.up()
    page.wait_for_timeout(400)
    assert layout(page) == "Spectrogram / IQ / Persistence / PSD"
    assert page.locator("[class*='drop-']:not(.drop-tail)").count() == 0 and not page.locator(".drop-tail").is_visible()

def test_header_buttons_and_the_more_menu(page):
    header = plot(page, "IQ").locator(".plot-header")
    header.locator("[id^=pause-]").click()
    page.wait_for_timeout(300)
    assert header.locator("[id^=pause-]").inner_text() == "▶" and plot(page, "IQ").evaluate("e => e.classList.contains('paused')")
    plot(page, "IQ").locator("[id^=menu-]").click()
    items = page.eval_on_selector_all("#popup-menu .menu-item", "e => e.map((x) => x.textContent)")
    assert items[0] == "Settings…" and "Traces (CSV)" in items and "New tab" in items and items[-1] == "Remove"
    page.keyboard.press("Escape")
    assert page.locator("#popup-menu").is_hidden()
    menu(page, "IQ", "Remove")
    page.wait_for_timeout(300)
    assert layout(page) == "Spectrogram / Persistence / PSD"

def test_layout_changes_are_not_stuck_behind_a_backlog_of_frames(page):
    """Playing the heavy persistence plot used to delay every other message by seconds"""
    page.click("#btn-start")
    page.wait_for_timeout(600)
    page.evaluate("""() => { window.__t = {}; document.addEventListener('drop', () => { window.__t.drop = performance.now(); window.__t.done = null; }, true);
        new MutationObserver(() => { if (window.__t.drop && !window.__t.done) window.__t.done = performance.now(); }).observe(document.getElementById('panels'), {childList: true}); }""")
    drop(page, "PSD", "Spectrogram", "right")
    t = page.evaluate("window.__t")
    assert t["done"] - t["drop"] < 600, t
    assert layout(page) == "(Spectrogram | PSD) / Persistence"

def test_markers_menu_table_editor_and_spectrogram(page):
    stop(page)
    page.click("#btn-reset")
    add_plot(page, "IQ")
    page.wait_for_function("Object.values(state.plots).some((p) => p.name === 'IQ')")
    select(page, "IQ")
    assert page.locator("#inspector [id^=addmk-]").count() == 0 # not every plot has markers
    select(page, "PSD")
    psd, insp = plot(page, "PSD"), page.locator("#inspector")
    assert insp.locator(".marker-editor").is_hidden() and psd.locator(".mtable").is_hidden()
    insp.locator("[id^=addmk-]").select_option("peak")
    insp.locator("[id^=addmk-]").select_option("channel")
    page.click("#btn-next")
    page.wait_for_function("document.querySelector('.plot .mtable:not([hidden]) td')")
    insp.locator(".marker-editor .mk-row").nth(1).wait_for() # the second add may still be on its way
    assert insp.locator(".marker-editor .mk-row").count() == 2
    cells = psd.locator(".mtable td").all_inner_texts()
    assert "peak" in cells and "channel" in cells
    # edit the channel's frequency in its row: the table follows
    row = insp.locator(".mk-row").nth(1)
    row.locator("label:has-text('Freq') input").fill("20k")
    row.locator("label:has-text('Freq') input").press("Enter")
    page.click("#btn-next")
    page.wait_for_function("[...document.querySelectorAll('.mtable td')].some((t) => t.textContent.startsWith('20 kHz'))")
    # the same menu on a spectrogram: a vertical line over the image, drawn in the marker's color
    select(page, "Spectrogram")
    insp.locator("[id^=addmk-]").select_option("point")
    page.click("#btn-next")
    page.wait_for_function("document.querySelectorAll('.mtable:not([hidden])').length >= 2")
    # remove from the editor
    select(page, "PSD")
    insp.locator(".mk-row button[title='remove marker']").first.click()
    page.wait_for_function("document.querySelectorAll('#inspector .marker-editor .mk-row').length === 1")
    n = psd.locator("canvas").evaluate("""(c) => { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
        let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i] === 0x5c && d[i+1] === 0xb8 && d[i+2] === 0x5c) n++; return n; }""")
    assert n > 10 # GREEN: the channel's marker and band
    # or with the ✕ of its row in the table under the plot
    plot(page, "Spectrogram").locator(".mtable button[title^='remove marker']").first.click()
    page.wait_for_function("Object.values(state.plots).find((p) => p.name === 'Spectrogram').markers.length === 0")
    assert psd.locator(".mtable button[title^='remove marker']").count() == 1   # the PSD's channel left

def _psd_id(page):
    return page.evaluate("Object.keys(state.plots).find((k) => state.plots[k].name === 'PSD')")

def _markers(page, pid):
    return page.evaluate("(id) => state.plots[id].markers.map((m) => ({id: m.id, kind: m.kind, ...m.params}))", pid)

def _px(page, pid, hz, axis_y=0.5):
    """Page coordinates of frequency `hz` on the PSD canvas, `axis_y` of the way down the plot area"""
    return page.evaluate("""([id, hz, fy]) => { const rt = runtime[id], g = rt.geom[0], r = rt.canvas.getBoundingClientRect();
        return [r.left + g.x0 + (hz - g.xmin) / (g.xmax - g.xmin) * g.w, r.top + g.y0 + fy * g.h]; }""", [pid, hz, axis_y])

def _drag(page, a, b):
    page.mouse.move(*a); page.mouse.down(); page.mouse.move((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, steps=4); page.mouse.move(*b, steps=4); page.mouse.up()

def test_markers_are_drawn_moved_and_resized_with_the_mouse(page):
    stop(page)
    page.click("#btn-reset")
    page.click("#btn-next")
    pid = _psd_id(page)
    page.wait_for_function("(id) => runtime[id].frame && runtime[id].geom && runtime[id].geom[0]", arg=pid)
    for m in _markers(page, pid):  # start clean, earlier tests leave markers behind
        page.evaluate("([id, mid]) => plotOp('marker_del', {id, marker: mid})", [pid, m["id"]])
    page.wait_for_function("(id) => state.plots[id].markers.length === 0", arg=pid)
    select(page, "PSD")            # its draw tool is in the inspector
    assert page.evaluate("(id) => runtime[id].tool", pid) == "select"
    page.select_option(f"#tool-{pid}", "channel")

    # drag over a signal's left and right bounds: a channel marker appears there (20 kHz tone, 250 kHz span)
    _drag(page, _px(page, pid, 15_000), _px(page, pid, 25_000))
    page.wait_for_function("(id) => state.plots[id].markers.length === 1", arg=pid)
    m = _markers(page, pid)[0]
    assert m["kind"] == "channel" and abs(float(m["freq"]) - 20_000) < 1500 and abs(float(m["bw"]) - 10_000) < 2500, m
    page.wait_for_function("(id) => runtime[id].frame.axes[0].bands.some((b) => b.edit)", arg=pid)

    # resize: pull the right edge out to 35 kHz, the left edge stays
    band = page.evaluate("(id) => runtime[id].frame.axes[0].bands.find((b) => b.edit)", pid)
    _drag(page, _px(page, pid, band["hi"]), _px(page, pid, 35_000))
    page.wait_for_function("([id, bw]) => Math.abs(parseFloat(state.plots[id].markers[0].params.bw) - bw) > 3000", arg=[pid, float(m["bw"])])
    m2 = _markers(page, pid)[0]
    assert abs(float(m2["freq"]) + float(m2["bw"]) / 2 - 35_000) < 1500 and abs(float(m2["freq"]) - float(m2["bw"]) / 2 - band["lo"]) < 1500, (m2, band)

    # move: grab the body and drag it up in frequency, the width stays
    lo, hi = float(m2["freq"]) - float(m2["bw"]) / 2, float(m2["freq"]) + float(m2["bw"]) / 2
    _drag(page, _px(page, pid, (lo + hi) / 2), _px(page, pid, (lo + hi) / 2 + 40_000))
    page.wait_for_function("([id, f]) => Math.abs(parseFloat(state.plots[id].markers[0].params.freq) - f) > 20000", arg=[pid, float(m2["freq"])])
    m3 = _markers(page, pid)[0]
    assert abs(float(m3["freq"]) - float(m2["freq"]) - 40_000) < 2500 and abs(float(m3["bw"]) - float(m2["bw"])) < 1, (m3, m2)
    # the table follows (stopped: the edits redrew the block)
    page.wait_for_function("document.querySelector('.mtable td')")

    # a click with the point tool adds a point, which can then be dragged
    page.select_option(f"#tool-{pid}", "point")
    page.mouse.click(*_px(page, pid, -50_000, 0.3))
    page.wait_for_function("(id) => state.plots[id].markers.length === 2", arg=pid)
    pt = _markers(page, pid)[1]
    assert pt["kind"] == "point" and abs(float(pt["freq"]) + 50_000) < 2500, pt
    page.wait_for_function("(id) => runtime[id].frame.axes[0].markers.some((m) => m.edit === 'freq')", arg=pid)
    mark = page.evaluate("""(id) => { const rt = runtime[id], g = rt.geom[0], m = rt.frame.axes[0].markers.find((m) => m.edit === 'freq');
        const r = rt.canvas.getBoundingClientRect(), y = Math.min(Math.max(g.y0 + (1 - (m.y - g.ymin) / (g.ymax - g.ymin)) * g.h, g.y0 + 26), g.y0 + g.h);
        return [r.left + g.x0 + (m.x - g.xmin) / (g.xmax - g.xmin) * g.w, r.top + y - 7, m.x]; }""", pid)
    _drag(page, mark[:2], [mark[0] - 60, mark[1]])
    page.wait_for_function("([id, f]) => parseFloat(state.plots[id].markers[1].params.freq) < f - 5000", arg=[pid, float(pt["freq"])])
    assert len(_markers(page, pid)) == 2 # dragging a marker did not draw a new one

    # off: dragging over empty space draws nothing
    page.select_option(f"#tool-{pid}", "off")
    _drag(page, _px(page, pid, 80_000, 0.2), _px(page, pid, 100_000, 0.2))
    page.wait_for_timeout(500)
    assert len(_markers(page, pid)) == 2

def test_a_dragged_band_asks_what_to_do_with_it(page):
    stop(page)
    page.click("#btn-reset")
    page.click("#btn-next")
    pid = _psd_id(page)
    page.wait_for_function("(id) => runtime[id].frame && runtime[id].geom && runtime[id].geom[0]", arg=pid)
    for m in _markers(page, pid):
        page.evaluate("([id, mid]) => plotOp('marker_del', {id, marker: mid})", [pid, m["id"]])
    page.wait_for_function("(id) => state.plots[id].markers.length === 0", arg=pid)
    page.evaluate("(id) => { runtime[id].tool = 'select'; resetZoom(id); }", pid)
    menu = page.locator(".band-menu")

    _drag(page, _px(page, pid, 15_000), _px(page, pid, 25_000))
    menu.wait_for()
    assert _markers(page, pid) == [] # nothing is made until something is picked
    page.keyboard.press("Escape")
    menu.wait_for(state="detached")

    _drag(page, _px(page, pid, 15_000), _px(page, pid, 25_000))
    menu.locator("select").first.select_option("Channel power")
    page.wait_for_function("(id) => state.plots[id].markers.length === 1", arg=pid)
    m = _markers(page, pid)[0]
    assert m["kind"] == "channel" and abs(float(m["freq"]) - 20_000) < 1500 and abs(float(m["bw"]) - 10_000) < 2500, m
    page.evaluate("([id, mid]) => plotOp('marker_del', {id, marker: mid})", [pid, m["id"]])
    page.wait_for_function("(id) => state.plots[id].markers.length === 0", arg=pid)

    if page.evaluate("canSelect()"): # the selection is the DSP plots' (rpps)
        _drag(page, _px(page, pid, -80_000, 0.2), _px(page, pid, -60_000, 0.2))
        menu.get_by_role("button", name="Select", exact=True).click()
        page.wait_for_function("() => { const s = selection(); return s && Math.abs(s[0] + 80000) < 2500 && Math.abs(s[1] + 60000) < 2500; }")
        _drag(page, _px(page, pid, -80_000, 0.8), _px(page, pid, -60_000, 0.8))
        menu.get_by_role("button", name="Deselect").click()
        page.wait_for_function("() => selection() === null")

    _drag(page, _px(page, pid, 10_000, 0.2), _px(page, pid, 40_000, 0.2))
    menu.get_by_role("button", name="Zoom").click()
    page.wait_for_function("""(id) => { const [a, b] = (state.plots[id].settings.view || '0:0').split(':').map(Number);
        return Math.abs(a - 10000) < 2500 && Math.abs(b - 40000) < 2500; }""", arg=pid)
    page.evaluate("(id) => resetZoom(id)", pid)
    page.wait_for_function("(id) => state.plots[id].settings.view === ''", arg=pid)


def test_zoom_reaches_the_server_and_steps_back(page):
    stop(page)
    pid = _psd_id(page)
    select(page, "PSD")
    page.evaluate("(id) => { resetZoom(id); runtime[id].zoomBack = []; runtime[id].zoomAt = -1e9; }", pid)
    page.wait_for_function("(id) => state.plots[id].settings.view === '' && runtime[id].geom[0]", arg=pid)
    page.mouse.move(*_px(page, pid, 20_000))
    page.mouse.wheel(0, -600)
    page.wait_for_function("(id) => state.plots[id].settings.view !== ''", arg=pid)
    first = page.evaluate("(id) => runtime[id].zoom[0]", pid)
    page.wait_for_timeout(700) # another gesture, another step back
    page.mouse.wheel(0, -600)
    page.wait_for_function("([id, w]) => runtime[id].zoom[0][1] - runtime[id].zoom[0][0] < w * 0.6", arg=[pid, first[1] - first[0]])
    page.keyboard.press("Backspace")
    page.wait_for_function("([id, z]) => runtime[id].zoom[0] && Math.abs(runtime[id].zoom[0][0] - z[0]) < 1", arg=[pid, first])
    page.keyboard.press("0")
    page.wait_for_function("(id) => state.plots[id].settings.view === '' && !runtime[id].zoom[0]", arg=pid)

    a, b = _px(page, pid, 10_000, 0.2), _px(page, pid, 50_000, 0.7)
    page.keyboard.down("Alt")
    _drag(page, a, b)
    page.keyboard.up("Alt")
    page.wait_for_function("(id) => runtime[id].zoom[0] && runtime[id].yzoom[0]", arg=pid)
    page.evaluate("(id) => resetZoom(id)", pid)
    page.wait_for_function("(id) => !runtime[id].yzoom[0] && state.plots[id].settings.view === ''", arg=pid)


def test_hover_shows_frequency_and_level_under_the_cursor(page):
    stop(page)
    page.click("#btn-reset")
    page.click("#btn-next")
    pid = _psd_id(page)
    page.wait_for_function("(id) => runtime[id].geom && runtime[id].geom[0]", arg=pid)
    def readout_pixels():
        # the label box is in the top right of the plot area (where other readouts may already be drawn)
        return page.evaluate("""(id) => { const rt = runtime[id], g = rt.geom[0], c = rt.canvas, dpr = c.width / parseFloat(c.style.width);
            return Array.from(c.getContext('2d').getImageData(Math.round((g.x0 + g.w - 190) * dpr), Math.round(g.y0 * dpr), Math.round(190 * dpr), Math.round(60 * dpr)).data); }""", pid)
    def changed(a, b):
        return sum(1 for i in range(0, len(a), 4) if a[i:i + 3] != b[i:i + 3])
    page.mouse.move(5, 5) # away from the plot
    page.wait_for_timeout(300)
    base = readout_pixels() # whatever else is drawn in that corner
    page.mouse.move(*_px(page, pid, 20_000, 0.5))
    page.wait_for_timeout(300)
    assert page.evaluate("(id) => runtime[id].hover === true", pid)
    assert changed(readout_pixels(), base) > 100
    page.mouse.move(5, 5)
    page.wait_for_function("(id) => !runtime[id].hover", arg=pid)
    page.wait_for_timeout(200)
    assert readout_pixels() == base

def test_scope_trigger_level_is_dragged_along_y(page):
    stop(page)
    add_plot(page, "Scope")
    page.wait_for_function("Object.values(state.plots).some((p) => p.name === 'Scope')")
    sid = page.evaluate("Object.keys(state.plots).find((k) => state.plots[k].name === 'Scope')")
    page.click("#btn-next")
    page.wait_for_function("(id) => runtime[id].geom && runtime[id].geom[0] && runtime[id].frame.axes[0].markers.some((m) => m.kind === 'hline')", arg=sid)
    assert page.evaluate("(id) => runtime[id].frame.axes[0].xfmt", sid) == "time"
    def at(level):
        return page.evaluate("""([id, v]) => { const rt = runtime[id], g = rt.geom[0], r = rt.canvas.getBoundingClientRect();
            return [r.left + g.x0 + g.w * 0.6, r.top + g.y0 + (1 - (v - g.ymin) / (g.ymax - g.ymin)) * g.h]; }""", [sid, level])
    page.mouse.move(*at(0.0))
    assert page.evaluate("(id) => runtime[id].canvas.style.cursor", sid) == "ns-resize"
    level = page.evaluate("(id) => { const g = runtime[id].geom[0]; return g.ymin + (g.ymax - g.ymin) * 0.7; }", sid)
    _drag(page, at(0.0), at(level))
    page.wait_for_function("([id, v]) => Math.abs(state.plots[id].settings.trig_level - v) < 0.05 * Math.abs(v) + 0.01", arg=[sid, level])
    assert page.evaluate("selected") == sid                       # a press on a plot selects it
    page.wait_for_function("(id) => Math.abs(parseFloat(document.getElementById(`f-${id}-trig_level`).value) - state.plots[id].settings.trig_level) < 1e-6", arg=sid)
    menu(page, "Scope", "Remove")
    page.wait_for_function("!Object.values(state.plots).some((p) => p.name === 'Scope')")

def test_clicking_a_found_signal_selects_it_for_analysis(page):
    from pyspecan.plots.settings import HAVE_RPPS
    if not HAVE_RPPS:
        pytest.skip("needs rpps (pyspecan[dsp])")
    stop(page)
    pid = _psd_id(page)
    select(page, "PSD")
    for m in _markers(page, pid): # start clean
        page.evaluate("([id, mid]) => plotOp('marker_del', {id, marker: mid})", [pid, m["id"]])
    page.wait_for_function("(id) => state.plots[id].markers.length === 0", arg=pid)
    page.select_option(f"#addmk-{pid}", "signals")
    page.click("#btn-next")
    page.wait_for_function("(id) => runtime[id].frame.axes[0].bands.some((b) => b.edit && b.owner === '')", arg=pid)
    assert page.evaluate("state.globals.settings.dsp_freq") == ""
    xy = page.evaluate("""(id) => { const rt = runtime[id], g = rt.geom[0], r = rt.canvas.getBoundingClientRect();
        const b = rt.frame.axes[0].bands.find((b) => b.owner === '' && b.edit), f = (b.lo + b.hi) / 2, y = (b.ylo + b.yhi) / 2;
        return [r.left + g.x0 + (f - g.xmin) / (g.xmax - g.xmin) * g.w, r.top + g.y0 + (1 - (y - g.ymin) / (g.ymax - g.ymin)) * g.h, f]; }""", pid)
    # while one box is dragged, only that box moves (the found signals share owner and settings)
    page.mouse.move(*xy[:2]); page.mouse.down(); page.mouse.move(xy[0] + 30, xy[1], steps=3)
    moved = page.evaluate("""(id) => { const rt = runtime[id], ax0 = rt.frame.axes[0];
        const b = ax0.bands.find((b) => b.owner === '' && b.edit), w = b.hi - b.lo; // and another signal beside it
        const ax = {...ax0, bands: [...ax0.bands, {...b, lo: b.lo + 3 * w, hi: b.hi + 3 * w}]}, d = dragged(rt, ax, 0);
        return d.bands.map((x, j) => x.lo !== ax.bands[j].lo); }""", pid)
    assert moved.count(True) == 1 and not moved[-1], moved
    page.evaluate("(id) => { runtime[id].drag = null; }", pid) # let go without dropping it (the pointer is still down)
    page.mouse.up()
    page.mouse.click(*xy[:2])
    assert page.evaluate("(id) => runtime[id].drag", pid) is None # a click leaves no preview to follow the mouse
    page.wait_for_function("state.globals.settings.dsp_freq !== ''")
    assert abs(float(page.evaluate("state.globals.settings.dsp_freq")) - xy[2]) < 50.0 # the box's center (of this block or the next): a click picks it
    assert page.evaluate("[...document.querySelectorAll('#globals input')].some((e) => e.value !== '' && Math.abs(parseFloat(e.value) - %f) < 50)" % xy[2])
    page.evaluate("(id) => plotOp('marker_del', {id, marker: state.plots[id].markers[0].id})", pid)
    for key in ("dsp_freq", "dsp_bw"):
        page.evaluate(f"set('{key}', '')")

def test_settings_sections_links_and_globals(page):
    """The inspector groups the selected plot's settings in collapsible sections, linked plots share level settings and
    markers, cal is global"""
    stop(page)
    if plot(page, "Spectrogram").count() == 0:
        add_plot(page, "Spectrogram")
        page.wait_for_function("[...document.querySelectorAll('.plot-header b')].some(b => b.textContent === 'Spectrogram')")
    insp = page.locator("#inspector")
    page.click("#btn-inspector")                          # folds away, and back
    assert insp.is_hidden()
    menu(page, "PSD", "Settings…")                        # opens it on the plot
    assert insp.is_visible() and page.evaluate("state.plots[selected].name") == "PSD"
    sections = insp.locator("#inspector-body > details.section > summary").all_inner_texts()
    assert sections[:3] == ["Level", "Processing", "Trace"] and sections[-3:] == ["Markers", "Link", "Actions & export"], sections
    adv = insp.locator("details.section.advanced").first
    assert not adv.evaluate("d => d.open") and adv.locator("select").first.is_hidden() # advanced starts folded
    adv.locator("summary").click()
    assert adv.evaluate("d => d.open")

    # link the spectrogram to the PSD from its inspector
    pid = _psd_id(page)
    select(page, "Spectrogram")
    insp.locator("select.link-menu").select_option(pid)
    page.wait_for_function("Object.keys(state.links).length === 1")
    assert plot(page, "PSD").locator(".link-chip").inner_text().strip().startswith("🔗") and plot(page, "Spectrogram").locator(".link-chip").count() == 1
    select(page, "PSD")
    assert insp.locator("details.section.advanced").first.evaluate("d => d.open")   # stays open for this plot
    assert insp.locator(".control-group.linked").count() == 5
    ref = insp.locator("input[id$='-ref_level']")
    ref.fill("-33")
    ref.press("Enter")
    page.wait_for_function("Object.values(state.plots).filter((p) => p.link).every((p) => p.settings.ref_level === -33)")
    # a marker added on one linked plot shows on both
    before = len(_markers(page, pid))
    insp.locator("[id^=addmk-]").select_option("peak")
    page.wait_for_function("(n) => Object.values(state.plots).filter((p) => p.link).every((p) => p.markers.length === n)", arg=before + 1)
    assert page.evaluate("new Set(Object.values(state.plots).filter((p) => p.link).map((p) => JSON.stringify(p.markers))).size") == 1

    # global calibration in the side panel
    page.evaluate("document.querySelector('details[data-key=\\'g:Calibration\\']').open = true") # folded to begin with
    page.fill("#g-cal_db", "-7")
    page.press("#g-cal_db", "Enter")
    page.wait_for_function("state.globals.settings.cal_db === -7")
    page.click("#btn-controls")                           # the side panel folds away too
    assert page.locator("#controls").is_hidden()
    page.click("#btn-controls")

    # unlink: values stay, the plots go their own way
    select(page, "Spectrogram")
    insp.locator("select.link-menu").select_option("-")
    page.wait_for_function("Object.keys(state.links).length === 0")
    assert page.evaluate("Object.values(state.plots).filter((p) => p.name === 'Spectrogram')[0].settings.ref_level") == -33
    page.screenshot(path=os.environ.get("PYSPECAN_SHOT", "/dev/null"), full_page=False) if os.environ.get("PYSPECAN_SHOT") else None

def test_a_value_applies_when_its_field_is_left(page):
    """Not only on Enter: typing a value and moving on keeps it (it used to snap back)"""
    stop(page)
    page.evaluate("document.getElementById('acq-adv').open = true") # Expert is folded
    page.fill("#in-show", "75")
    page.locator("#in-show").blur()
    page.wait_for_function("Number(state.show) === 75")
    select(page, "PSD")
    vbw = page.locator("#inspector input[id$='-vbw']")
    vbw.fill("7")
    vbw.blur()
    page.wait_for_function("Object.values(state.plots).find((p) => p.name === 'PSD').settings.vbw === 7")

def test_save_and_load_layout(page, tmp_path):
    import json
    with page.expect_download() as dl:
        page.click("#btn-layout-save")
    saved = json.loads(open(dl.value.path()).read())
    assert dl.value.suggested_filename == "pyspecan-layout.json"
    assert saved["globals"]["cal_db"] == -7 # set by the previous test
    assert [t["name"] for t in saved["tabs"]] == ["Main"] and outline(saved["tabs"][0]["layout"]) == layout(page)

    path = tmp_path / "l.json"                            # a file of pyspecan 0.7 still loads
    path.write_text(json.dumps({"rows": [[{"type": "PSD", "link": "a", "settings": {"vbw": 4}, "markers": [{"kind": "peak"}]},
                                          {"type": "Spectrogram", "link": "a"}], [{"type": "Scope"}]]}))
    page.set_input_files("#in-layout", str(path))
    page.wait_for_function("Object.keys(state.plots).length === 3 && Object.keys(state.links).length === 1")
    assert layout(page) == "(PSD | Spectrogram) / Scope"
    assert page.evaluate("state.globals.settings.cal_db") == 0 # left out of the file: back to the default

    path.write_text(json.dumps({"rows": [[{"type": "Laser"}]]}))
    page.set_input_files("#in-layout", str(path))
    page.wait_for_function("document.querySelector('#lbl-message').textContent.includes('Laser')")
    assert layout(page) == "(PSD | Spectrogram) / Scope" # a bad file changes nothing

def test_source_controls_wait_for_the_state(page):
    """Before the server says what the source is (a file, a radio, a stream), none of their controls show"""
    ctx = page.context.browser.new_context()
    pg = ctx.new_page()
    pg.route("**/static/app-*.js", lambda route: route.abort())
    pg.goto(page.url)
    assert pg.evaluate("[...document.querySelectorAll('.radio-only')].every((e) => e.offsetParent === null)") and pg.locator("#btn-open").is_hidden() and pg.locator("#sld-samp").is_hidden()
    ctx.close()

def test_a_restarted_server_is_found_again_without_failed_websockets(page, tmp_path):
    """While the server is down the page asks over plain http, and opens the websocket once it answers: browsers hold
    back websockets to a host whose earlier ones failed (Firefox for up to a minute), which made the page wait long
    after the server was back"""
    capture = tmp_path / "capture.cf32"
    np.zeros(100_000, np.complex64).tofile(capture)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    def serve():
        proc = subprocess.Popen([sys.executable, "-m", "pyspecan", "-v", "web", "-p", str(port), "-f", str(capture), "-F", "cf32", "-fs", "1M"],
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/api/status")
                return proc
            except Exception:
                time.sleep(0.1)
        return proc
    proc = serve()
    ctx = page.context.browser.new_context()
    try:
        pg = ctx.new_page()
        sockets = []
        pg.on("websocket", lambda ws: sockets.append(ws))
        pg.goto(f"http://127.0.0.1:{port}/")
        pg.wait_for_function("document.getElementById('connection-status').classList.contains('connected')")
        proc.terminate()
        proc.wait(timeout=5)
        pg.wait_for_function("document.getElementById('connection-status').classList.contains('disconnected')")
        pg.wait_for_timeout(2500)                        # down for a while: the page keeps asking
        assert len(sockets) == 1                         # over http only, no websocket that would fail
        proc = serve()
        t0 = time.monotonic()
        pg.wait_for_function("document.getElementById('connection-status').classList.contains('connected')", timeout=10_000)
        assert time.monotonic() - t0 < 5 and len(sockets) == 2
    finally:
        ctx.close()
        proc.terminate()
        proc.wait(timeout=5)

def test_closing_pages_mid_stream_logs_no_errors(page, tmp_path):
    """Pages, and a whole browser context, going away while frames stream: the server drops them quietly.
    Uses the module's browser, playwright's sync API runs once per thread"""
    capture = tmp_path / "capture.cf32"
    (np.exp(2j*np.pi*0.1*np.arange(2_000_000))).astype(np.complex64).tofile(capture)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.Popen([sys.executable, "-m", "pyspecan", "-v", "web", "-p", str(port), "-f", str(capture), "-F", "cf32", "-fs", "1M"],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/api/status")
                break
            except Exception:
                time.sleep(0.1)
        ctx = page.context.browser.new_context()
        for _ in range(3):
            pg = ctx.new_page()
            pg.goto(f"http://127.0.0.1:{port}/")
            pg.wait_for_selector(".plot")
            pg.click("#btn-start")
            pg.wait_for_timeout(800)
            pg.close()
        pg = ctx.new_page()
        pg.goto(f"http://127.0.0.1:{port}/")
        pg.click("#btn-start")
        pg.wait_for_timeout(800)
        ctx.close()
        time.sleep(1)
        assert httpx.get(f"http://127.0.0.1:{port}/api/status").status_code == 200 # still serving
    finally:
        proc.terminate()
        out = proc.communicate(timeout=5)[0]
    assert "Traceback" not in out and "ERROR" not in out, out

def zoomed(page) -> list:
    """The window of each zoomed axis of the shown plots: [[lo, hi], ...]"""
    return page.evaluate("Object.values(runtime).flatMap((r) => Object.values(r.zoom || {}))")

def drawn(page):
    """Play until the first plot has a frame, then stop: zoom works on what is drawn"""
    page.click("#btn-start")
    page.wait_for_function("Object.values(runtime).some((r) => r.frame && r.geom && r.geom[0])")
    page.click("#btn-stop")

def test_the_frequency_axis_zooms_with_the_wheel_pans_with_shift_drag_and_resets(page):
    drawn(page)
    canvas = page.locator("#panels .plot canvas").first
    box = canvas.bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 3
    assert zoomed(page) == []
    page.mouse.move(cx, cy)
    for _ in range(3):
        page.mouse.wheel(0, -200) # closer, around the pointer
    window = zoomed(page)
    assert len(window) == 1 and window[0][1] - window[0][0] < 125_000 # of the 250 kHz span
    assert "zoom" in page.evaluate("document.querySelector('#panels .plot .plot-header').textContent + 'zoom'") and page.locator(".plot-header button:has-text('1:1')").first.is_visible()
    page.keyboard.down("Shift") # along the axis
    page.mouse.down()
    page.mouse.move(cx - 80, cy, steps=5)
    page.mouse.up()
    page.keyboard.up("Shift")
    moved = zoomed(page)[0]
    assert moved[0] > window[0][0] and abs((moved[1] - moved[0]) - (window[0][1] - window[0][0])) < 1e-6 # same size, further along
    page.mouse.dblclick(cx, cy) # the whole axis again
    assert zoomed(page) == []

def test_the_1_to_1_button_shows_the_whole_axis_again(page):
    drawn(page)
    canvas = page.locator("#panels .plot canvas").first
    box = canvas.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 3)
    page.mouse.wheel(0, -400)
    assert zoomed(page)
    page.locator(".plot-header button:has-text('1:1')").first.click()
    assert zoomed(page) == [] and not page.locator(".plot-header button:has-text('1:1')").first.is_visible()

def test_the_zoom_stays_through_a_retune_that_still_reaches_it(page):
    drawn(page)
    box = page.locator("#panels .plot canvas").first.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 3)
    page.mouse.wheel(0, -800)
    window = zoomed(page)
    assert window
    page.fill("#in-fs", "200k")
    page.press("#in-fs", "Enter")
    page.click("#btn-start") # the next frame is of the new range
    page.wait_for_function("Object.values(runtime).some((r) => r.zoomFull[0] && Math.abs(r.zoomFull[0][1] - r.zoomFull[0][0] - 200000) < 1)")
    kept = zoomed(page)
    assert kept and all(abs(a - b) < 0.01 for a, b in zip(kept[0], window[0])) # (the server has it to a millihertz)
    page.click("#btn-stop")
    page.locator(".plot-header button:has-text('1:1')").first.click()
    page.fill("#in-fs", "250k")
    page.press("#in-fs", "Enter")

def test_keyboard_shortcuts_play_step_select_and_list_themselves(page):
    page.click("#btn-reset")
    page.click("body", position={"x": 5, "y": 400}) # focus on the page, not on a button
    page.keyboard.press("Space")
    page.wait_for_function("document.querySelector('#btn-start').disabled") # playing
    page.keyboard.press("Space")
    page.wait_for_function("document.querySelector('#btn-stop').disabled") # stopped
    page.keyboard.press("n")
    page.keyboard.press("?")
    assert page.locator("#dlg-keys").is_visible()
    page.keyboard.press("Escape")
    assert not page.locator("#dlg-keys").is_visible()
    page.keyboard.press("m") # a peak marker on the selected plot
    page.wait_for_function("Object.values(state.plots).some((p) => p.markers.length)")
    page.fill("#in-sweep", "50") # typing in a field is not a shortcut
    page.keyboard.press("r")
    assert page.input_value("#in-sweep") == "50r" # it was typed, not taken for reset

def test_selecting_a_plot_makes_the_address_a_link_to_it(page):
    ids = page.evaluate("Object.keys(state.plots)")
    page.locator(f"#plot-{ids[0]} .plot-header").click()
    assert page.evaluate("location.hash") == f"#plot={ids[0]}"

def test_a_field_with_a_quantity_has_unit_keys_and_steps_with_the_arrows(page):
    page.fill("#in-fs", "3")
    page.focus("#in-fs")
    assert page.locator(".unit-bar").is_visible() and page.locator(".unit-bar button").all_inner_texts() == ["Hz", "k", "M", "G"]
    page.locator(".unit-bar button:has-text('M')").click() # the number, with the unit: 3M
    page.wait_for_function("state.fs === '3 MHz'")
    page.focus("#in-fs")
    page.fill("#in-fs", "3M")
    page.keyboard.press("ArrowUp") # one in the leading digit
    assert page.input_value("#in-fs") == "4M"
    page.keyboard.press("Shift+ArrowUp") # ten times that
    assert page.input_value("#in-fs") == "14M"
    page.fill("#in-fs", "250k")
    page.press("#in-fs", "Enter")
    page.wait_for_function("state.fs === '250 kHz'")

def test_the_rbw_field_of_a_plot_has_unit_keys_too(page):
    page.evaluate("setPanel('inspector', true)")
    page.locator("#panels .plot .plot-header").first.click() # the plot whose settings the inspector shows
    rbw = page.locator("#inspector .control-group:has(label:text-is('RBW')) input")
    rbw.focus()
    assert page.locator(".unit-bar").is_visible() and "k" in page.locator(".unit-bar button").all_inner_texts()

def test_spectrogram_level_scale_drags_the_color_range(page):
    stop(page)
    sid = page.evaluate("Object.keys(state.plots).find((k) => state.plots[k].name === 'Spectrogram')")
    if sid is None:
        page.evaluate("plotOp('add', {name: 'Spectrogram'})")
        page.wait_for_function("Object.keys(state.plots).some((k) => state.plots[k].name === 'Spectrogram')")
        sid = page.evaluate("Object.keys(state.plots).find((k) => state.plots[k].name === 'Spectrogram')")
    page.click("#btn-next")
    page.wait_for_function("(id) => runtime[id].geom && runtime[id].geom[0] && runtime[id].geom[0].scale", arg=sid)
    def handle(which):
        return page.evaluate("""([id, which]) => { const rt = runtime[id], s = rt.geom[0].scale, lv = rt.frame.axes[0].levels,
            r = rt.canvas.getBoundingClientRect(), v = lv[which];
            return [r.left + s.x + s.w / 2, r.top + s.y + (1 - (v - s.rlo) / (s.rhi - s.rlo)) * s.h, v]; }""", [sid, which])
    assert page.evaluate("(id) => state.plots[id].settings.color_max", sid) == "auto"
    hx, hy, hi = handle("hi")
    _drag(page, (hx, hy), (hx, hy + 30)) # the top handle down: a lower color max
    page.wait_for_function("([id, hi]) => parseFloat(state.plots[id].settings.color_max) < hi - 1", arg=[sid, hi]) # pressing sends where it is, the release where it went
    page.wait_for_function("(id) => Math.abs(runtime[id].frame.axes[0].levels.hi - parseFloat(state.plots[id].settings.color_max)) < 0.2", arg=sid) # the plot drew it
    lx, ly, _ = handle("lo")
    page.mouse.dblclick(lx, ly) # both back to auto
    page.wait_for_function("(id) => state.plots[id].settings.color_max === 'auto' && state.plots[id].settings.color_min === 'auto'", arg=sid)


def test_the_measurement_bar_names_what_is_measured_and_a_click_goes_to_it(page):
    page.wait_for_selector("#measbar .meas")
    names = page.locator("#measbar .meas-name").all_inner_texts()
    assert [n.lower() for n in names[:2]] == ["center", "span"] and "FFT" in [n.upper() for n in names]
    page.locator("#measbar .meas", has_text="Sweep").click()
    assert page.evaluate("document.activeElement.id") == "in-sweep"
    page.locator("#measbar .meas", has_text="FFT").click()
    assert page.evaluate("document.activeElement.id") == "in-nfft"

def test_the_trigger_has_its_own_panel_showing_what_the_mode_uses(page):
    sid = page.evaluate("Object.keys(state.plots).find((id) => state.plots[id].name === 'PSD')")
    page.evaluate("(id) => select(id)", sid)
    page.wait_for_selector("#sec-trigger:not([hidden])")
    assert "Trigger" in page.inner_text("#trigger-title")
    assert page.locator("#inspector-body summary", has_text="Trigger").count() == 0 # not in the inspector too
    mode = page.locator(f"#f-{sid}-trig_mode")
    mode.select_option("free run")
    page.wait_for_function("(id) => state.plots[id].settings.trig_mode === 'free run'", arg=sid)
    assert page.locator(f"#f-{sid}-mask").is_disabled() and page.locator(f"#f-{sid}-edge_level").is_disabled() # greyed, not hidden
    mode.select_option("edge")
    page.wait_for_function("(id) => state.plots[id].settings.trig_mode === 'edge'", arg=sid)
    assert page.locator(f"#f-{sid}-edge_level").is_enabled() and page.locator(f"#f-{sid}-mask").is_disabled()
    mode.select_option("free run")

def test_setup_shows_the_signal_chain_and_goes_to_a_block_s_settings(page):
    page.evaluate("document.activeElement.blur()") # a field keeps the keys to itself
    page.keyboard.press("o")
    page.wait_for_selector("#dlg-setup[open]")
    blocks = page.locator("#setup-chain .chain-block b").all_inner_texts()
    assert blocks == ["Input", "Front end", "Capture", "Trigger", "Analysis", "Display"], blocks
    page.locator("#setup-chain .chain-block b").nth(2).click() # Capture
    assert not page.locator("#dlg-setup[open]").count()
    assert page.locator("#sec-tuning").evaluate("(d) => d.open")

def test_rbw_has_an_auto_switch_and_the_bar_marks_a_manual_value(page):
    sid = page.evaluate("Object.keys(state.plots).find((id) => state.plots[id].name === 'PSD')")
    page.evaluate("(id) => select(id)", sid)
    auto = page.locator(f"#f-{sid}-rbw-auto")
    auto.wait_for()
    assert "on" in auto.get_attribute("class")
    page.locator(f"#f-{sid}-rbw").fill("2k")
    page.locator(f"#f-{sid}-rbw").press("Enter")
    page.wait_for_function("(id) => state.plots[id].settings.rbw !== 'auto'", arg=sid)
    page.wait_for_selector("#measbar .meas-man")
    auto.click()
    page.wait_for_function("(id) => state.plots[id].settings.rbw === 'auto'", arg=sid)
    assert "on" in auto.get_attribute("class")

def test_the_presets_menu_saves_recalls_and_resets(page):
    page.on("dialog", lambda d: d.accept("my setup") if d.type == "prompt" else d.accept())
    page.locator("#btn-presets").click()
    page.locator("#popup-menu .menu-item", has_text="Save setup as").click()
    page.wait_for_function("state.presets && state.presets.includes('my setup')")
    page.locator("#btn-presets").click()
    assert page.locator("#popup-menu .menu-item", has_text="my setup").count() == 2 # to recall and to delete
    page.locator("#popup-menu .menu-item", has_text="Preset (back").click()
    page.locator("#btn-presets").click()
    page.locator("#popup-menu .menu-title", has_text="Delete").wait_for()
    page.locator("#popup-menu .menu-item.danger", has_text="my setup").click()
    page.wait_for_function("!state.presets.includes('my setup')")

def test_the_measure_section_adds_a_measurement_to_the_selected_plot(page):
    sid = page.evaluate("Object.keys(state.plots).find((id) => state.plots[id].name === 'PSD')")
    page.evaluate("(id) => select(id)", sid)
    page.wait_for_selector("#sec-measure:not([hidden])")
    before = page.evaluate("(id) => (state.plots[id].markers || []).length", sid)
    page.locator("#meas-channel").click()
    page.wait_for_function("([id, n]) => state.plots[id].markers.length > n", arg=[sid, before])
    assert any(m["kind"] == "channel" for m in page.evaluate("(id) => state.plots[id].markers", sid))
    page.locator("#inspector-body .mk-row", has_text="channel").locator("button[title='remove marker']").first.click()

def test_a_plot_without_markers_has_no_measure_section(page):
    page.evaluate("() => { const id = Object.keys(state.plots).find((i) => !state.plots[i].marker_kinds); if (id) select(id); }")
    if page.evaluate("Object.values(state.plots).some((p) => !p.marker_kinds)"):
        assert not page.locator("#sec-measure").is_visible()

def test_a_note_under_a_setting_says_what_was_asked_and_what_it_got(page):
    sid = page.evaluate("Object.keys(state.plots).find((id) => state.plots[id].name === 'PSD')")
    page.evaluate("(id) => select(id)", sid)
    page.locator(f"#f-{sid}-rbw").fill("37")
    page.locator(f"#f-{sid}-rbw").press("Enter")
    page.wait_for_selector(f"#f-{sid}-rbw >> xpath=ancestor::div[contains(@class,'control-group')][1]//div[contains(@class,'field-note')]")
    assert "asked 37 Hz" in page.inner_text("#inspector-body .field-note")
    page.locator(f"#f-{sid}-rbw-auto").click()
    page.wait_for_function("() => !document.querySelector('#inspector-body .field-note')")

def test_the_presets_menu_has_factory_layouts_and_registers(page):
    page.locator("#btn-presets").click()
    page.locator("#popup-menu .menu-title", has_text="Factory layouts").wait_for()
    assert page.locator("#popup-menu .menu-item", has_text="Spectrum and waterfall").count() == 1
    page.locator("#popup-menu .menu-item", has_text="Register 4").click()
    page.wait_for_function("state.registers.includes(4)")
    page.locator("#btn-presets").click()
    page.locator("#popup-menu .menu-item", has_text="Register 4 (replace)").wait_for()
    page.locator("#popup-menu .menu-title", has_text="Recall register").wait_for()
    page.keyboard.press("Escape")

def test_sweep_time_and_auto_couple_have_auto_switches(page):
    sid = page.evaluate("Object.keys(state.plots).find((id) => state.plots[id].name === 'PSD')")
    page.evaluate("(id) => select(id)", sid)
    page.locator(f"#f-{sid}-vbw").fill("4")
    page.locator(f"#f-{sid}-vbw").press("Enter")
    page.wait_for_function("(id) => state.plots[id].settings.vbw !== 'auto'", arg=sid)
    page.locator("#btn-sweep-auto").click()
    page.wait_for_function("state.sweep_auto === true")
    page.locator("#btn-autocouple").click()
    page.wait_for_function("(id) => state.plots[id].settings.vbw === 'auto'", arg=sid)
    page.locator("#in-sweep").fill("30")
    page.locator("#in-sweep").press("Enter")
    page.wait_for_function("state.sweep_auto === false")

def test_the_traces_are_a_table_with_a_row_each(page):
    sid = page.evaluate("Object.keys(state.plots).find((id) => state.plots[id].name === 'PSD')")
    page.evaluate("(id) => select(id)", sid)
    table = page.locator(f"#traces-{sid}")
    table.wait_for()
    assert table.locator("tbody tr").count() == 4
    assert page.locator(f"#inspector-body label[for='f-{sid}-t2_mode']").count() == 0 # not a row of its own as well
    page.locator(f"#f-{sid}-t4_mode").select_option("average")
    page.wait_for_function("(id) => state.plots[id].settings.t4_mode === 'average'", arg=sid)
    page.locator(f"#f-{sid}-marker_trace-3").check()
    page.wait_for_function("(id) => String(state.plots[id].settings.marker_trace) === '3'", arg=sid)
    assert page.locator(f"#f-{sid}-marker_trace-3").is_checked()
    page.locator(f"#f-{sid}-t4_mode").select_option("blank")
    page.locator(f"#f-{sid}-marker_trace-1").check()
    page.locator(f"#traces-{sid} button.icon").first.click()

def test_a_limit_has_a_points_table_a_from_trace_button_and_a_fail_message(page):
    sid = page.evaluate("Object.keys(state.plots).find((id) => state.plots[id].name === 'PSD')")
    page.evaluate("(id) => select(id)", sid)
    page.locator("#btn-next").click() # a block to take the line from
    n = page.evaluate("(id) => state.plots[id].markers.length", sid)
    page.locator("#meas-limit").click()
    page.wait_for_function("([id, n]) => state.plots[id].markers.length > n", arg=[sid, n])
    row = page.locator("#inspector-body .mk-row", has_text="limit").last
    row.locator("button", has_text="from trace").click()
    page.wait_for_function("(id) => state.plots[id].markers.some((m) => m.kind === 'limit' && m.params.points)", arg=sid)
    row = page.locator("#inspector-body .mk-row", has_text="limit").last
    row.locator("summary").wait_for()
    assert row.locator("summary").inner_text().startswith("Line points (")
    page.wait_for_selector("#measbar .meas-name:text-is('Limits')")
    row.locator("button[title='remove marker']").click()

def test_setup_can_change_a_block_in_place(page):
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("o")
    page.wait_for_selector("#dlg-setup[open]")
    box = page.locator("#setup-chain [data-edit='global::nfft_exp']")
    now = int(box.input_value())
    box.fill(str(now + 1))
    box.press("Enter")
    page.wait_for_function("(n) => state.nfft_exp === n", arg=now + 1)
    assert page.locator("#dlg-setup").evaluate("(d) => d.open")
    page.locator("#setup-chain [data-edit='global::nfft_exp']").fill(str(now))
    page.locator("#setup-chain [data-edit='global::nfft_exp']").press("Enter")
    page.wait_for_function("(n) => state.nfft_exp === n", arg=now)
    page.keyboard.press("Escape")

def test_the_inspector_rows_share_one_value_column(page):
    stop(page)
    select(page, "PSD")
    page.locator("#inspector details.section:not([open]) > summary").evaluate_all("(s) => s.forEach((x) => x.click())")
    edges = page.evaluate("""() => [...document.querySelectorAll('#inspector details.section:not(.advanced) > .section-body > .control-group')]
        .map((g) => [...g.querySelectorAll(':scope > input:not([type=checkbox]), :scope > select, :scope > .auto-btn')].pop())
        .filter((e) => e && e.offsetParent).map((e) => [Math.round(e.getBoundingClientRect().right), e.id || e.className])""")
    assert len(edges) > 8 and max(e[0] for e in edges) - min(e[0] for e in edges) <= 1, edges   # every value (or its Auto key) ends where the others do
    # a ? opens what a setting does, under its row, and closes it
    row = page.locator("#inspector .control-group", has=page.locator("label:text-is('Window')"))
    row.locator(".opt-help").click()
    assert row.locator(".opt-doc").is_visible()
    row.locator(".opt-help").click()
    assert row.locator(".opt-doc").is_hidden()

def test_a_marker_table_keeps_its_buttons_while_the_values_change(page):
    # a ✕ rebuilt between the press and the release of a click loses the click: on a live plot the table changes every frame
    stop(page)
    select(page, "PSD")
    psd, insp = plot(page, "PSD"), page.locator("#inspector")
    insp.locator("[id^=addmk-]").select_option("channel")
    page.click("#btn-next")
    btn = psd.locator(".mtable button[title^='remove marker']").first
    btn.wait_for()
    btn.evaluate("(b) => { window.__keep = b; }")
    for _ in range(3):
        page.click("#btn-next")
        page.wait_for_timeout(150)
    assert page.evaluate("window.__keep.isConnected")
    n = psd.locator(".mtable button[title^='remove marker']").count()
    btn.click()
    page.wait_for_function("(n) => document.querySelectorAll('.mtable button[title^=\"remove marker\"]').length < n", arg=n)

def bar(page):
    return page.locator(".unit-bar").is_visible()

def test_the_unit_keys_follow_the_box_that_is_clicked(page):
    page.evaluate("setPanel('controls', true)")
    page.click("#in-cf")
    page.wait_for_function("document.querySelector('.unit-bar') && !document.querySelector('.unit-bar').hidden")
    page.click("#in-fs")                                    # another box that takes a unit: its keys
    assert bar(page)
    page.click("#in-nfft")                                  # a box that does not: they go away
    page.wait_for_function("document.querySelector('.unit-bar').hidden")
    page.click("#in-cf")                                    # and come back when the box is clicked again
    page.wait_for_function("!document.querySelector('.unit-bar').hidden")
    page.locator(".unit-bar button:has-text('M')").click()  # a key keeps the box as it was
    assert bar(page)
    page.click("#in-nfft")
    page.wait_for_function("document.querySelector('.unit-bar').hidden")
    page.click("#in-cf")
    page.wait_for_function("!document.querySelector('.unit-bar').hidden")
    page.click("body", position={"x": 5, "y": 5})           # and leave when the page is clicked
    page.wait_for_function("document.querySelector('.unit-bar').hidden")

def test_the_unit_keys_go_when_their_box_is_rebuilt_and_return_for_the_new_one(page):
    page.evaluate("setPanel('controls', true)")
    page.click("#in-cf")
    page.wait_for_function("document.querySelector('.unit-bar') && !document.querySelector('.unit-bar').hidden")
    # the panels redraw as the radio changes: the box the keys were for is replaced and never says it lost the focus
    page.evaluate("() => { const a = document.getElementById('in-cf'); const b = a.cloneNode(true); a.replaceWith(b); }")
    page.wait_for_function("document.querySelector('.unit-bar').hidden", timeout=2000)
    page.click("#in-nfft")
    page.click("#in-fs")
    page.wait_for_function("!document.querySelector('.unit-bar').hidden")
    assert page.evaluate("document.activeElement.id") == "in-fs"

def test_an_image_row_can_replace_the_newest_row_instead_of_scrolling(page):
    # a sweep spectrogram shows the row it is making, again and again, then the real one over it
    got = page.evaluate("""() => {
        const rt = {images: {}};
        const im = (rows, partial, clear = false) => ({data: new Uint8Array(rows.flat()), rows_in: rows.length, cols: 2, cmap: "magma",
                                                      scroll: true, rows: 3, clear, partial, span: null});
        applyImage(rt, 0, im([[1, 1]], false, true));   // history: one row
        applyImage(rt, 0, im([[2, 2]], true));          // the row so far, a stand-in
        applyImage(rt, 0, im([[3, 3]], true));          // more of it: in its place
        applyImage(rt, 0, im([[4, 4]], false));         // and whole
        return Array.from(rt.images[0].buf);
    }""")
    assert got == [4, 4, 1, 1, 0, 0]   # newest on top, the history under it once
