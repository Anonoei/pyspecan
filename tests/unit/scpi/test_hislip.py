"""HiSLIP: a client written from the spec (IVI-6.1), against the server on a real socket"""
import gc
import socket
import struct

import pytest

from pyspecan.controller import hislip
from test_controller import FS, Recorder, capture  # noqa: F401
from test_scpi import instrument  # noqa: F401


class Client:
    """The two connections of a HiSLIP session, as a VISA library opens them"""
    def __init__(self, port, sub=b"hislip0"):
        self.sync = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.sync.sendall(hislip.pack(hislip.INITIALIZE, 0, (0x0100 << 16) | int.from_bytes(b"XX", "big"), sub))
        kind, control, param, _ = hislip.read_message(self.sync)
        assert kind == hislip.INITIALIZE_RESPONSE, kind
        self.mode, self.version, self.session = control, param >> 16, param & 0xFFFF
        self.msg_id = 0xFFFFFF00
        self.async_ = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.async_.sendall(hislip.pack(hislip.ASYNC_INITIALIZE, 0, self.session))
        kind, _, param, _ = hislip.read_message(self.async_)
        assert kind == hislip.ASYNC_INITIALIZE_RESPONSE
        self.vendor = param & 0xFFFF

    def send(self, text, end=True):
        self.sync.sendall(hislip.pack(hislip.DATA_END if end else hislip.DATA, 1, self.msg_id, text.encode()))
        self.msg_id += 2

    def read(self):
        out = b""
        while True:
            kind, _, param, payload = hislip.read_message(self.sync)
            assert kind in (hislip.DATA, hislip.DATA_END)
            out += payload
            if kind == hislip.DATA_END:
                return out.decode().strip()

    def ask(self, text):
        self.send(text)
        return self.read()

    def status(self):
        self.async_.sendall(hislip.pack(hislip.ASYNC_STATUS_QUERY, 0, self.msg_id))
        kind, control, _, _ = hislip.read_message(self.async_)
        assert kind == hislip.ASYNC_STATUS_RESPONSE
        return control

    def close(self):
        self.sync.close()
        self.async_.close()

@pytest.fixture
def served(instrument):  # noqa: F811
    gc.collect() # a tk object left by an earlier test must not be freed from a server thread
    c, s = instrument
    server = hislip.start(c, "127.0.0.1:0")
    clients = []
    def connect(**kw):
        cl = Client(server.server_address[1], **kw)
        clients.append(cl)
        return cl
    yield c, server, connect
    for cl in clients:
        cl.close()
    server.stop()

def test_a_session_opens_on_both_connections_and_answers_queries(served):
    c, server, connect = served
    cl = connect()
    assert cl.mode == 0 and cl.version == 0x0100 and cl.vendor == int.from_bytes(hislip.VENDOR, "big")
    assert cl.session in server.sessions
    assert cl.ask("*IDN?").startswith("pyspecan,")
    cl.send("SENS:FREQ:CENT 2.5e6")
    assert cl.ask("SENS:FREQ:CENT?") == "2500000" and c.model.get_cf() == 2.5e6
    assert cl.ask("*OPC?") == "1"
    cl.send("SENS:FFT:LENG ")  # a command split over messages is joined at the one that ends it
    cl.send("500", end=False)
    cl.send("12", end=True)
    assert cl.ask("SYST:ERR?").startswith("-")
    assert cl.msg_id > 0xFFFFFF00

def test_status_locks_trigger_and_device_clear(served):
    c, server, connect = served
    cl = connect()
    assert cl.status() == 0
    cl.send("BOGUS:CMD")
    assert cl.ask("*OPC?") == "1" # the command is done before the status is asked for
    assert cl.status() == 0x04 # the error queue has something in it
    cl.async_.sendall(hislip.pack(hislip.ASYNC_LOCK, 1, 1000, b"mine"))
    kind, control, _, _ = hislip.read_message(cl.async_)
    assert kind == hislip.ASYNC_LOCK_RESPONSE and control == 1
    cl.async_.sendall(hislip.pack(hislip.ASYNC_LOCK_INFO, 0, 0))
    kind, control, param, _ = hislip.read_message(cl.async_)
    assert kind == hislip.ASYNC_LOCK_INFO_RESPONSE and control == 1 and param == 1
    cl.async_.sendall(hislip.pack(hislip.ASYNC_MAX_SIZE, 0, 0, struct.pack(">Q", 1 << 20)))
    kind, _, _, payload = hislip.read_message(cl.async_)
    assert kind == hislip.ASYNC_MAX_SIZE_RESPONSE and struct.unpack(">Q", payload)[0] == hislip.MAX_MESSAGE
    cl.sync.sendall(hislip.pack(hislip.TRIGGER, 1, cl.msg_id))
    assert cl.ask("*OPC?") == "1" and c.source.external # the trigger message is *TRG
    cl.async_.sendall(hislip.pack(hislip.ASYNC_DEVICE_CLEAR))
    assert hislip.read_message(cl.async_)[0] == hislip.ASYNC_DEVICE_CLEAR_ACK
    cl.sync.sendall(hislip.pack(hislip.DEVICE_CLEAR_COMPLETE))
    assert hislip.read_message(cl.sync)[0] == hislip.DEVICE_CLEAR_ACK
    assert cl.status() == 0 # the clear emptied the error queue

def test_bad_openings_are_refused_and_a_session_ends_with_its_connection(served):
    c, server, connect = served
    with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=5) as s:
        s.sendall(hislip.pack(hislip.INITIALIZE, 0, 0x01000000, b"gpib0"))
        kind, control, _, payload = hislip.read_message(s)
        assert kind == hislip.FATAL_ERROR and control == 3 and b"hislip0" in payload
    with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=5) as s:
        s.sendall(b"GET / HTTP/1.1\r\n\r\n")
        assert hislip.read_message(s)[0] == hislip.FATAL_ERROR # not a HiSLIP message
    with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=5) as s:
        s.sendall(hislip.pack(hislip.ASYNC_INITIALIZE, 0, 4242)) # a session that is not there
        assert hislip.read_message(s)[0] == hislip.FATAL_ERROR
    cl = connect()
    cl.sync.sendall(hislip.pack(99))
    assert hislip.read_message(cl.sync)[0] == hislip.FATAL_ERROR
    sid = cl.session
    cl.close()
    import time
    for _ in range(50):
        if sid not in server.sessions:
            break
        time.sleep(0.05)
    assert sid not in server.sessions

def test_addresses(instrument):  # noqa: F811
    c, _ = instrument
    for text in ("127.0.0.1:0", "0"):
        server = hislip.start(c, text)
        assert server.server_address[0] == "127.0.0.1"
        server.stop()
    with pytest.raises(ValueError, match="--hislip"):
        hislip.start(c, "127.0.0.1:notaport")

def test_a_visa_library_client_talks_to_it(served):
    pyvisa = pytest.importorskip("pyvisa")
    pytest.importorskip("pyvisa_py")
    c, server, _ = served
    rm = pyvisa.ResourceManager("@py")
    inst = rm.open_resource(f"TCPIP0::127.0.0.1::hislip0,{server.server_address[1]}::INSTR")
    try:
        inst.timeout = 5000
        assert inst.query("*IDN?").startswith("pyspecan,")
        inst.write("SENS:FREQ:CENT 2.5e6")
        assert inst.query("SENS:FREQ:CENT?").strip() == "2500000"
        inst.write("BOGUS")
        assert inst.query("SYST:ERR?").startswith("-113")
        inst.clear()
    finally:
        inst.close()
