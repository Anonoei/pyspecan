"""Tell systemd how the service is doing (`Type=notify`): the sd_notify protocol, a datagram to $NOTIFY_SOCKET, no library.
Without systemd (no $NOTIFY_SOCKET) every call does nothing"""
import socket

from .._env import get as env_get


def notify(state: str) -> bool:
    """Send `state` ("READY=1", "STOPPING=1", "STATUS=text"); False when there is no systemd to tell or it did not take it"""
    path = env_get("NOTIFY_SOCKET")
    if not path or path[0] not in "/@":
        return False
    if path[0] == "@": # an abstract socket
        path = "\0" + path[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(path)
            s.sendall(state.encode())
    except OSError:
        return False
    return True
