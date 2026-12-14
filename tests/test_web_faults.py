"""What a page, a preset or a button must not break"""
import pytest

from pyspecan.config import Sink
from pyspecan.model.model import GetModel
from pyspecan.plots import parse
from test_controller import Recorder


def file_model(capture):
    return GetModel(Sink.FILE)(path=str(capture), nfft=256)


@pytest.fixture
def capture(tmp_path):
    path = tmp_path / "x.cf32"
    path.write_bytes(b"\0" * 80000)
    return path


def test_a_layout_with_a_lock_in_is_saved(capture):
    c = Recorder(file_model(capture), nfft=256)
    c.plots.add("Lock-in")
    c.load_state(c.save_state())


def test_the_default_of_a_start_with_no_file_leaves_the_tuning(capture):
    c = Recorder(GetModel(Sink.FILE)(nfft=256), nfft=256)
    c.note_factory()
    c.set_path(str(capture))
    c.setting("fs", "2.4M")
    c.setting("cf", "100M")
    c.preset_default()
    assert (c.sink.get_fs(), c.sink.get_cf()) == (2.4e6, 100e6)


def test_auto_couple_leaves_the_fft_plot_drawing(capture):
    c = Recorder(file_model(capture), nfft=256)
    pid = c.plots.add("FFT")
    c.auto_couple()
    c.step()
    assert not c.message.startswith("ERROR"), c.message
    assert c.latest[pid].axes[0].traces


def test_tables_outside_the_root_are_not_read(tmp_path):
    inside, outside = tmp_path / "root" / "a.csv", tmp_path / "b.csv"
    inside.parent.mkdir()
    for p in (inside, outside):
        p.write_text("1M, 0\n2M, 1\n")
    try:
        parse.restrict(inside.parent.resolve())
        assert parse.antenna_text(str(inside))
        with pytest.raises(ValueError, match="allowed root"):
            parse.antenna_text(str(outside))
    finally:
        parse.restrict(None)


def test_an_automatic_sweep_time_is_recalled_as_automatic(capture):
    c = Recorder(file_model(capture), nfft=256)
    c.setting("sweep", "auto")
    state = c.save_state()
    c.setting("sweep", 20)
    c.load_state(state)
    assert c.model.sweep_auto


def test_an_unknown_band_and_radio_are_said(tmp_path, capsys):
    from pyspecan.verify import cli
    table = tmp_path / "t.json"
    table.write_text('{"Z": {"ref_prf": 100, "points": [[10, 1, 1]]}}')
    assert cli.main(["selftest", "--reference", str(table)]) == 2
    assert "no band 'Z'" in capsys.readouterr().err
    assert cli.main(["selftest", "--radio", "nosuch"]) == 2
