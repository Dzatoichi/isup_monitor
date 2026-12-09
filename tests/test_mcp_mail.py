"""Проверки границ доступа, почтовых побочных действий и MCP без реальной отправки."""
import unittest
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace as Row
from unittest.mock import AsyncMock, Mock, patch

import httpx
from starlette.applications import Starlette
from starlette.routing import Mount

from src.config import settings
from src.web.mcp.mail import corporate_email, submit_mail
from src.web.mcp.mcp_service import (manager_matches, send_report, check_report_scope,
                                select_reports, snapshot_changes, prepare_report)


class MailRulesTests(unittest.TestCase):
    def test_registry_recipient_does_not_need_assignments(self):
        employee = Row(name="Лаевский", assignment_names=[])
        reports = [(53, 1, {"Руководитель проекта": "Волков В. В."}),
                   (53, 2, {"Руководитель проекта": None})]
        self.assertEqual(select_reports(reports, employee, "employee"), [])
        self.assertEqual([n for n, _ in select_reports(reports, employee, "registry")], [1, 2])

    def test_registry_scope_requires_leadership(self):
        for role in ("admin", "leadership"):
            check_report_scope(Row(role=role), "registry")
        for role in ("analyst", "manager", "deputy", "guest"):
            with self.assertRaises(ValueError):
                check_report_scope(Row(role=role), "registry")
        with self.assertRaises(ValueError):
            check_report_scope(Row(role="admin"), "all")

    def test_only_explicit_name_aliases_match(self):
        self.assertTrue(manager_matches("Волков В. В.", ["Волков В.В."]))
        self.assertFalse(manager_matches("Волков В. В.", ["Волков Василий Владимирович"]))
        self.assertFalse(manager_matches("Петров И. И.", ["Иванов И. И."]))

    def test_email_domain_and_header_injection(self):
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]):
            self.assertEqual(corporate_email("USER@company.ru"), "user@company.ru")
            for address in ("user@other.ru", "user@company.ru.evil.ru", "a@company.ru\nBcc: b@company.ru", "a@company.ru,b@company.ru"):
                with self.assertRaises(ValueError):
                    corporate_email(address)

    def test_disabled_mail_never_connects(self):
        with patch.object(settings, "MAIL_ENABLED", False), patch("smtplib.SMTP_SSL") as smtp:
            with self.assertRaises(ValueError):
                submit_mail("user@company.ru", "Тема", "Текст", "id")
            smtp.assert_not_called()



