"""VXI-11: an RPC client written from the spec, and a VISA library's, against the server on real sockets"""
import gc
import socket
import time

import pytest

from pyspecan.controller import vxi11
from test_controller import FS, Recorder, capture  # noqa: F401
from test_scpi import instrument  # noqa: F401

CORE = vxi11.CORE_PROG

class Rpc:
    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.xid = 0

    def call(self, prog, vers, proc, body=b""):
        """(accept status, reader at the results) of a call"""
        self.xid += 1
        vxi11.send_record(self.sock, vxi11.uint(self.xid, 0, 2, prog, vers, proc, 0, 0, 0, 0) + body)
        r = vxi11.Reader(vxi11.read_record(self.sock))
        assert r.uint() == self.xid and r.uint() == 1 and r.uint() == 0 # a reply, accepted
        r.uint(); r.opaque() # the verifier
        return r.uint(), r

    def core(self, proc, *words, data=None):
        """The device error (and the reader after it) of a core channel call"""
        status, r = self.call(CORE, 1, proc, vxi11.uint(*words) + (vxi11.opaque(data) if data is not None else b""))
        assert status == vxi11.ACCEPTED
        return r.uint(), r

    def close(self):
        self.sock.close()

@pytest.fixture
def served(instrument):  # noqa: F811
    gc.collect() # a tk object left by an earlier test must not be freed from a server thread
    c, s = instrument
    server = vxi11.start(c, "127.0.0.1:0")
    clients = []
    def connect(port):
        cl = Rpc(port)
        clients.append(cl)
        return cl
    yield c, server, connect
    for cl in clients:
        cl.close()
    server.stop()

def connect_core(server, connect):
    pm = connect(server.server_address[1])
    status, r = pm.call(vxi11.PMAP_PROG, vxi11.PMAP_VERS, 3, vxi11.uint(CORE, vxi11.CORE_VERS, 6, 0))
    port = r.uint() # GETPORT: the port is the result
    assert status == 0 and port == server.core.server_address[1]
    return connect(port)

def link(cl, device=b"inst0"):
    error, r = cl.core(vxi11.CREATE_LINK, 7, 0, 0, data=device)
    return error, r.uint()

def write(cl, lid, text, flags=vxi11.END):
    error, r = cl.core(vxi11.DEVICE_WRITE, lid, 1000, 0, flags, data=text.encode() + b"\n")
    assert error == 0 and r.uint() == len(text) + 1

def read(cl, lid, size=4096):
    error, r = cl.core(vxi11.DEVICE_READ, lid, size, 1000, 0, 0, 0)
    reason = r.uint()
    return error, reason, r.opaque().decode()

def test_the_portmapper_finds_the_core_channel_and_answers_queries(served):
    c, server, connect = served
    pm = connect(server.server_address[1])
    assert pm.call(vxi11.PMAP_PROG, vxi11.PMAP_VERS, 0)[0] == 0
    assert pm.call(vxi11.PMAP_PROG, vxi11.PMAP_VERS, 3, vxi11.uint(1, 1, 6, 0))[1].uint() == 0 # an unknown program: port 0
    cl = connect_core(server, connect)
    error, lid = link(cl)
    assert error == 0 and lid in server.links
    write(cl, lid, "*IDN?")
    error, reason, text = read(cl, lid)
    assert error == 0 and reason == vxi11.REASON_END and text.startswith("pyspecan,")
    write(cl, lid, "SENS:FREQ:CENT 2.5e6")
    write(cl, lid, "SENS:FREQ:CENT?")
    assert read(cl, lid)[2].strip() == "2500000" and c.model.get_cf() == 2.5e6
    write(cl, lid, "*IDN?") # a long answer is read in pieces
    error, reason, text = read(cl, lid, 4)
    assert reason == vxi11.REASON_SIZE and len(text) == 4

def test_status_trigger_clear_and_locks(served):
    c, server, connect = served
    cl = connect_core(server, connect)
    _, lid = link(cl)
    write(cl, lid, "BOGUS")
    error, r = cl.core(vxi11.DEVICE_READSTB, lid, 0, 0, 1000)
    assert error == 0 and r.uint() == 0x04
    assert cl.core(vxi11.DEVICE_CLEAR, lid, 0, 0, 1000)[0] == 0
    assert cl.core(vxi11.DEVICE_READSTB, lid, 0, 0, 1000)[1].uint() == 0
    for proc, words in ((vxi11.DEVICE_TRIGGER, (lid, 0, 0, 1000)), (vxi11.DEVICE_LOCK, (lid, 0, 0)),
                        (vxi11.DEVICE_UNLOCK, (lid,)), (vxi11.DEVICE_REMOTE, (lid, 0, 0, 1000)),
                        (vxi11.DEVICE_LOCAL, (lid, 0, 0, 1000))):
        assert cl.core(proc, *words)[0] == 0
    assert cl.core(vxi11.CREATE_INTR_CHAN, 0, 0, 0, 0, 0)[0] == vxi11.UNSUPPORTED

def test_bad_calls_and_links_are_answered_not_fatal(served):
    c, server, connect = served
    cl = connect_core(server, connect)
    assert link(cl, b"gpib0")[0] == vxi11.NOT_ACCESSIBLE
    assert cl.core(vxi11.DEVICE_READSTB, 99, 0, 0, 0)[0] == vxi11.INVALID_LINK
    _, lid = link(cl)
    assert read(cl, lid)[0] == vxi11.IO_TIMEOUT # nothing was asked
    # an unknown program, a wrong version, an unknown procedure, arguments that are too short
    pm = connect(server.server_address[1])
    assert pm.call(12345, 1, 0)[0] == vxi11.PROG_UNAVAIL
    assert cl.call(CORE, 2, 0)[0] == vxi11.PROG_MISMATCH
    assert cl.call(CORE, 1, 99)[0] == vxi11.PROC_UNAVAIL
    assert cl.call(CORE, 1, vxi11.DEVICE_WRITE, b"\0\0")[0] == vxi11.GARBAGE_ARGS
    assert cl.core(vxi11.DESTROY_LINK, lid)[0] == 0 and lid not in server.links
    assert cl.core(vxi11.DESTROY_LINK, lid)[0] == vxi11.INVALID_LINK

def test_links_go_with_their_connection(served):
    c, server, connect = served
    cl = connect_core(server, connect)
    _, lid = link(cl)
    cl.close()
    for _ in range(100):
        if lid not in server.links:
            break
        time.sleep(0.02)
    assert lid not in server.links

def test_addresses(instrument):  # noqa: F811
    c, s = instrument
    for bad in ("localhost:x", "999.1.1.1:1"):
        with pytest.raises(ValueError, match="--vxi11"):
            vxi11.start(c, bad)

def test_a_visa_library_client_talks_to_it(served, monkeypatch):
    pyvisa = pytest.importorskip("pyvisa")
    pytest.importorskip("pyvisa_py")
    from pyvisa_py.protocols import rpc
    c, server, _ = served
    monkeypatch.setattr(rpc, "PMAP_PORT", server.server_address[1]) # VISA looks on 111
    rm = pyvisa.ResourceManager("@py")
    inst = rm.open_resource("TCPIP0::127.0.0.1::inst0::INSTR")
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
