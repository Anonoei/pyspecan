"""SCPI over TCP: the parser, the commands against a controller on a capture, and a real socket"""
import socket

import pytest

from pyspecan.config import Sink
from pyspecan.controller import scpi
from pyspecan.model.model import GetModel
from test_controller import FS, Recorder, capture  # noqa: F401  (the fixture and the controller a test drives)


@pytest.fixture
def instrument(capture):  # noqa: F811
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    return c, scpi.Scpi(c)

def test_headers_take_long_and_short_forms_and_optional_nodes():
    nodes = scpi.parse_spec("[SENSe#]:FREQuency:CENTer")
    for header, suffix in ((":SENSe:FREQuency:CENTer", None), ("sens2:freq:cent", 2), ("FREQ:CENT", None), ("FREQuency:CENTer", None)):
        got = scpi.match(nodes, scpi._words(header))
        assert got is not None and got.get("sense") == suffix, header
    assert scpi.match(nodes, scpi._words("SENS:FREQ")) is None and scpi.match(nodes, scpi._words("FREQ:CENT:X")) is None
    assert scpi.match(scpi.parse_spec("TRACe#[:DATA]"), scpi._words("TRAC")) == {}
    assert scpi.match(scpi.parse_spec("TRACe#[:DATA]"), scpi._words("TRAC3:DATA")) == {"trace": 3}
    assert scpi.match(scpi.parse_spec("ABORt"), scpi._words("ABOR1")) is None # a suffix where none is taken

def test_numbers_and_parameters():
    assert scpi.number("10 MHZ") == 10e6 and scpi.number("2ms") == 2e-3 and scpi.number("-1.5e3") == -1500.0
    with pytest.raises(scpi.ScpiError):
        scpi.number("ten")
    assert scpi.split_args('"a,b", 3 ,x') == ['"a,b"', "3", "x"]
    assert scpi.split_commands('FREQ:CENT 1;SET "a;b",2;*IDN?') == ["FREQ:CENT 1", 'SET "a;b",2', "*IDN?"]

def test_commands_drive_the_controller(instrument):
    c, s = instrument
    assert s.execute("*IDN?").startswith("pyspecan,") and s.execute("*OPC?") == "1"
    assert s.execute("SYST:ERR?") == '0,"No error"'
    assert s.execute("SENS:FREQ:CENT?") == s.fmt(c.model.get_cf())
    s.execute("FREQuency:CENTer 2 MHZ")
    assert c.model.get_cf() == 2e6 and s.execute(":SENSe:FREQuency:CENTer?") == "2000000"
    s.execute("SENS:FFT:LENG 512")
    assert c.model.get_nfft() == 512 and s.execute("SENS:FFT:LENG?") == "512"
    s.execute("SENS:FFT:LENG 500")
    assert s.execute("SYST:ERR?").startswith("-224,")
    s.execute("BOGUS:CMD")
    assert s.execute("SYST:ERR?").startswith("-113,") and s.execute("SYST:ERR?") == '0,"No error"'
    assert s.execute("SYST:PLOTS?").startswith('"p1:PSD"')
    s.execute("SENS:BAND:RES 2 KHZ")
    assert c.plots.get(c.plots.order()[0]).rbw == "2000Hz" and s.execute("BAND?") == "2000Hz"
    s.execute("SENS:BAND:VID 500")
    assert c.plots.get(c.plots.order()[0]).vbw == "500Hz"
    s.execute("DET:FUNC RMS;UNIT:POW DBM")
    assert s.execute("SENS:DET?") == "RMS" and s.execute("UNIT:POW?") == "DBM"
    s.execute("DISP:TRAC:Y:RLEV -20;DISP:WIND:TRAC:Y:PDIV 5")
    assert s.execute("DISP:TRAC:Y:RLEV?") == "-20" and s.execute("DISP:TRAC:Y:PDIV?") == "5"
    s.execute("SENS9:BAND:RES 1000")
    assert s.execute("SYST:ERR?").startswith("-224,")
    s.execute('PLOT:SETTING "avg_count",20')
    assert s.execute('PLOT:SETTING? "avg_count"') == "20" and s.execute('PLOT:SETTING? "nope"') == ""
    assert s.execute("SYST:ERR?").startswith("-224,")

