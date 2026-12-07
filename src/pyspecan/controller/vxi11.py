"""VXI-11 for the SCPI commands: `TCPIP::host::inst0::INSTR` in VISA, with no extra package on this side

    python -m pyspecan -v web -s file ... --vxi11 :1111        # portmapper on 127.0.0.1:1111
    python -m pyspecan -v cui -s live ... --vxi11 0.0.0.0      # reachable from the network: no login, like --scpi

The same commands as `pyspecan.controller.scpi`, over the VXI-11 core channel: ONC-RPC on TCP (record marking, program
0x0607AF) found through a portmapper (program 100000). VISA looks the portmapper up on port 111, which only a
privileged process may bind (run as root, give the interpreter `CAP_NET_BIND_SERVICE`, or lower
`net.ipv4.ip_unprivileged_port_start`): on another port a client has to be told where it is. There is no abort or
interrupt channel (no service requests), no UDP, and the locks are granted but keep nobody out. Prefer HiSLIP
(`pyspecan.controller.hislip`) where the client has it.
"""
import socket
import socketserver
import struct
import threading

from .scpi import Scpi

PMAP_PORT = 111
PMAP_PROG, PMAP_VERS = 100000, 2
CORE_PROG, CORE_VERS = 0x0607AF, 1
IPPROTO_TCP = 6
MAX_RECORD = 1 << 24
MAX_RECV = 1 << 20 # what a device_read can return in one answer

# core channel procedures
CREATE_LINK, DEVICE_WRITE, DEVICE_READ, DEVICE_READSTB, DEVICE_TRIGGER, DEVICE_CLEAR = 10, 11, 12, 13, 14, 15
DEVICE_REMOTE, DEVICE_LOCAL, DEVICE_LOCK, DEVICE_UNLOCK, DEVICE_ENABLE_SRQ, DEVICE_DOCMD = 16, 17, 18, 19, 20, 22
DESTROY_LINK, CREATE_INTR_CHAN, DESTROY_INTR_CHAN = 23, 25, 26

# device errors
NO_ERROR, SYNTAX, NOT_ACCESSIBLE, INVALID_LINK, PARAMETER, UNSUPPORTED = 0, 1, 3, 4, 5, 8
IO_TIMEOUT = 15
END = 8 # the flags of a write that ends the message
REASON_SIZE, REASON_END = 1, 4

class Closed(Exception):
    pass

class Garbage(Exception):
    """Arguments that do not unpack"""

def read_exact(sock: socket.socket, n: int) -> bytes:
    out = bytearray()
    while len(out) < n:
        chunk = sock.recv(n - len(out))
        if not chunk:
            raise Closed()
        out += chunk
    return bytes(out)

def read_record(sock: socket.socket) -> bytes:
    """One RPC message of its fragments (record marking: the top bit of a 4 byte length ends the record)"""
    out = bytearray()
    while True:
        (head,) = struct.unpack(">I", read_exact(sock, 4))
        out += read_exact(sock, head & 0x7FFFFFFF)
        if len(out) > MAX_RECORD:
            raise ValueError("an RPC message that long")
        if head & 0x80000000:
            return bytes(out)

def send_record(sock: socket.socket, data: bytes):
    sock.sendall(struct.pack(">I", 0x80000000 | len(data)) + data)

