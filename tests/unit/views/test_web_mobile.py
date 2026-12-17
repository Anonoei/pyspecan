"""The web view on a phone (Android Chrome and iPhone Safari sizes, touch): one plot fills the screen, chips switch
between plots, the Source and Inspector panels are sheets, and nothing scrolls sideways. Skipped without playwright + a chromium"""
import os
import socket
import subprocess
import sys
import time

import numpy as np
import pytest

sync_api = pytest.importorskip("playwright.sync_api")
httpx = pytest.importorskip("httpx")
pytest.importorskip("fastapi")

from test_web_browser import ROOT, _browser

DEVICES = ["Pixel 7", "iPhone 13"]

@pytest.fixture(scope="module")
def url(tmp_path_factory):
    capture = tmp_path_factory.mktemp("data") / "c.cf32"
    t = np.arange(250_000) / 250_000
    (np.exp(2j * np.pi * 20_000 * t) + 0.1 * np.random.default_rng(0).standard_normal(t.size)).astype(np.complex64).tofile(capture)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.Popen([sys.executable, "-m", "pyspecan", "-v", "web", "-p", str(port), "-f", str(capture), "-F", "cf32",
                             "-fs", "250k", "--plot", "PSD", "--plot", "Spectrogram", "--plot", "Scope"],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/api/status")
                break
            except Exception:
                time.sleep(0.1)
        yield f"http://127.0.0.1:{port}/"
    finally:
        proc.terminate()
        proc.wait(timeout=10)

@pytest.mark.parametrize("device", DEVICES)
def test_a_phone_shows_one_plot_and_sheets(url, device):
    with sync_api.sync_playwright() as p:
        browser = _browser(p)
        pg = browser.new_context(**p.devices[device]).new_page()
        errors: list[str] = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(url)
        pg.wait_for_selector(".plot")
        pg.click("#btn-start")
        time.sleep(1.0)
        assert pg.evaluate("document.querySelectorAll('#panels .plot').length") == 1
        assert pg.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
        assert pg.locator("#plotbar .chip").count() == 3

        # the side panels are closed, open as sheets over the page and close from the backdrop
        for button in ("#btn-controls", "#btn-inspector"):
            pg.click(button)
            time.sleep(0.3)
            box = pg.evaluate("(() => { const r = document.querySelector('#sheet-backdrop').getBoundingClientRect(); return [r.width, innerWidth]; })()")
            assert box[0] >= box[1] - 1
            pg.click("#sheet-backdrop", position={"x": 100, "y": 40})
            time.sleep(0.3)

        # another chip: that plot fills the screen, with what it last drew
        pg.click("#plotbar .chip >> nth=1")
        time.sleep(0.8)
        assert pg.evaluate("document.querySelectorAll('#panels .plot').length") == 1
        assert "Spectrogram" in pg.inner_text("#panels .plot .plot-header")
        assert pg.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
        assert errors == []
        browser.close()

@pytest.mark.parametrize("device", DEVICES)
def test_two_fingers_zoom_and_pan_the_frequency_axis(url, device):
    with sync_api.sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(**p.devices[device])
        pg = context.new_page()
        errors: list[str] = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(url)
        pg.wait_for_selector(".plot")
        pg.click("#btn-more") # Reset is in the ⋮ menu: the file may have been played to its end by a test before
        pg.locator("#popup-menu >> text=Reset").click()
        pg.click("#btn-start")
        pg.wait_for_function("Object.values(runtime).some((r) => r.frame && r.geom && r.geom[0])")
        pg.click("#btn-stop")
        box = pg.locator("#panels .plot canvas").first.bounding_box()
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 3
        cdp = context.new_cdp_session(pg)

        def touch(kind, points):
            cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y, "id": i} for i, (x, y) in enumerate(points)]})

        def zoomed():
            return pg.evaluate("Object.values(runtime).flatMap((r) => Object.values(r.zoom || {}))")

        assert zoomed() == []
        touch("touchStart", [(cx - 30, cy), (cx + 30, cy)]) # spread: closer
        for step in range(1, 9):
            touch("touchMove", [(cx - 30 - step * 12, cy), (cx + 30 + step * 12, cy)])
        touch("touchEnd", [])
        window = zoomed()
        assert len(window) == 1 and window[0][1] - window[0][0] < 125_000 # under half of the 250 kHz span
        touch("touchStart", [(cx - 60, cy), (cx + 60, cy)]) # both fingers along: pan
        for step in range(1, 7):
            touch("touchMove", [(cx - 60 + step * 10, cy), (cx + 60 + step * 10, cy)])
        touch("touchEnd", [])
        moved = zoomed()[0]
        assert moved[0] < window[0][0] and abs((moved[1] - moved[0]) - (window[0][1] - window[0][0])) < 2000 # the window followed the fingers
        assert pg.locator(".plot-header button:has-text('1:1')").first.is_visible()
        pg.locator(".plot-header button:has-text('1:1')").first.click() # (a tap after the synthesized touches is not delivered as one)
        pg.wait_for_function("Object.values(runtime).every((r) => !Object.keys(r.zoom || {}).length)")
        assert zoomed() == []
        assert errors == []
        browser.close()

def test_with_no_source_a_card_says_how_to_get_one():
    import socket
    import subprocess
    import sys
    import time

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.Popen([sys.executable, "-m", "pyspecan", "-v", "web", "-p", str(port), "-s", "file"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/api/status")
                break
            except Exception:
                time.sleep(0.1)
        with sync_api.sync_playwright() as p:
            browser = _browser(p)
            pg = browser.new_context(**p.devices["Pixel 7"]).new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(f"http://127.0.0.1:{port}/")
            pg.wait_for_selector("#welcome:not([hidden])")
            assert "No file open" in pg.inner_text("#welcome") and pg.locator("#welcome button:has-text('Open file')").is_visible()
            assert errors == []
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)

@pytest.mark.parametrize("device", DEVICES)
def test_save_recall_opens_from_the_more_menu(url, device):
    with sync_api.sync_playwright() as p:
        browser = _browser(p)
        pg = browser.new_context(**p.devices[device]).new_page()
        pg.goto(url)
        pg.wait_for_selector(".plot")
        pg.click("#btn-more")
        pg.click("#popup-menu .menu-item:has-text('Save / recall')")
        time.sleep(0.3)
        assert pg.is_visible("#popup-menu") and "Save" in pg.inner_text("#popup-menu")
        browser.close()

def test_a_phone_on_its_side_leaves_the_height_to_the_plot(url):
    with sync_api.sync_playwright() as p:
        browser = _browser(p)
        pg = browser.new_context(**p.devices["iPhone 13 landscape"]).new_page()
        pg.goto(url)
        pg.wait_for_selector(".plot")
        time.sleep(0.5)
        assert pg.evaluate("document.querySelectorAll('#panels .plot').length") == 1
        assert pg.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
        assert pg.evaluate("document.querySelector('.toolbar').offsetHeight") < 70 # one row
        assert pg.evaluate("document.querySelector('#panels canvas').getBoundingClientRect().height") > 80
        browser.close()
