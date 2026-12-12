"""HiSLIP (IVI-6.1) for the SCPI commands: `TCPIP::host::hislip0::INSTR` in VISA, with no extra package on this side

    python -m pyspecan -v web -s file ... --hislip           # 127.0.0.1:4880
    python -m pyspecan -v cui -s live ... --hislip 0.0.0.0   # reachable from the network: no login, like --scpi

The same commands as `pyspecan.controller.scpi`, over HiSLIP's two connections (a synchronous one for the commands and
their answers, an asynchronous one for status, locks and device clear). Protocol version 1.0 in synchronized mode: every
message gets its answer before the next is read, there is no overlap, no secure connection and no service requests. It
is the controller's own methods under its lock, as the raw socket is, and it has no login either.
"""
import random
import socket
import socketserver
import struct
import threading
from typing import cast

from .scpi import Scpi

PORT = 4880
VERSION = 0x0100
VENDOR = b"pS"   # a two letter vendor id: pyspecan
MAX_MESSAGE = 1 << 24

# message types
INITIALIZE, INITIALIZE_RESPONSE, FATAL_ERROR, ERROR = 0, 1, 2, 3
ASYNC_LOCK, ASYNC_LOCK_RESPONSE, DATA, DATA_END = 4, 5, 6, 7
DEVICE_CLEAR_COMPLETE, DEVICE_CLEAR_ACK = 8, 9
ASYNC_REMOTE_LOCAL, ASYNC_REMOTE_LOCAL_RESPONSE, TRIGGER = 10, 11, 12
ASYNC_MAX_SIZE, ASYNC_MAX_SIZE_RESPONSE, ASYNC_INITIALIZE, ASYNC_INITIALIZE_RESPONSE = 15, 16, 17, 18
ASYNC_DEVICE_CLEAR, ASYNC_STATUS_QUERY, ASYNC_STATUS_RESPONSE, ASYNC_DEVICE_CLEAR_ACK = 19, 21, 22, 23
ASYNC_LOCK_INFO, ASYNC_LOCK_INFO_RESPONSE = 24, 25

HEADER = struct.Struct(">2sBBIQ") # "HS", type, control code, message parameter, payload length

def pack(kind: int, control: int = 0, param: int = 0, payload: bytes = b"") -> bytes:
    return HEADER.pack(b"HS", kind, control, param & 0xFFFFFFFF, len(payload)) + payload

class Closed(Exception):
    pass

def read_exact(sock: socket.socket, n: int) -> bytes:
    out = bytearray()
    while len(out) < n:
        chunk = sock.recv(n - len(out))
        if not chunk:
            raise Closed()
        out += chunk
    return bytes(out)

def read_message(sock: socket.socket) -> tuple[int, int, int, bytes]:
    """(type, control code, parameter, payload) of the next message, ValueError for one that is not HiSLIP or too long"""
    prologue, kind, control, param, length = HEADER.unpack(read_exact(sock, HEADER.size))
    if prologue != b"HS":
        raise ValueError("not a HiSLIP message")
    if length > MAX_MESSAGE:
        raise ValueError(f"a message of {length} bytes is over the {MAX_MESSAGE} this server takes")
    return kind, control, param, read_exact(sock, length) if length else b""

class Session:
    def __init__(self, sid: int, controller):
        self.id = sid
        self.scpi = Scpi(controller)
        self.async_sock: socket.socket | None = None
        self.lock_holder: bool = False

class HislipServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, controller, address: str):
        address = address.strip()
        if address.isdigit(): # just a port
            host, port = "", address
        elif ":" in address:
            host, _, port = address.rpartition(":")
        else: # a host, or nothing
            host, port = address, ""
        super().__init__((host or "127.0.0.1", int(port) if port else PORT), _Handler)
        self.controller = controller
        self.sessions: dict[int, Session] = {}
        self.mutex = threading.Lock()
        self.thread = threading.Thread(target=self.serve_forever, name="hislip", daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.shutdown()
        self.server_close()

    def new_session(self) -> Session:
        with self.mutex:
            while True:
                sid = random.randrange(1, 0xFFFF)
                if sid not in self.sessions:
                    break
            self.sessions[sid] = Session(sid, self.controller)
            return self.sessions[sid]

class _Handler(socketserver.BaseRequestHandler):
    @property
    def hislip(self) -> "HislipServer":
        """`server`, as the HislipServer it is (socketserver types it as a BaseServer)"""
        return cast("HislipServer", self.server)

    def handle(self):
        sock = self.request
        sock.settimeout(None)
        try:
            kind, control, param, payload = read_message(sock)
            if kind == INITIALIZE:
                self.sync(sock, payload)
            elif kind == ASYNC_INITIALIZE:
                self.asynchronous(sock, param & 0xFFFF)
            else:
                sock.sendall(pack(FATAL_ERROR, 1, 0, b"expected Initialize or AsyncInitialize"))
        except (Closed, OSError):
            pass
        except ValueError as e:
            try:
                sock.sendall(pack(FATAL_ERROR, 0, 0, str(e).encode()))
            except OSError:
                pass

    # --- the synchronous channel: commands and answers --- #
    def sync(self, sock, sub_address: bytes):
        name = sub_address.decode("ascii", "replace").strip().lower()
        if name not in ("hislip0", "inst0", ""):
            sock.sendall(pack(FATAL_ERROR, 3, 0, f"unknown sub-address {name!r}: hislip0".encode())) # 3: invalid initialization
            return
        session = self.hislip.new_session()
        sock.sendall(pack(INITIALIZE_RESPONSE, 0, (VERSION << 16) | session.id)) # control 0: synchronized mode
        buf = bytearray()
        last_id = 0xFFFFFF00
        try:
            while True:
                kind, control, param, payload = read_message(sock)
                if kind in (DATA, DATA_END):
                    buf += payload
                    last_id = param
                    if kind == DATA_END:
                        self.execute(sock, session, bytes(buf), last_id)
                        buf.clear()
                elif kind == TRIGGER:
                    session.scpi.execute("*TRG")
                elif kind == DEVICE_CLEAR_COMPLETE:
                    buf.clear()
                    session.scpi.errors.clear()
                    sock.sendall(pack(DEVICE_CLEAR_ACK, 0))
                else:
                    sock.sendall(pack(FATAL_ERROR, 1, 0, f"unexpected message type {kind} on the synchronous channel".encode()))
                    return
        finally:
            with self.hislip.mutex:
                self.hislip.sessions.pop(session.id, None)

    def execute(self, sock, session: Session, text: bytes, message_id: int):
        for line in text.decode("utf-8", "replace").replace("\r", "").split("\n"):
            line = line.strip()
            if not line:
                continue
            answer = session.scpi.execute(line)
            if answer:
                data = (answer + "\n").encode()
                for i in range(0, len(data), MAX_MESSAGE):
                    chunk = data[i:i + MAX_MESSAGE]
                    last = i + MAX_MESSAGE >= len(data)
                    sock.sendall(pack(DATA_END if last else DATA, 0, message_id, chunk))

    # --- the asynchronous channel: status, locks, device clear --- #
    def asynchronous(self, sock, sid: int):
        session = self.hislip.sessions.get(sid)
        if session is None:
            sock.sendall(pack(FATAL_ERROR, 3, 0, b"no such session"))
            return
        session.async_sock = sock
        sock.sendall(pack(ASYNC_INITIALIZE_RESPONSE, 0, int.from_bytes(VENDOR, "big")))
        while True:
            kind, control, param, payload = read_message(sock)
            if kind == ASYNC_MAX_SIZE:
                sock.sendall(pack(ASYNC_MAX_SIZE_RESPONSE, 0, 0, struct.pack(">Q", MAX_MESSAGE)))
            elif kind == ASYNC_STATUS_QUERY:
                stb = 0x04 if session.scpi.errors else 0 # bit 2: the error queue is not empty
                sock.sendall(pack(ASYNC_STATUS_RESPONSE, stb, 0))
            elif kind == ASYNC_LOCK:
                # one controller, one instrument: a lock is granted and released, it keeps nobody out
                session.lock_holder = control == 1
                sock.sendall(pack(ASYNC_LOCK_RESPONSE, 1, 0))
            elif kind == ASYNC_LOCK_INFO:
                sock.sendall(pack(ASYNC_LOCK_INFO_RESPONSE, int(session.lock_holder), len(self.hislip.sessions)))
            elif kind == ASYNC_REMOTE_LOCAL:
                sock.sendall(pack(ASYNC_REMOTE_LOCAL_RESPONSE, 0, 0))
            elif kind == ASYNC_DEVICE_CLEAR:
                sock.sendall(pack(ASYNC_DEVICE_CLEAR_ACK, 0, 0)) # the client finishes it on the synchronous channel
            else:
                sock.sendall(pack(FATAL_ERROR, 1, 0, f"unexpected message type {kind} on the asynchronous channel".encode()))
                return

def start(controller, address: str) -> HislipServer:
    """Serve HiSLIP for `controller` on host:port, either optional (127.0.0.1:4880 by default); ValueError for a bad address"""
    try:
        server = HislipServer(controller, str(address))
    except (ValueError, OSError) as e:
        raise ValueError(f"--hislip {address}: {e}") from None
    return server.start()