class Reader:
    """XDR: 4 byte big endian words and opaque data padded to 4 bytes"""
    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def take(self, n: int) -> bytes:
        if self.at + n > len(self.data):
            raise Garbage()
        out = self.data[self.at:self.at + n]
        self.at += n
        return out

    def uint(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def int(self) -> int:
        return struct.unpack(">i", self.take(4))[0]

    def opaque(self) -> bytes:
        n = self.uint()
        out = self.take(n)
        self.take(-n % 4)
        return out

def uint(*values: int) -> bytes:
    return b"".join(struct.pack(">I", v & 0xFFFFFFFF) for v in values)

def opaque(data: bytes) -> bytes:
    return uint(len(data)) + data + b"\0" * (-len(data) % 4)

ACCEPTED, PROG_UNAVAIL, PROG_MISMATCH, PROC_UNAVAIL, GARBAGE_ARGS = 0, 1, 2, 3, 4

def reply(xid: int, status: int = ACCEPTED, body: bytes = b"") -> bytes:
    """An accepted RPC reply (no verifier) with `status` and the results"""
    return uint(xid, 1, 0, 0, 0, status) + body

def serve_rpc(sock: socket.socket, programs: dict):
    """Answer the calls on `sock`: programs is {(prog, vers): {proc: fn(Reader) -> bytes}}, until the peer closes"""
    while True:
        r = Reader(read_record(sock))
        try:
            xid, kind, rpcvers, prog, vers, proc = (r.uint() for _ in range(6))
            for _ in range(2): # credentials and verifier: flavor, opaque body
                r.uint()
                r.opaque()
        except Garbage:
            continue
        if kind != 0:
            continue
        if rpcvers != 2:
            send_record(sock, uint(xid, 1, 1, 0, 2, 2)) # denied: RPC version mismatch, 2..2
            continue
        versions = {v: procs for (p, v), procs in programs.items() if p == prog}
        if not versions:
            send_record(sock, reply(xid, PROG_UNAVAIL))
        elif vers not in versions:
            send_record(sock, reply(xid, PROG_MISMATCH, uint(min(versions), max(versions))))
        elif proc not in versions[vers]:
            send_record(sock, reply(xid, PROC_UNAVAIL))
        else:
            try:
                send_record(sock, reply(xid, ACCEPTED, versions[vers][proc](r)))
            except Garbage:
                send_record(sock, reply(xid, GARBAGE_ARGS))

class Link:
    def __init__(self, lid: int, controller):
        self.id = lid
        self.scpi = Scpi(controller)
        self.outgoing = bytearray() # written, not yet answered
        self.answers = bytearray()  # answered, not yet read
        self.locked = False

class Vxi11Server:
    """The portmapper and the core channel, each on a TCP port of its own"""
    def __init__(self, controller, address: str):
        address = address.strip()
        if address.isdigit(): # just a port
            host, port = "", address
        elif ":" in address:
            host, _, port = address.rpartition(":")
        else: # a host, or nothing
            host, port = address, ""
        host = host or "127.0.0.1"
        self.controller = controller
        self.links: dict[int, Link] = {}
        self.next_link = 1
        self.mutex = threading.Lock()
        self.servers = []
        try:
            self.core = self._listen(host, 0, self.core_connection)
            self.portmap = self._listen(host, int(port) if port else PMAP_PORT, self.portmap_connection)
        except OSError as e:
            self.close()
            hint = " (port 111 needs privileges: give another port, --vxi11 :1111)" if not port and e.errno in (1, 13) else ""
            raise OSError(f"{e}{hint}") from None
        self.server_address = self.portmap.server_address

    def _listen(self, host: str, port: int, serve):
        class Handler(socketserver.BaseRequestHandler):
            def handle(handler):
                handler.request.settimeout(None)
                try:
                    serve(handler.request)
                except (Closed, OSError, ValueError, struct.error):
                    pass
        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True
        server = Server((host, port), Handler)
        self.servers.append(server)
        threading.Thread(target=server.serve_forever, name="vxi11", daemon=True).start()
        return server

    def stop(self):
        self.close()

    def close(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        self.servers = []

    # --- portmapper --- #
    def portmap_connection(self, sock):
        serve_rpc(sock, {(PMAP_PROG, PMAP_VERS): {0: lambda r: b"", 3: self.get_port, 4: self.dump}})

    def get_port(self, r: Reader) -> bytes:
        prog, vers, proto, _ = r.uint(), r.uint(), r.uint(), r.uint()
        return uint(self.core.server_address[1] if (prog, vers, proto) == (CORE_PROG, CORE_VERS, IPPROTO_TCP) else 0)

    def dump(self, r: Reader) -> bytes:
        return uint(1, PMAP_PROG, PMAP_VERS, IPPROTO_TCP, self.portmap.server_address[1],
                    1, CORE_PROG, CORE_VERS, IPPROTO_TCP, self.core.server_address[1], 0)

    # --- core channel --- #
    def core_connection(self, sock):
        mine: set[int] = set() # the links this connection made, closed with it
        procs = {0: lambda r: b"", CREATE_LINK: lambda r: self.create_link(r, mine), DEVICE_WRITE: self.device_write,
                 DEVICE_READ: self.device_read, DEVICE_READSTB: self.read_stb, DEVICE_TRIGGER: self.trigger,
                 DEVICE_CLEAR: self.clear, DEVICE_REMOTE: self.generic, DEVICE_LOCAL: self.generic,
                 DEVICE_LOCK: self.lock, DEVICE_UNLOCK: self.unlock, DEVICE_ENABLE_SRQ: self.enable_srq,
                 DEVICE_DOCMD: self.docmd, DESTROY_LINK: lambda r: self.destroy_link(r, mine),
                 CREATE_INTR_CHAN: lambda r: uint(UNSUPPORTED), DESTROY_INTR_CHAN: lambda r: uint(UNSUPPORTED)}
        try:
            serve_rpc(sock, {(CORE_PROG, CORE_VERS): procs})
        finally:
            with self.mutex:
                for lid in mine:
                    self.links.pop(lid, None)

    def link(self, lid: int) -> Link | None:
        return self.links.get(lid)

    def create_link(self, r: Reader, mine: set) -> bytes:
        r.int(); r.uint(); r.uint() # client id, lock device, lock timeout
        name = r.opaque().decode("ascii", "replace").strip().lower()
        if name not in ("inst0", ""):
            return uint(NOT_ACCESSIBLE, 0, 0, 0)
        with self.mutex:
            lid, self.next_link = self.next_link, self.next_link + 1
            self.links[lid] = Link(lid, self.controller)
        mine.add(lid)
        return uint(NO_ERROR, lid, 0, MAX_RECV) # no abort channel: port 0

    def destroy_link(self, r: Reader, mine: set) -> bytes:
        lid = r.int()
        with self.mutex:
            gone = self.links.pop(lid, None)
        mine.discard(lid)
        return uint(NO_ERROR if gone else INVALID_LINK)

    def device_write(self, r: Reader) -> bytes:
        lid, _, _, flags, data = r.int(), r.uint(), r.uint(), r.uint(), r.opaque()
        link = self.link(lid)
        if link is None:
            return uint(INVALID_LINK, 0)
        link.outgoing += data
        if flags & END:
            text, link.outgoing = bytes(link.outgoing), bytearray()
            for line in text.decode("utf-8", "replace").replace("\r", "").split("\n"):
                line = line.strip()
                if line:
                    answer = link.scpi.execute(line)
                    if answer:
                        link.answers += (answer + "\n").encode()
        return uint(NO_ERROR, len(data))

    def device_read(self, r: Reader) -> bytes:
        lid, size = r.int(), r.uint()
        link = self.link(lid)
        if link is None:
            return uint(INVALID_LINK, 0) + opaque(b"")
        if not link.answers:
            return uint(IO_TIMEOUT, 0) + opaque(b"") # nothing was asked, nothing to wait for
        chunk, link.answers = bytes(link.answers[:size]), link.answers[size:]
        return uint(NO_ERROR, REASON_SIZE if link.answers else REASON_END) + opaque(chunk)

    def read_stb(self, r: Reader) -> bytes:
        link = self.link(r.int())
        if link is None:
            return uint(INVALID_LINK, 0)
        return uint(NO_ERROR, 0x04 if link.scpi.errors else 0) # bit 2: the error queue is not empty

    def trigger(self, r: Reader) -> bytes:
        link = self.link(r.int())
        if link is None:
            return uint(INVALID_LINK)
        link.scpi.execute("*TRG")
        return uint(NO_ERROR)

    def clear(self, r: Reader) -> bytes:
        link = self.link(r.int())
        if link is None:
            return uint(INVALID_LINK)
        link.outgoing.clear()
        link.answers.clear()
        link.scpi.errors.clear()
        return uint(NO_ERROR)

    def generic(self, r: Reader) -> bytes: # remote, local
        return uint(NO_ERROR if self.link(r.int()) else INVALID_LINK)

    def lock(self, r: Reader) -> bytes:
        # one controller, one instrument: a lock is granted and released, it keeps nobody out
        link = self.link(r.int())
        if link is None:
            return uint(INVALID_LINK)
        link.locked = True
        return uint(NO_ERROR)

    def unlock(self, r: Reader) -> bytes:
        link = self.link(r.int())
        if link is None:
            return uint(INVALID_LINK)
        link.locked = False
        return uint(NO_ERROR)

    def enable_srq(self, r: Reader) -> bytes:
        return uint(NO_ERROR if self.link(r.int()) else INVALID_LINK) # accepted, never raised: no interrupt channel

    def docmd(self, r: Reader) -> bytes:
        return uint(UNSUPPORTED) + opaque(b"")

def start(controller, address: str) -> Vxi11Server:
    """Serve VXI-11 for `controller`: the portmapper on host:port, either optional (127.0.0.1:111 by default); ValueError for a bad address"""
    try:
        return Vxi11Server(controller, str(address))
    except (ValueError, OSError) as e:
        raise ValueError(f"--vxi11 {address}: {e}") from None
