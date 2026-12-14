"""WebSocket client management"""
import asyncio
import itertools
import json
import time
from dataclasses import dataclass, field

from fastapi import WebSocket

from ... import settings


@dataclass
class Client:
    """One connected page: its socket, what it has in flight, and the messages waiting to be written to it"""
    id: int
    socket: WebSocket
    peer: str                     # its address
    since: float = field(default_factory=time.monotonic) # when it connected
    in_flight: int = 0            # frames sent that it has not acknowledged
    last_ack: float = field(default_factory=time.monotonic)
    last_seq: int = -1            # the last frame sent to it
    visible: bool = True
    joined: bool = True           # has its first, whole state queued: until then it gets no broadcast
    queue: asyncio.Queue = field(default_factory=asyncio.Queue) # (message, future of the write or None)
    task: asyncio.Task | None = None

class WebSocketManager:
    """Connected clients. Frames are flow controlled: the browser acknowledges every frame it has
    drawn, and a client that is still busy with earlier ones is skipped instead of queued behind.
    Without that, a slow client (big images) lags further and further behind, and everything else
    sent to it (a layout change, an error) waits behind the backlog.

    Messages are encoded once, on the publishing thread, and the same bytes go to every client. A frame
    comes in two variants (see `wire`): `lean` leaves out the x arrays that did not change since the previous
    frame, so only a client that got the previous frame may have it, the others get `full`.
    A client whose page is hidden (a background tab) gets no frames at all."""
    def __init__(self, parent):
        self.parent = parent
        self.log = parent.log
        self.clients: dict[int, Client] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        self._ids = itertools.count()
        self.published = 0                   # frames published so far, also ones nobody got
        self.states = 0                      # other messages published so far (states, errors)

    async def connect(self, websocket: WebSocket, joining: bool = False) -> int:
        """Take a socket in. `joining`: it gets no broadcast before `join` has sent it the state"""
        await websocket.accept()
        self.loop = asyncio.get_running_loop()
        c = getattr(websocket, "client", None)
        peer = f"{c.host}:{c.port}" if c is not None else "?"
        client = Client(next(self._ids), websocket, peer, joined=not joining)
        client.task = asyncio.create_task(self._sender(client))
        self.clients[client.id] = client
        headers = getattr(websocket, "headers", None)
        agent = headers.get("user-agent", "") if headers is not None else ""
        self.log.info("client %s connected from %s (%d connected)", client.id, peer, len(self.clients))
        self.log.debug("client %s: %s", client.id, agent or "no user agent")
        return client.id

    def disconnect(self, client_id: int):
        client = self.clients.pop(client_id, None)
        if client is None:
            return
        if client.task is not None and client.task is not asyncio.current_task():
            client.task.cancel()
        while not client.queue.empty(): # whoever waits for a send is told it did not happen
            _, done = client.queue.get_nowait()
            if done is not None and not done.done():
                done.set_result(False)
            client.queue.task_done()
        self.log.info("client %s (%s) disconnected after %.0f s (%d connected)", client_id, client.peer,
                      time.monotonic() - client.since, len(self.clients))

    def ack(self, client_id: int):
        """The client drew a frame"""
        client = self.clients.get(client_id)
        if client is not None:
            client.in_flight = max(0, client.in_flight - 1)
            client.last_ack = time.monotonic()

    def set_visible(self, client_id: int, visible: bool):
        client = self.clients.get(client_id)
        if client is not None:
            if client.visible != bool(visible):
                self.log.debug("client %s %s", client_id, "is shown" if visible else "is hidden (gets no frames)")
            client.visible = bool(visible)
            if visible: # back from the background: whatever it had in flight was never drawn
                client.in_flight = 0
                client.last_ack = time.monotonic()

    def watching(self) -> bool:
        """Some client shows frames"""
        return any(c.visible for c in self.clients.values())

    @staticmethod
    def _takes_frames(client: "Client") -> bool:
        """The client shows frames and has not too many in flight (or stopped acknowledging: it is sent to again)"""
        return client.joined and client.visible and (client.in_flight < settings.web_websocket.MAX_IN_FLIGHT or time.monotonic() - client.last_ack >= settings.web_websocket.STALL)

    def ready(self) -> bool:
        """Some client would take a frame now: when none does, nothing is worth encoding"""
        return any(self._takes_frames(c) for c in self.clients.values())

    def lean_useful(self) -> bool:
        """Some client that would take a frame got the one before it: only that one can use the lean variant"""
        return any(self._takes_frames(c) and c.last_seq == self.published for c in self.clients.values())

    def full_needed(self) -> bool:
        """Some client that would take a frame missed the one before it: it needs the full variant"""
        return any(self._takes_frames(c) and c.last_seq != self.published for c in self.clients.values())

    async def _sender(self, client: "Client"):
        """Writes a client's messages in order: a client slow to take them delays only itself"""
        while True:
            message, done = await client.queue.get()
            ok = False
            try:
                if isinstance(message, bytes):
                    await client.socket.send_bytes(message)
                elif isinstance(message, str):
                    await client.socket.send_text(message)
                else:
                    await client.socket.send_json(message)
                ok = True
            except Exception as e: # client went away mid-send
                self.log.debug("client %s: send failed: %s", client.id, e)
            finally:
                client.queue.task_done()
                if done is not None and not done.done():
                    done.set_result(ok)
            if not ok:
                self.disconnect(client.id)
                return

    async def send(self, client_id: int, message: dict | bytes) -> bool:
        """Send to one client, False when it is gone (closed mid-send, or dropped by a broadcast already)"""
        client = self.clients.get(client_id)
        if client is None:
            return False
        done = asyncio.get_running_loop().create_future()
        client.queue.put_nowait((message, done))
        return await done

    async def drain(self):
        """Wait until every client has been written everything queued for it"""
        for client in list(self.clients.values()):
            await client.queue.join()

    async def broadcast(self, data: str | bytes | None, frame=False, seq=0, lean: bytes | None = None):
        """Queue `data` for the clients; a frame only for those that show frames and are not behind"""
        for client in list(self.clients.values()):
            if not client.joined:
                continue
            out = data
            if frame:
                if not client.visible:
                    continue
                if client.in_flight >= settings.web_websocket.MAX_IN_FLIGHT:
                    if time.monotonic() - client.last_ack < settings.web_websocket.STALL:
                        continue # still busy, this frame is skipped
                    self.log.debug("client %s stopped acknowledging frames, sending again", client.id)
                    client.in_flight = 0 # it stopped acknowledging, don't starve it
                out = lean if lean is not None and client.last_seq == seq - 1 else data
                if out is None:
                    continue # it needs a full frame and this one has none: the next does
                client.in_flight += 1
                client.last_seq = seq
            client.queue.put_nowait((out, None))

    async def join(self, client_id: int, state: bytes):
        """Send a new client its whole state; what is published from here on follows it"""
        client = self.clients.get(client_id)
        if client is not None:
            client.queue.put_nowait((state, None))
            client.joined = True

    def publish(self, message: dict | str | bytes | None, frame=False, lean: bytes | None = None):
        """Thread-safe broadcast, for use outside the event loop. The message is encoded here, once.
        `frame` messages are flow controlled, `lean` is the variant for clients that got the previous frame"""
        if frame:
            self.published += 1 # counts every published frame, also ones nobody gets
        else:
            self.states += 1
        seq = self.published if frame else 0
        if self.loop is None or not self.clients:
            return
        data = json.dumps(message, separators=(",", ":")) if isinstance(message, dict) else message
        asyncio.run_coroutine_threadsafe(self.broadcast(data, frame, seq, lean), self.loop)
