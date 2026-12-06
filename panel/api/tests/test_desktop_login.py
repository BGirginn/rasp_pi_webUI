import os
import struct
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import desktop_login as desktop


def request(peer="127.0.0.1", host="127.0.0.1:8080", origin=desktop.DESKTOP_ORIGIN, **extra):
    class Headers(dict):
        def getlist(self, key):
            return [self[key]] if key in self else []

    return SimpleNamespace(client=SimpleNamespace(host=peer),
                           headers=Headers(host=host, origin=origin, **extra))


class TestDesktopLogin(unittest.IsolatedAsyncioTestCase):
    def test_exchange_is_direct_and_single_use(self):
        service = desktop.DesktopLogin()
        service.server = Mock()
        service.tickets["abc"] = time.monotonic() + 30
        for invalid in [
            request(peer="192.168.1.5"), request(host="panel.local"),
            request(origin="https://panel.local"), request(**{"x-forwarded-for": "127.0.0.1"}),
            request(forwarded="for=127.0.0.1"),
        ]:
            self.assertFalse(service.redeem(invalid, "abc"))
        self.assertTrue(service.redeem(request(), "abc"))
        self.assertFalse(service.redeem(request(), "abc"))

    def test_expired_or_disabled(self):
        service = desktop.DesktopLogin()
        service.tickets["abc"] = time.monotonic() + 30
        self.assertFalse(service.redeem(request(), "abc"))
        service.server = Mock()
        service.tickets["abc"] = time.monotonic() - 1
        self.assertFalse(service.redeem(request(), "abc"))

    async def test_socket_checks_peer(self):
        for uid, active, allowed in [
            (os.getuid(), True, True), (os.getuid(), False, False), (os.getuid() + 1, True, False),
        ]:
            writer = Mock()
            writer.drain = AsyncMock()
            writer.get_extra_info.return_value.getsockopt.return_value = struct.pack("3i", 42, uid, 1)
            service = desktop.DesktopLogin()
            with patch.object(desktop.socket, "SO_PEERCRED", 17, create=True), patch.object(
                desktop, "active_graphical_session", side_effect=lambda pid: active and pid == 42
            ):
                await service.issue(None, writer)
            self.assertEqual(bool(service.tickets), allowed)
            self.assertEqual(writer.write.called, allowed)

    async def test_session_lifecycle(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import aiosqlite
        import httpx
        from fastapi import FastAPI
        from db.migrations import run_migrations
        from routers import auth

        app = FastAPI()
        app.include_router(auth.router, prefix="/api/auth")
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 54321))
        with TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "control.db")
            await run_migrations(db_path)
            async with aiosqlite.connect(db_path) as db, httpx.AsyncClient(
                transport=transport, base_url=desktop.DESKTOP_ORIGIN,
                headers={"Origin": desktop.DESKTOP_ORIGIN},
            ) as client:
                service = desktop.DesktopLogin()
                service.server = Mock()
                service.tickets["grant"] = time.monotonic() + 30
                with patch.object(auth, "desktop_login", service), patch.object(
                    auth, "get_control_db", AsyncMock(return_value=db)
                ), patch.object(auth.settings.__class__, "get_jwt_secret", return_value="test-secret"):
                    res = await client.post("/api/auth/desktop", json={"ticket": "grant"})
                    self.assertEqual(res.status_code, 200, res.text)
                    self.assertEqual(res.json()["user"]["username"], "admin")
                    self.assertIn("HttpOnly", res.headers["set-cookie"])
                    replay = await client.post("/api/auth/desktop", json={"ticket": "grant"})
                    self.assertEqual(replay.status_code, 403)
                    refresh = await client.post("/api/auth/refresh")
                    self.assertEqual(refresh.status_code, 200)
                    client.headers["Authorization"] = "Bearer " + refresh.json()["access_token"]
                    self.assertEqual((await client.get("/api/auth/me")).status_code, 200)
                    self.assertEqual((await client.post("/api/auth/logout")).status_code, 200)
                    self.assertEqual((await client.post("/api/auth/refresh")).status_code, 401)
                    cursor = await db.execute("SELECT COUNT(*) FROM audit_log WHERE action='desktop_login'")
                    self.assertEqual((await cursor.fetchone())[0], 1)