def test_trace_data_markers_and_state(instrument, tmp_path):
    c, s = instrument
    s.execute("TRAC:DATA?")
    assert s.execute("SYST:ERR?").startswith("-200,") # nothing read yet
    s.execute("INIT")
    data = s.execute("TRAC:DATA? TRACE1").split(",")
    assert len(data) == 256 and all(float(v) == float(v) for v in data)
    mid = s.execute('CALC:MARK:ADD "peak"')
    assert mid == "M1"
    s.execute("INIT")
    assert float(s.execute('CALC:MARK1:VAL? "level"')) < 100
    assert s.execute("CALC:MARK1:STAT?") == "1"
    s.execute("CALC:MARK1:STAT OFF")
    assert s.execute("CALC:MARK1:STAT?") == "0"
    path = tmp_path / "state.json"
    s.execute(f'MMEM:STOR:STAT "{path}"')
    assert path.exists()
    s.execute("SENS:FFT:LENG 1024")
    s.execute(f'MMEM:LOAD:STAT "{path}"')
    assert c.model.get_nfft() == 256

def test_the_server_answers_over_a_socket(instrument):
    c, _ = instrument
    server = scpi.start(c, "127.0.0.1:0")
    try:
        port = server.server_address[1]
        with socket.create_connection(("127.0.0.1", port), timeout=30) as sock:
            f = sock.makefile("rw", newline="\n")
            f.write("*IDN?\nSENS:FREQ:CENT 1.5e6;SENS:FREQ:CENT?\n")
            f.flush()
            assert f.readline().startswith("pyspecan,")
            assert f.readline().strip() == "1500000"
    finally:
        server.stop()
    with pytest.raises(ValueError, match="--scpi"):
        scpi.start(c, "127.0.0.1:notaport")

def test_trg_is_an_external_trigger_the_next_block_carries(instrument):
    c, s = instrument
    assert c.source.external is False
    s.execute("*TRG")
    assert s.execute("SYST:ERR?") == '0,"No error"'
    assert c.source.external is True and not c.playing # stopped: it read the block the trigger rides on
    c.command("next")
    assert c.source.external is False # a block with no event
    s.execute("TRIG:IMM")
    assert c.source.external is True

def test_report_is_stored_to_a_file(instrument, tmp_path):
    c, s = instrument
    s.execute("INIT")
    out = tmp_path / "r.html"
    s.execute(f'MMEM:STOR:REP "{out}"')
    assert s.execute("SYST:ERR?") == '0,"No error"' and out.read_text().startswith("<!DOCTYPE html>")

def test_calibration_level_sets_cal_from_the_strongest_peak(instrument):
    c, s = instrument
    s.execute("UNIT:POW DBM")
    s.execute("INIT")
    s.execute("CAL:LEV -20")
    assert s.execute("SYST:ERR?") == '0,"No error"'
    assert c.plots.globals["cal_source"] == "manual" and s.execute("CAL:LEV?") == s.fmt(c.plots.globals["cal_db"])
    s.execute("CAL:LEV abc")
    assert s.execute("SYST:ERR?").startswith("-")

def test_sav_and_rcl_keep_the_instrument_in_numbered_registers(instrument, tmp_path, monkeypatch):
    monkeypatch.setenv("PYSPECAN_PRESETS", str(tmp_path / "presets"))
    c, s = instrument
    s.execute("FREQuency:CENTer 2 MHZ")
    s.execute("*SAV 2")
    s.execute("FREQuency:CENTer 5 MHZ")
    s.execute("*RCL 2")
    assert s.execute("SENS:FREQ:CENT?") == s.fmt(2e6)
    s.execute("*RCL 7") # empty
    assert s.execute("SYST:ERR?").startswith("-")
    s.execute('SYSTem:PRESet "Spectrum"')
    assert len(c.plots.visible()) == 1

def test_couple_and_the_auto_switches(instrument):
    c, s = instrument
    s.execute("SENS:BAND:RES 50")
    s.execute("SENS:BAND:VID 3")
    assert s.execute("SENS:COUP?") == "NONE" and s.execute("SENS:BAND:RES:AUTO?") == "0"
    s.execute("SENS:BAND:RES:AUTO ON")
    assert s.execute("SENS:BAND:RES:AUTO?") == "1"
    s.execute("SENS:BAND:RES:AUTO OFF") # keeps what it came to
    assert s.execute("SENS:BAND:RES:AUTO?") == "0"
    s.execute("SENS:SWE:TIME:AUTO ON")
    assert s.execute("SENS:SWE:TIME:AUTO?") == "1"
    s.execute("SENS:COUP ALL")
    assert s.execute("SENS:COUP?") == "ALL" and s.execute("SENS:BAND:VID:AUTO?") == "1"

def test_limit_fail_query(instrument):
    c, s = instrument
    c.command("next")
    assert s.execute("CALC:LIM:FAIL?") == "0"
    c.add_marker(c.plots.visible()[0], "limit", level=-200.0)
    c.render()
    assert s.execute("CALC:LIM:FAIL?") == "1"
