"""Short-lived login grants for the Pi's active graphical logind session."""

import asyncio
import ctypes
import os
from pathlib import Path
import secrets
import socket
import struct
import time

SOCKET_PATH = Path("/run/pi-control/desktop-login.sock")
DESKTOP_ORIGIN = "http://127.0.0.1:8080"


def active_graphical_session(pid):
    # Ask logind about the kernel-reported peer PID. SSH clients cannot select
    # a desktop session by setting DISPLAY or XDG_SESSION_ID.
    systemd = ctypes.CDLL("libsystemd.so.0")
    libc = ctypes.CDLL(None)
    session = ctypes.c_char_p()
    kind = ctypes.c_char_p()
    try:
        if systemd.sd_pid_get_session(pid, ctypes.byref(session)) < 0:
            return False
        return (
            systemd.sd_session_is_active(session) > 0
            and systemd.sd_session_is_remote(session) == 0
            and systemd.sd_session_get_type(session, ctypes.byref(kind)) >= 0
            and kind.value in (b"x11", b"wayland")
        )
    finally:
        libc.free(kind)
        libc.free(session)


class DesktopLogin:
    def __init__(self):
        self.tickets = {}
        self.server = None

    async def start(self):
        if os.getenv("PI_DESKTOP_LOGIN") != "1":
            return
        SOCKET_PATH.unlink(missing_ok=True)
        self.server = await asyncio.start_unix_server(self.issue, SOCKET_PATH)
        SOCKET_PATH.chmod(0o600)

    async def stop(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
            self.server = None
            SOCKET_PATH.unlink(missing_ok=True)
        self.tickets.clear()

    async def issue(self, reader, writer):
        try:
            peer = writer.get_extra_info("socket")
            pid, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.getuid() or not active_graphical_session(pid):
                return
            now = time.monotonic()
            self.tickets = {k: expiry for k, expiry in self.tickets.items() if expiry > now}
            ticket = secrets.token_urlsafe(32)
            self.tickets[ticket] = now + 30
            writer.write((ticket + "\n").encode())
            await writer.drain()
        finally:
            writer.close()

    def redeem(self, request, ticket):
        if (not self.server or not request.client or request.client.host != "127.0.0.1"
                or request.headers.getlist("host") != ["127.0.0.1:8080"]
                or request.headers.getlist("origin") != [DESKTOP_ORIGIN]
                or any(h == "forwarded" or h.startswith("x-forwarded-") for h in request.headers)):
            return False
        return self.tickets.pop(ticket, 0) > time.monotonic()


desktop_login = DesktopLogin()
