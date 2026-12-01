import unittest
from types import SimpleNamespace as Row
from unittest.mock import AsyncMock, Mock, patch

import httpx

from src.config import settings
from src.web.mcp.directory import (DirectoryError, DirectoryPerson, fetch_directory, normalize_directory,
                                   plan_sync, sync_directory)


def user(identifier=1, **changes):
    return {"id": identifier, "email": f"person{identifier}@company.ru",
            "name": {"last": "Иванов", "first": "Иван", "middle": "Иванович"},
            "is_enabled": True, "is_dismissed": False, "is_robot": False} | changes


def employee(**changes):
    return Row(**(dict(id=2, name="Иванов Иван Иванович", email="person1@company.ru", active=True,
                       directory_key=None, directory_names=[], assignment_names=["Ручной вариант"],
                       directory_active=None, directory_synced_at=None) | changes))


class DirectoryClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_pages_and_oauth_header(self):
        requests = []
        def handle(request):
            requests.append(request)
            offset = int(request.url.params["offset"])
            return httpx.Response(200, json={"total": 3, "limit": 2, "offset": offset,
                "items": [user(1), user(2)] if offset == 0 else [user(3)]})
        rows = await fetch_directory("123", "secret", transport=httpx.MockTransport(handle), page_size=2)
        self.assertEqual([row["id"] for row in rows], [1, 2, 3])
        self.assertEqual(requests[0].headers["Authorization"], "OAuth secret")
        self.assertEqual(requests[0].method, "GET")
        self.assertEqual(requests[1].url.params["offset"], "2")

    async def test_partial_and_duplicate_page_abort(self):
        for items in ([user(1)], [user(1), user(1)]):
            transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"total": 3, "limit": 2, "offset": 0, "items": items}))
            with self.assertRaises(DirectoryError):
                await fetch_directory("123", "secret", transport=transport, page_size=2)

    async def test_changing_total_abort(self):
        def handle(request):
            offset = int(request.url.params["offset"])
            return httpx.Response(200, json={"total": 2 if offset == 0 else 3, "limit": 1, "offset": offset, "items": [user(offset + 1)]})
        with self.assertRaises(DirectoryError):
            await fetch_directory("123", "secret", transport=httpx.MockTransport(handle), page_size=1)

    async def test_auth_error_does_not_expose_server_body_or_token(self):
        transport = httpx.MockTransport(lambda r: httpx.Response(403, text="secret from backend"))
        with self.assertRaises(DirectoryError) as error:
            await fetch_directory("123", "secret", transport=transport)
        self.assertIn("directory:read_users", str(error.exception))
        self.assertNotIn("secret", str(error.exception))


class DirectoryPlanTests(unittest.TestCase):
    def people(self, rows):
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]):
            return normalize_directory("123", rows)

    def test_names_and_unique_initials(self):
        people, warnings = self.people([user()])
        self.assertEqual(people[0].name, "Иванов Иван Иванович")
        self.assertIn("Иван Иванович Иванов", people[0].names)
        self.assertIn("Иванов И. И.", people[0].names)
        self.assertEqual(warnings, [])

    def test_ambiguous_initials_not_added(self):
        people, warnings = self.people([user(1), user(2, name={"last": "Иванов", "first": "Игорь", "middle": "Ильич"})])
        self.assertTrue(warnings)
        self.assertFalse(any("Иванов И. И." in row.names for row in people))

    def test_manual_email_match_preserves_id_and_aliases(self):
        existing = employee(active=False)
        people, _ = self.people([user()])
        changes, conflicts = plan_sync([existing], people)
        self.assertFalse(conflicts)
        self.assertIs(changes[0][1], existing)
        self.assertEqual(changes[0][0], "update")
        self.assertEqual(existing.assignment_names, ["Ручной вариант"])
        self.assertFalse(existing.active)

    def test_changed_email_matches_stable_id(self):
        existing = employee(directory_key="123:1")
        people, _ = self.people([user(email="new@company.ru")])
        changes, conflicts = plan_sync([existing], people)
        self.assertFalse(conflicts)
        self.assertIs(changes[0][1], existing)
        self.assertEqual(changes[0][2].email, "new@company.ru")

    def test_email_collision_is_not_merged(self):
        people, _ = self.people([user()])
        changes, conflicts = plan_sync([employee(directory_key="123:999")], people)
        self.assertFalse(changes)
        self.assertTrue(conflicts)

    def test_disabled_dismissed_and_robot_are_not_recipients(self):
        for change in ({"is_enabled": False}, {"is_dismissed": True}, {"is_robot": True}):
            people, _ = self.people([user(**change)])
            self.assertFalse(people[0].enabled)
            self.assertEqual(plan_sync([], people), ([], []))

    def test_foreign_contact_not_used_as_primary_email(self):
        people, warnings = self.people([user(email="", contacts=[{"type": "email", "value": "other@company.ru"}])])
        self.assertFalse(people)
        self.assertTrue(warnings)


class DirectorySyncTests(unittest.IsolatedAsyncioTestCase):
    def session(self, existing):
        session = AsyncMock()
        session.add = Mock()
        result = Mock()
        result.all.return_value = existing
        session.scalars.return_value = result
        return session

    async def test_preview_does_not_mutate_and_apply_preserves_manual_disable(self):
        existing = employee(active=False)
        session = self.session([existing])
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]):
            preview = await sync_directory(session, [user()], "123")
            self.assertFalse(preview["applied"])
            self.assertIsNone(existing.directory_key)
            session.commit.assert_not_awaited()
            result = await sync_directory(session, [user()], "123", apply=True)
            self.assertTrue(result["applied"])
            self.assertEqual(existing.directory_key, "123:1")
            self.assertFalse(existing.active)
            self.assertTrue(existing.directory_active)
            self.assertEqual(existing.assignment_names, ["Ручной вариант"])

    async def test_invalid_imported_address_blocks_only_existing_linked_employee(self):
        existing = employee(directory_key="123:1", directory_active=True)
        session = self.session([existing])
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]):
            preview = await sync_directory(session, [user(email="bad")], "123")
            self.assertEqual(preview["block"], 1)
            self.assertTrue(existing.directory_active)
            await sync_directory(session, [user(email="bad")], "123", apply=True)
            self.assertFalse(existing.directory_active)
            self.assertEqual(existing.email, "person1@company.ru")

    async def test_conflict_aborts_whole_import(self):
        session = self.session([employee(directory_key="123:999")])
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]):
            result = await sync_directory(session, [user(1), user(2)], "123", apply=True)
        self.assertTrue(result["conflicts"])
        self.assertFalse(result["applied"])
        session.add.assert_not_called()
        session.commit.assert_not_awaited()
