"""Импорт проверенных соответствий приказа. Без --apply выполняется только сверка."""
import argparse
import json
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select, text

from src.parser.report import REPORT_TIMEZONE
from src.shared.database import create_ingestion_sessions
from src.web.projects.projects_model import Project, ProjectSnapshot
from src.web.snapshots.models import Snapshot
from .models import Assignment, AssignmentOrderEntry


def normalize_name(name):
    return " ".join(name.casefold().replace("ё", "е").split())


def load_order(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("target_field") != "manager" or not data.get("source_sha256") or not data.get("document"):
        raise ValueError("Не указано основание или целевое поле приказа")
    seen, assigned = set(), set()
    for entry in data["entries"]:
        key = (entry["person"], entry["section"], entry["number"])
        if key in seen or not 1 <= entry["page"] <= data["pages"]:
            raise ValueError("Повторная позиция или неверная страница приказа")
        seen.add(key)
        if entry["oks_number"] is not None:
            number = entry["oks_number"]
            if type(number) is not int or number <= 0 or number in assigned or not entry.get("matched_name"):
                raise ValueError("Неверное или повторное сопоставление объекта")
            assigned.add(number)
    return data


def run(path, *, apply=False, backup_dir="output/assignments"):
    # Регистрируем все модели внешних ключей; приложение не запускаем.
    from src.web.app import app
    data = load_order(path)
    sessions = create_ingestion_sessions()
    try:
        with sessions.begin() as session:
            session.execute(text("SELECT pg_advisory_xact_lock(3765010)"))
            latest = session.scalar(select(Snapshot.id).where(Snapshot.status.in_(("ready", "partial")))
                                    .order_by(Snapshot.exported_on.desc(), Snapshot.id.desc()).limit(1))
            projects = {number: (name, stage) for number, name, stage in session.execute(
                select(Project.oks_number, ProjectSnapshot.name, ProjectSnapshot.stage)
                .join(ProjectSnapshot, ProjectSnapshot.project_id == Project.id)
                .where(ProjectSnapshot.snapshot_id == latest)
            )}
            assignments = {row.oks_number: row for row in session.scalars(select(Assignment))}
            existing = {(row.person, row.section, row.item_number): row for row in session.scalars(
                select(AssignmentOrderEntry).where(AssignmentOrderEntry.document_hash == data["source_sha256"])
            )}
            prepared, changes = [], []
            for entry in data["entries"]:
                number, note = entry["oks_number"], entry["note"]
                actual = projects.get(number)
                if number and (actual is None or normalize_name(actual[0] or "") != normalize_name(entry["matched_name"])):
                    note = "Текущий объект не найден или название отличается от проверенного сопоставления"
                    number = None
                applicable = number and (not entry["manager_stage"] or entry["manager_stage"] == actual[1])
                if number and not applicable:
                    note = "Закрепление относится к проектированию; текущая стадия отличается"
                prepared.append((entry, number, note))
                if applicable:
                    source = f"{data['document']}; стр. {entry['page']}, п. {entry['number']}; {entry['section']}"
                    old = assignments.get(number)
                    if old and old.manager_source and not old.manager_source.startswith(data["document"] + ";"):
                        raise ValueError(f"ОКС {number}: уже есть закрепление по другому основанию; нужна сверка")
                    changes.append((entry, source))
            print(f"Снимок {latest}: позиций приказа {len(prepared)}, применимых закреплений РП {len(changes)}")
            if not apply:
                print("Только проверка. Для записи добавьте --apply")
                return
            # До записи сохраняем прежние закрепления для проверки и возможного восстановления.
            backup = Path(backup_dir) / f"assignments-before-{datetime.now(REPORT_TIMEZONE):%Y%m%d-%H%M%S}-{uuid4().hex[:8]}.json"
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_text(json.dumps([
                {column.name: getattr(row, column.name) for column in Assignment.__table__.columns}
                for row in assignments.values()
            ], ensure_ascii=False, indent=2), encoding="utf-8")
            for entry, number, note in prepared:
                key = (entry["person"], entry["section"], entry["number"])
                row = existing.get(key)
                if row is None:
                    row = AssignmentOrderEntry()
                    session.add(row)
                for name, value in {
                    "document": data["document"], "document_hash": data["source_sha256"],
                    "person": entry["person"], "position": entry["position"], "section": entry["section"],
                    "item_number": entry["number"], "page": entry["page"], "object_name": entry["name"],
                    "oks_number": number, "note": note,
                }.items():
                    setattr(row, name, value)
            for entry, source in changes:
                row = assignments.get(entry["oks_number"])
                if row is None:
                    row = Assignment(oks_number=entry["oks_number"])
                    session.add(row)
                # Старый email не переносим другому сотруднику: по нему выдаётся доступ к объектам.
                if row.manager != entry["person"]:
                    row.manager_email = None
                row.manager = entry["person"]
                row.manager_position = entry["position"]
                row.manager_source = source
                row.manager_stage = entry["manager_stage"]
        print(f"Закрепления сохранены. Предыдущие значения: {backup.resolve()}")
    finally:
        sessions.kw["bind"].dispose()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--file", type=Path, default=files("src.web.assignments").joinpath("data/order_146_1_2026_05_06.json"))
    cli.add_argument("--apply", action="store_true", help="Сохранить проверенные закрепления в БД")
    cli.add_argument("--backup-dir", default="output/assignments")
    args = cli.parse_args()
    try:
        run(args.file, apply=args.apply, backup_dir=args.backup_dir)
    except ValueError as error:
        cli.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
