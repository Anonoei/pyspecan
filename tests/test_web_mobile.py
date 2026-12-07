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
