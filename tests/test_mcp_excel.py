import hashlib
import unittest
from datetime import date
from io import BytesIO
from types import SimpleNamespace as Row
from unittest.mock import AsyncMock, Mock, patch
from xml.etree import ElementTree
from zipfile import ZipFile, ZipInfo

from openpyxl import load_workbook
from pydantic import SecretStr

from src.config import settings
from src.web.mcp.excel import build_attachment
from src.web.mcp.mail import submit_mail
from src.web.mcp.selection import select_objects
from src.web.mcp.mcp_service import prepare_report, send_report, owner_reports
from src.web.projects.export import HEADERS, build_workbook


class SelectionTests(unittest.TestCase):
    def reports(self):
        return [(53, 1, {"Объект": "Школа в городе"}), (53, 2, {"Объект": "Школа в селе"}),
                (53, 3, {"Объект": "Бассейн"})]

    def test_numbers_and_names_union_and_deduplicate(self):
        selected = select_objects(self.reports(), [3, 1, 1], ["  ШКОЛА в городе "])
        self.assertEqual([n for n, _ in selected], [1, 3])

    def test_ambiguous_and_missing_name_require_clarification(self):
        for names in (["Школа"], ["Больница"]):
            with self.assertRaises(ValueError):
                select_objects(self.reports(), project_names=names)

    def test_inaccessible_id_is_rejected_not_silently_dropped(self):
        with self.assertRaises(ValueError):
            select_objects(self.reports(), [1, 999])
        self.assertEqual(len(select_objects(self.reports(), owner_selected=True)), 3)
        for ids in ([], [True], [-1]):
            with self.assertRaises(ValueError):
                select_objects(self.reports(), ids)


class WorkbookAttachmentTests(unittest.TestCase):
    def test_xlsx_layout_and_stable_bytes_across_packaging_times(self):
        rows = {name: [] for name in HEADERS}
        raw = build_workbook(rows, show_contacts=False)
        changed = BytesIO()
        with ZipFile(BytesIO(raw)) as source, ZipFile(changed, "w") as target:
            for name in source.namelist():
                data = source.read(name)
                if name == "docProps/core.xml":
                    root = ElementTree.fromstring(data)
                    for field in ("created", "modified"):
                        root.find("{http://purl.org/dc/terms/}" + field).text = "2030-01-01T00:00:00Z"
                    data = ElementTree.tostring(root)
                target.writestr(ZipInfo(name, (2030, 1, 1, 0, 0, 0)), data)
        with patch("src.web.mcp.excel.build_workbook", side_effect=[raw, changed.getvalue()]):
            first = build_attachment(rows, date(2026, 11, 30))
            second = build_attachment(rows, date(2026, 11, 30))
        self.assertEqual(first, second)
        book = load_workbook(BytesIO(first), read_only=True)
        self.assertEqual(book.sheetnames, list(HEADERS))
        self.assertEqual(book["Проблемы"].cell(1, 1).value, "Номер в ИСУП")
        book.close()

    def test_smtp_message_keeps_plain_body_and_adds_xlsx(self):
        updates = {"MAIL_ENABLED": True, "MAIL_ALLOWED_DOMAINS": ["company.ru"],
                   "MAIL_FROM": "monitor@company.ru", "MAIL_SMTP_USER": "monitor@company.ru",
                   "MAIL_SMTP_PASSWORD": SecretStr("test"), "MAIL_SMTP_STARTTLS": False}
        from contextlib import ExitStack
        with ExitStack() as stack:
            for field, value in updates.items():
                stack.enter_context(patch.object(settings, field, value))
            smtp_class = stack.enter_context(patch("src.web.mcp.mail.smtplib.SMTP_SSL"))
            smtp = smtp_class.return_value.__enter__.return_value
            smtp.send_message.return_value = {}
            submit_mail("rp@company.ru", "Сводка", "Только текст Алисы", "test", "selection.xlsx", b"xlsx-bytes")
            message = smtp.send_message.call_args.args[0]
        self.assertEqual(message.get_body(preferencelist=("plain",)).get_content().rstrip("\n"), "Только текст Алисы")
        attachment = list(message.iter_attachments())[0]
        self.assertEqual(attachment.get_filename(), "selection.xlsx")
        self.assertEqual(attachment.get_payload(decode=True), b"xlsx-bytes")


class PrepareAttachmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_registry_cannot_be_attached_accidentally(self):
        session = AsyncMock()
        with self.assertRaisesRegex(ValueError, "Excel должен содержать объекты"):
            await prepare_report(session, Row(id=15), 2, "Сводка", "registry", attach_excel=True)
        session.commit.assert_not_awaited()

    async def test_old_registry_attachment_cannot_be_sent(self):
        session = AsyncMock()
        session.scalar.return_value = Row(id="old", user_id=15, status="draft", report_scope="registry", attachment_data=b"old-xlsx")
        with patch("src.web.mcp.mcp_service.submit_mail") as smtp:
            with self.assertRaisesRegex(ValueError, "В старом черновике"):
                await send_report(session, Row(id=15, role="admin"), True, "old")
            smtp.assert_not_called()

    async def test_manager_selection_is_independent_of_recipient(self):
        session = AsyncMock()
        session.get.return_value = Row(name="Волков В. В.", assignment_names=[], active=True, directory_active=None)
        reports = [(53, 3, {"Руководитель проекта": "Волков В. В."}),
                   (53, 7, {"Руководитель проекта": "Лаевский"})]
        selected = await owner_reports(session, reports, 4)
        self.assertEqual([n for _, n, _ in selected], [3])
        by_name = await owner_reports(session, reports, None, "Волков")
        self.assertEqual([n for _, n, _ in by_name], [3])
        with self.assertRaisesRegex(ValueError, "Уточните имя РП"):
            await owner_reports(session, [*reports, (53, 9, {"Руководитель проекта": "Волков И. И."})], None, "Волков")

    async def test_exact_selection_saved_and_export_scope_limited(self):
        session = AsyncMock()
        session.add = Mock()
        session.scalar.return_value = None
        actor = Row(id=15, role="admin")
        snapshot = Row(id=53, exported_on=date(2026, 11, 30))
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]), \
             patch("src.web.mcp.mcp_service.employee_projects", new_callable=AsyncMock) as selected, \
             patch("src.web.mcp.mcp_service.load_export_rows", new_callable=AsyncMock, return_value={}) as rows, \
             patch("src.web.mcp.mcp_service.build_attachment", return_value=b"xlsx-bytes"):
            selected.return_value = Row(id=2, name="Лаевский", email="rp@company.ru"), snapshot, [{"oks_number": 3}, {"oks_number": 7}]
            result = await prepare_report(session, actor, 2, "Текст Алисы", "selected", oks_numbers=[3, 7], attach_excel=True)
            rows.assert_awaited_once_with(session, 53, {3, 7}, show_contacts=False)
            self.assertEqual(result["oks_numbers"], [3, 7])
            self.assertEqual(result["body"], "Текст Алисы")
            self.assertEqual(result["attachment"]["sha256"], hashlib.sha256(b"xlsx-bytes").hexdigest())
            stored = session.add.call_args.args[0]
            self.assertEqual(stored.selection, {"oks_numbers": [3, 7]})
            self.assertEqual(stored.attachment_data, b"xlsx-bytes")

    async def test_changed_attachment_changes_report_key(self):
        session = AsyncMock()
        session.add = Mock()
        session.scalar.return_value = None
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]), \
             patch("src.web.mcp.mcp_service.employee_projects", new_callable=AsyncMock) as selected, \
             patch("src.web.mcp.mcp_service.load_export_rows", new_callable=AsyncMock, return_value={}), \
             patch("src.web.mcp.mcp_service.build_attachment", side_effect=[b"first", b"changed"]):
            selected.return_value = Row(id=2, name="Лаевский", email="rp@company.ru"), Row(id=53, exported_on=date(2026, 11, 30)), [{"oks_number": 3}]
            await prepare_report(session, Row(id=15), 2, "Тот же текст", "selected", oks_numbers=[3], attach_excel=True)
            first = session.add.call_args.args[0].dedup_key
            await prepare_report(session, Row(id=15), 2, "Тот же текст", "selected", oks_numbers=[3], attach_excel=True)
            self.assertNotEqual(first, session.add.call_args.args[0].dedup_key)

    async def test_attachment_integrity_checked_before_send(self):
        session = AsyncMock()
        session.scalar.return_value = Row(id="test", user_id=15, employee_id=2, status="draft", report_scope="selected",
            selection={"oks_numbers": [3]}, snapshot_id=53, recipient="rp@company.ru", project_numbers=[3],
            attachment_data=b"changed", attachment_name="test.xlsx", attachment_sha256=hashlib.sha256(b"original").hexdigest())
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]), \
             patch("src.web.mcp.mcp_service.employee_projects", new_callable=AsyncMock) as selected, \
             patch("src.web.mcp.mcp_service.submit_mail") as smtp:
            selected.return_value = Row(email="rp@company.ru"), Row(id=53), [{"oks_number": 3}]
            with self.assertRaisesRegex(ValueError, "Контрольная сумма"):
                await send_report(session, Row(id=15, role="admin"), True, "test")
            smtp.assert_not_called()
            selected.assert_awaited_once_with(session, unittest.mock.ANY, 2, "selected", oks_numbers=[3])

    async def test_default_letter_does_not_generate_or_store_excel(self):
        session = AsyncMock()
        session.add = Mock()
        session.scalar.return_value = None
        with patch.object(settings, "MAIL_ALLOWED_DOMAINS", ["company.ru"]), \
             patch("src.web.mcp.mcp_service.employee_projects", new_callable=AsyncMock) as selected, \
             patch("src.web.mcp.mcp_service.load_export_rows", new_callable=AsyncMock) as rows, \
             patch("src.web.mcp.mcp_service.build_attachment") as builder:
            selected.return_value = Row(id=2, name="Лаевский", email="rp@company.ru"), Row(id=53), [{"oks_number": 3}]
            result = await prepare_report(session, Row(id=15), 2, "Только текст", "registry")
            self.assertIsNone(result["attachment"])
            self.assertIsNone(session.add.call_args.args[0].attachment_data)
            rows.assert_not_awaited()
            builder.assert_not_called()
