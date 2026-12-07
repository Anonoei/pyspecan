"""Running as a service: systemd's notify protocol, --autoplay, a log without times, and stopping on SIGTERM"""
import os
import signal
import socket
import subprocess
import sys
import time

import numpy as np
import pytest

from pyspecan._internal import main as m
from pyspecan.utils.notify import notify

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

needs_unix = pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="systemd's notify socket is a unix socket")

@needs_unix
def test_notify_writes_to_the_socket_systemd_names(tmp_path, monkeypatch):
    path = str(tmp_path / "notify")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as srv:
        srv.bind(path)
        srv.settimeout(2)
        monkeypatch.setenv("NOTIFY_SOCKET", path)
        assert notify("READY=1")
        assert srv.recv(64) == b"READY=1"

def test_notify_does_nothing_without_systemd(monkeypatch, tmp_path):
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    assert notify("READY=1") is False
    monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "nobody-listens"))
    assert notify("READY=1") is False # not an error either

def test_the_log_has_times_unless_asked_not_to():
    assert m.parse_args(["-v", "web"]).log_time is True
    assert m.parse_args(["-v", "web", "--no-log_time"]).log_time is False
    ns = m.parse_args(["-v", "web", "--autoplay"])
    assert ns.autoplay is True and m.parse_args(["-v", "web"]).autoplay is False

def test_a_plain_log_line_has_no_time(capsys):
    from pyspecan import logger
    logger.setup("info", None, timestamps=False)
    try:
        logger.new("t").info("hello")
    finally:
        logger.setup("warning")
    line = capsys.readouterr().err.strip()
    assert line == "INFO    <pyspecan.t> hello", line

def test_autoplay_starts_playing_when_there_is_something_to_play(tmp_path):
    from pyspecan.config import Sink
    from pyspecan.controller.base import Controller
    from pyspecan.model.model import GetModel
    path = tmp_path / "x.cf32"
    np.zeros(5000, np.complex64).tofile(path)
    kw = dict(path=str(path), fmt="cf32", Fs="10k", nfft=256)
    assert Controller(GetModel(Sink.FILE)(**kw), None, autoplay=True, **kw).playing
    assert not Controller(GetModel(Sink.FILE)(**kw), None, **kw).playing
    empty = dict(fmt="cf32", Fs="10k", nfft=256)
    assert not Controller(GetModel(Sink.FILE)(**empty), None, autoplay=True, **empty).playing # no file yet: nothing to play

@needs_unix
def test_a_stopped_service_lets_go_of_its_source_and_says_so(tmp_path):
    pytest.importorskip("fastapi")
    path = tmp_path / "x.cf32"
    np.exp(2j * np.pi * 0.1 * np.arange(200_000)).astype(np.complex64).tofile(path)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    sock = str(tmp_path / "notify")
    got = []
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as srv:
        srv.bind(sock)
        srv.settimeout(0.2)
        env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"), NOTIFY_SOCKET=sock)
        proc = subprocess.Popen([sys.executable, "-m", "pyspecan", "-v", "web", "-s", "file", "-f", str(path), "-F", "cf32",
                                 "-fs", "1M", "-p", str(port), "--autoplay", "--no-log_time"], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and not any(g.startswith("READY") for g in got):
                try:
                    got.append(srv.recv(256).decode())
                except TimeoutError:
                    pass
            assert any(g.startswith("READY=1") for g in got), got
            proc.send_signal(signal.SIGTERM) # what `systemctl stop` sends
            code = proc.wait(timeout=15)
            while True:
                try:
                    got.append(srv.recv(256).decode())
                except TimeoutError:
                    break
        finally:
            if proc.poll() is None:
                proc.kill()
        err = proc.stderr.read()
    assert code in (0, -signal.SIGTERM), (code, err) # (uvicorn ends with the signal itself)
    assert "STOPPING=1" in got and "stopping" in err, (got, err)
