"""Сохраняет управленческую книгу и сведения о её составе атомарно."""
import json
import os
import re
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from src.parser.isup.report import REPORT_TIMEZONE
from src.shared.database import db_helper
from src.web.projects.export import build_workbook, load_export_rows
from src.web.snapshots.snapshots_service import SnapshotService


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".isup-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class ExportService:
    @staticmethod
    def _next_version(folder, snapshot_id):
        """Находит следующий номер файла для повторной выгрузки одного снимка."""
        pattern = re.compile(rf"isup-snapshot-{snapshot_id}-v(\d+)\b")
        versions = [
            int(match.group(1))
            for path in folder.glob(f"isup-snapshot-{snapshot_id}-v*.xlsx")
            if (match := pattern.search(path.stem))
        ]
        return max(versions, default=0) + 1

    @staticmethod
    async def save(output_dir, snapshot_id=None, numbers=None):
        """Служебная выгрузка без телефонов и email. numbers ограничивает все листы и историю."""
        async with db_helper.session_factory() as session:
            snapshot = await SnapshotService.resolve(session, snapshot_id)
            rows = await load_export_rows(session, snapshot.id, numbers, show_contacts=False)
        folder = Path(output_dir)
        version = ExportService._next_version(folder, snapshot.id)
        generated_at = datetime.now(REPORT_TIMEZONE)
        generated_at_text = generated_at.isoformat(timespec="seconds")
        # Повторные выгрузки одного снимка получают отдельный номер и не затирают файл.
        name = f"isup-snapshot-{snapshot.id}-v{version:03}-{generated_at.strftime('%Y%m%d-%H%M%S')}"
        path = folder / f"{name}.xlsx"
        rows["Описание выгрузки"].extend([
            ("Версия файла", version),
            ("Дата и время формирования", generated_at_text),
            ("Часовой пояс формирования", str(REPORT_TIMEZONE)),
        ])
        content = build_workbook(rows, show_contacts=False)
        atomic_write(path, content)
        manifest = {
            "snapshot_id": snapshot.id, "snapshot_status": snapshot.status, "snapshot_coverage": snapshot.coverage,
            "snapshot_date": snapshot.exported_on.isoformat(),
            "export_version": version,
            "generated_at": generated_at_text,
            "objects": len(rows["Сводка объектов"]), "issues": len(rows["Проблемы"]),
            "restricted": numbers is not None, "contacts_included": False,
            "file": path.name, "sheets": list(rows), "disk": "Не отправлено",
            "limitations": ["История переходов документов между исполнителями пока не подключена",
                            "Наличие ИТД доступно только для снимков, собранных после подключения запроса актов",
                            "Старые снимки без реквизитов ОЖР требуют повторной проверки"],
        }
        atomic_write(folder / f"{name}.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode())
        return path, manifest
