import hashlib
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from starlette.applications import Starlette
from starlette.routing import Mount

from src.parser.megapolis.megapolis_client import ClientMP
from src.shared.database import db_helper
from src.web.mcp import server
from src.web.mcp.mcp_models import AccessToken
from src.web.megapolis.service import MegapolisError, collect_snapshot, read_fields, read_objects
from src.web.users.users_models import User


def source_client(*, duplicate=False):
    def handle(request):
        if request.url.path == "/ext/v2/fields":
            return httpx.Response(200, json={"fields": [{"id": "929", "caption": "Показатель"}]})
        assert request.url.path == "/ext/v2/objects"
        offset, limit = (int(request.url.params[key]) for key in ("offset", "limit"))
        rows = [
            {"plan_object_id": 42, "name": "Школа", "fields": {"929": ""}},
            {"plan_object_id": 42 if duplicate else 43, "name": "Сад", "fields": {"929": "значение"}},
        ]
        return httpx.Response(200, json={"total": len(rows), "offset": offset,
                                         "max_updated_at": "2026-01-02T03:04:05Z", "items": rows[offset:offset + limit]})

    async_client = httpx.AsyncClient
    with patch.object(httpx, "AsyncClient", side_effect=lambda **kw: async_client(transport=httpx.MockTransport(handle), **kw)):
        return ClientMP("https://megapolis.example", "test-token")


class MegapolisSnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def test_paginated_collect_and_read(self):
        client = source_client()
        self.addAsyncCleanup(client.aclose)
        snapshot = await collect_snapshot(client, page_size=1)
        snapshot.id = 7
        snapshot.collected_at = datetime.now(timezone.utc)
        self.assertEqual([row["plan_object_id"] for row in snapshot.objects], [42, 43])
        self.assertEqual(read_fields(snapshot, "показатель", 1)["fields"][0]["id"], "929")
        result = read_objects(snapshot, "школа", None, ["929", "999"], 1)
        self.assertEqual(result["snapshot_id"], 7)
        self.assertEqual(result["objects"][0]["fields"], {"929": "", "999": None})

    async def test_duplicate_object_on_later_page_rejects_snapshot(self):
        client = source_client(duplicate=True)
        self.addAsyncCleanup(client.aclose)
        with self.assertRaisesRegex(MegapolisError, "повторяется ID"):
            await collect_snapshot(client, page_size=1)

    async def test_scoped_user_cannot_refresh_or_read_registry(self):
        with patch.object(server, "authenticated_actor", new_callable=AsyncMock,
                          return_value=(SimpleNamespace(role="manager"), False)), \
             patch.object(server, "refresh_snapshot", new_callable=AsyncMock) as refresh, \
             patch.object(server, "load_snapshot", new_callable=AsyncMock) as load:
            for tool in (server.refresh_megapolis_snapshot, server.get_megapolis_objects, server.get_megapolis_fields):
                with self.assertRaisesRegex(ValueError, "администратору и руководству"):
                    await tool(None)
            with self.assertRaisesRegex(ValueError, "администратору и руководству"):
                await server.find_projects(None, query="МЕГАПОЛИС:")
            refresh.assert_not_awaited()
            load.assert_not_awaited()


@unittest.skipUnless(os.environ.get("ISUP_TEST_POSTGRES") == "1", "Требуется одноразовый PostgreSQL из scripts/check.sh")
class MegapolisPublicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_refresh_leaves_complete_snapshot_available_to_mcp(self):
        self.addAsyncCleanup(db_helper.engine.dispose)
        token = "megapolis-test-token-" * 2
        async with db_helper.session_factory.begin() as session:
            user = User(yandex_id="megapolis-test", email="test@example.org", name="Тест", role="admin")
            session.add(user)
            await session.flush()
            session.add(AccessToken(user_id=user.id, token_hash=hashlib.sha256(token.encode()).hexdigest(),
                                    label="Тест МЕГАПОЛИС", expires_at=datetime.now(timezone.utc) + timedelta(days=1)))

        app = Starlette(routes=[Mount("/integrations", app=server.mcp_app)])
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
        with patch("src.web.megapolis.service.configured_client", side_effect=[source_client(), source_client(duplicate=True)]), \
             patch.object(server.mcp.settings.transport_security, "allowed_hosts", ["localhost:*"]):
            async with server.mcp.session_manager.run(), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000", headers=headers,
            ) as client:
                async def call(request_id, name, **arguments):
                    response = await client.post("/integrations/mcp", json={
                        "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                        "params": {"name": name, "arguments": arguments},
                    })
                    self.assertEqual(response.status_code, 200, response.text)
                    return response.json()["result"]

                def payload(result):
                    self.assertFalse(result.get("isError"), result)
                    return json.loads(result["content"][0]["text"])

                published = payload(await call(1, "refresh_megapolis_snapshot"))
                self.assertTrue((await call(2, "refresh_megapolis_snapshot"))["isError"])
                result = payload(await call(3, "get_megapolis_objects", plan_object_id=42))
                fields = payload(await call(4, "get_megapolis_fields", snapshot_id=published["snapshot_id"]))
                fallback = payload(await call(5, "find_projects", query="МЕГАПОЛИС: школа"))
                self.assertEqual(fallback["snapshot_id"], published["snapshot_id"])
                self.assertEqual([row["plan_object_id"] for row in fallback["objects"]], [42])
                self.assertEqual(payload(await call(6, "find_projects", query="МЕГАПОЛИС: 42")), result)
            self.assertEqual(result["snapshot_id"], published["snapshot_id"])
            self.assertEqual(result["objects"][0]["fields"], {"929": ""})
            self.assertEqual(fields["fields"][0]["id"], "929")