class SendTests(unittest.IsolatedAsyncioTestCase):
    async def test_preparation_changes_text_but_reuses_identical_report(self):
        session = AsyncMock()
        session.add = Mock()
        session.scalar.return_value = None
        actor = Row(id=7, role="admin")
        employee = Row(id=2, name="Лаевский", email="rp@company.ru")
        snapshot = Row(id=53, exported_on=date(2026, 11, 30), status="partial")
        projects = [{"oks_number": 30660, "name": "Объект", "stage": "СМР", "status": "жёлтый",
                     "issues": [], "reason": None, "next_action": None}]
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]), \
             patch("src.web.mcp.mcp_service.employee_projects", new_callable=AsyncMock, return_value=(employee, snapshot, projects)), \
             patch("src.web.mcp.mcp_service.snapshot_changes", new_callable=AsyncMock, return_value=None):
            first = await prepare_report(session, actor, 2, "Первый анализ", "registry", attach_excel=False)
            original = session.add.call_args.args[0]
            self.assertEqual(first["body"], "Первый анализ")
            self.assertEqual(original.body, "Первый анализ")
            session.scalar.return_value = original
            same = await prepare_report(session, actor, 2, "Первый анализ", "registry", attach_excel=False)
            self.assertEqual(first["report_id"], same["report_id"])
            self.assertFalse(same["created"])
            original.status = "submitted"
            already = await prepare_report(session, actor, 2, "Первый анализ", "registry", attach_excel=False)
            self.assertEqual(already["status"], "already_submitted")
            self.assertFalse(already["sent_now"])
            session.scalar.return_value = None
            changed = await prepare_report(session, actor, 2, "Второй анализ", "registry", attach_excel=False)
            updated = session.add.call_args.args[0]
            self.assertNotEqual(first["report_id"], changed["report_id"])
            self.assertNotEqual(original.dedup_key, updated.dedup_key)
            self.assertIn("Второй анализ", changed["body"])
            self.assertTrue(changed["created"])

    def delivery(self, **kwargs):
        values = dict(id="report", user_id=7, employee_id=1, snapshot_id=51, report_scope="employee", status="draft",
                      recipient="rp@company.ru", subject="Тема", body="Текст", project_numbers=[30660], submitted_at=None, selection={},
                      attachment_name=None, attachment_data=None, attachment_sha256=None)
        return Row(**(values | kwargs))

    async def test_empty_text_is_rejected_before_reading_or_saving(self):
        session = AsyncMock()
        for analysis in ("", "  \n\t", "x" * 6001):
            with self.assertRaises(ValueError):
                await prepare_report(session, Row(id=7), 2, analysis)
        session.execute.assert_not_awaited()
        session.commit.assert_not_awaited()

    async def test_permissions_checked_before_smtp(self):
        with patch("src.web.mcp.mcp_service.submit_mail") as smtp:
            with self.assertRaises(ValueError):
                await send_report(AsyncMock(), Row(id=7, role="analyst"), True, "report")
            smtp.assert_not_called()

    async def test_repeat_does_not_send(self):
        session = AsyncMock()
        session.scalar.return_value = self.delivery(status="submitted")
        with patch("src.web.mcp.mcp_service.submit_mail") as smtp:
            result = await send_report(session, Row(id=7, role="admin"), True, "report")
            self.assertEqual(result["status"], "already_submitted")
            self.assertEqual(result["delivery_status"], "submitted")
            self.assertFalse(result["sent_now"])
            self.assertFalse(result["attempted_now"])
            self.assertTrue(result["already_submitted"])
            smtp.assert_not_called()

    async def test_other_users_report_unavailable(self):
        session = AsyncMock()
        session.scalar.return_value = self.delivery(user_id=8)
        with self.assertRaises(ValueError):
            await send_report(session, Row(id=7, role="admin"), True, "report")

    async def test_scope_rechecked_and_ambiguous_smtp_not_retried(self):
        session = AsyncMock()
        delivery = self.delivery()
        session.scalar.return_value = delivery
        employee = Row(email="rp@company.ru")
        actor = Row(id=7, role="admin")
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]), \
             patch("src.web.mcp.mcp_service.check_mail_config"), \
             patch("src.web.mcp.mcp_service.employee_projects", new_callable=AsyncMock) as projects, \
             patch("src.web.mcp.mcp_service.submit_mail", side_effect=TimeoutError) as smtp:
            projects.return_value = employee, Row(id=51), [{"oks_number": 30660}]
            result = await send_report(session, actor, True, "report")
            self.assertEqual(result["status"], "unknown")
            self.assertFalse(result["sent_now"])
            self.assertTrue(result["attempted_now"])
            self.assertEqual(session.commit.await_count, 2)
            await send_report(session, actor, True, "report")
            self.assertEqual(smtp.call_count, 1)

    async def test_changed_scope_and_scoped_recipient_rejected(self):
        for numbers, role in (([999], "admin"), ([30660], "manager")):
            session = AsyncMock()
            session.scalar.return_value = self.delivery()
            with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]), \
                 patch("src.web.mcp.mcp_service.employee_projects", new_callable=AsyncMock) as projects, \
                 patch("src.web.mcp.mcp_service.submit_mail") as smtp:
                projects.return_value = Row(email="rp@company.ru"), Row(id=51), [{"oks_number": n} for n in numbers]
                with self.assertRaises(ValueError):
                    await send_report(session, Row(id=7, role=role, email="other@company.ru"), True, "report")
                smtp.assert_not_called()

    async def test_registry_report_revalidates_saved_scope(self):
        session = AsyncMock()
        session.scalar.return_value = self.delivery(report_scope="registry")
        actor = Row(id=7, role="admin")
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]), \
             patch("src.web.mcp.mcp_service.check_mail_config"), \
             patch("src.web.mcp.mcp_service.employee_projects", new_callable=AsyncMock) as projects, \
             patch("src.web.mcp.mcp_service.submit_mail") as smtp:
            projects.return_value = Row(email="rp@company.ru"), Row(id=51), [{"oks_number": 30660}]
            result = await send_report(session, actor, True, "report")
            projects.assert_awaited_once_with(session, actor, 1, "registry")
            self.assertEqual(result["status"], "submitted")
            self.assertTrue(result["sent_now"])
            smtp.assert_called_once()

    async def test_comparison_tracks_changes_and_does_not_guess_removed_cause(self):
        session = AsyncMock()
        session.scalar.return_value = Row(id=52, exported_on=date(2026, 11, 27))
        with patch("src.web.mcp.mcp_service.UserService.project_scope", new_callable=AsyncMock, return_value=None), \
             patch("src.web.mcp.mcp_service.AnalyticsDAO.get_reports", new_callable=AsyncMock) as reports:
            reports.side_effect = [[(53, 1, {"Объект": "Школа", "Стадия": "СМР"}), (53, 3, {"Объект": "Новый"})],
                                   [(52, 1, {"Объект": "Школа", "Стадия": "ПИР"}), (52, 2, {"Объект": "Старый"})]]
            result = await snapshot_changes(session, Row(role="admin"), Row(name="Лаевский", assignment_names=[]),
                                            Row(id=53, exported_on=date(2026, 11, 30)), "registry")
        self.assertEqual(result["previous_snapshot_id"], 52)
        self.assertEqual(result["added"][0]["oks_number"], 3)
        self.assertEqual(result["removed"][0]["oks_number"], 2)
        self.assertEqual(result["changes"][0]["changes"], [{"field": "Стадия", "before": "ПИР", "after": "СМР"}])
        self.assertIn("не доказывает ошибку ЭДО", result["note"])


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_auth_and_sdk_tool_execution(self):
        from src.web.mcp.server import mcp, mcp_app
        session = AsyncMock()
        session.scalar.return_value = 1
        session.get.side_effect = [Row(user_id=7, revoked=False, expires_at=datetime.now(timezone.utc) + timedelta(days=1), can_send=False),
                                   Row(id=7, role="admin")]
        context = AsyncMock()
        context.__aenter__.return_value = session
        app = Starlette(routes=[Mount("/integrations", app=mcp_app)])
        with patch("src.web.mcp.server.db_helper.session_factory", return_value=context), \
             patch("src.web.mcp.server.find_employees", new_callable=AsyncMock, return_value=[{"employee_id": 1, "name": "Иванов"}]), \
             patch.object(mcp.settings.transport_security, "allowed_hosts", ["localhost:*"]):
            async with mcp.session_manager.run(), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000") as client:
                url = "/integrations/mcp"
                self.assertEqual((await client.post(url, json={})).status_code, 401)
                client.headers.update({"Authorization": "Bearer " + "a" * 48,
                                       "Accept": "application/json, text/event-stream"})
                response = await client.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}})
                self.assertEqual(response.status_code, 200, response.text)
                response = await client.post(url, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                tools = response.json()["result"]["tools"]
                self.assertEqual({tool["name"] for tool in tools}, {
                    "find_employee", "find_projects", "get_employee_problems", "prepare_employee_report",
                    "send_employee_report", "refresh_megapolis_snapshot", "get_megapolis_objects", "get_megapolis_fields",
                })
                for tool in tools:
                    self.assertNotIn("ctx", tool["inputSchema"]["properties"])
                response = await client.post(url, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "find_employee", "arguments": {"query": "Иванов"}}})
                result = response.json()["result"]
                self.assertFalse(result.get("isError"), result)
                self.assertEqual(json.loads(result["content"][0]["text"])["employees"][0]["employee_id"], 1)


if __name__ == "__main__":
    unittest.main()
