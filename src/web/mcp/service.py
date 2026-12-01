"""Данные для Алисы и отправка сохранённого письма по явному вызову инструмента."""
import asyncio
import hashlib
import json
import re
import smtplib
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import and_, or_, select, text, tuple_

from src.web.analytics.dao import AnalyticsDAO
from src.web.projects.export_facts import management_facts
from src.web.projects.export import load_export_rows
from src.web.projects.followups import ProjectFollowUp
from src.web.regulations.models import Regulation
from src.web.snapshots.models import Snapshot
from src.web.users.service import UserService

from .mail import check_mail_config, corporate_email, submit_mail
from .models import Employee, MailDelivery
from .selection import select_objects, title_key
from .excel import build_attachment


def normalized_name(value):
    return " ".join(re.sub(r"[.,]", " ", value.casefold().replace("ё", "е")).split())


def employee_names(employee):
    return [employee.name, *employee.assignment_names, *(getattr(employee, "directory_names", None) or [])]


def manager_matches(value, aliases):
    """Только точное ФИО или явно заданный вариант; инициалы не угадываем."""
    names = {normalized_name(part) for part in re.split(r"[;\n]", value or "") if part.strip()}
    return bool(names & {normalized_name(alias) for alias in aliases})


def check_report_scope(actor, report_scope):
    if report_scope not in {"employee", "registry", "selected"}:
        raise ValueError("report_scope должен быть employee, registry или selected")
    if report_scope == "registry" and actor.role not in {"admin", "leadership"}:
        raise ValueError("Общая сводка доступна только администратору и руководству")


def select_reports(reports, employee, report_scope):
    aliases = employee_names(employee)
    return [(number, report) for _, number, report in reports
            if report_scope == "registry" or manager_matches(report.get("Руководитель проекта"), aliases)]


async def snapshot_changes(session, actor, employee, snapshot, report_scope, selected_numbers=None):
    """Сравнивает два завершённых снимка. Исчезновение строки не объясняет его причину."""
    check_report_scope(actor, report_scope)
    scope = await UserService.project_scope(session, actor)
    previous = await session.scalar(select(Snapshot).where(
        Snapshot.status.in_(("ready", "partial")),
        tuple_(Snapshot.exported_on, Snapshot.id) < (snapshot.exported_on, snapshot.id),
    ).order_by(Snapshot.exported_on.desc(), Snapshot.id.desc()).limit(1))
    if previous is None:
        return {"previous_snapshot_id": None, "message": "Нет предыдущего завершённого снимка для сравнения"}
    current_reports = await AnalyticsDAO.get_reports(session, [snapshot.id], scope)
    previous_reports = await AnalyticsDAO.get_reports(session, [previous.id], scope)
    if report_scope == "selected":
        selected_numbers = set(selected_numbers or [])
        current = {n: r for _, n, r in current_reports if n in selected_numbers}
        before = {n: r for _, n, r in previous_reports if n in selected_numbers}
    else:
        current = dict(select_reports(current_reports, employee, report_scope))
        before = dict(select_reports(previous_reports, employee, report_scope))
    fields = ("Стадия", "Состояние", "Готовность, %", "Статус", "Руководитель проекта",
              "Строительный заместитель", "Операций всего", "Операций за период (последние 7 дн.)",
              "Последняя операция", "Дней без обмена", "Просрочка этапа, дн.",
              "Участников", "Из них без подписи", "Организаций-участников",
              "Стоимость по договорам, руб.", "Освоено, руб.")
    changes = []
    for number in sorted(current.keys() & before.keys()):
        diff = [{"field": field, "before": before[number].get(field), "after": current[number].get(field)}
                for field in fields if before[number].get(field) != current[number].get(field)]
        if diff:
            changes.append({"oks_number": number, "name": current[number].get("Объект"), "changes": diff})
    return {"previous_snapshot_id": previous.id, "previous_exported_on": previous.exported_on.isoformat(),
            "current_snapshot_id": snapshot.id, "previous_project_count": len(before),
            "current_project_count": len(current), "changes": changes,
            "added": [{"oks_number": n, "name": current[n].get("Объект")} for n in sorted(current.keys() - before.keys())],
            "removed": [{"oks_number": n, "name": before[n].get("Объект")} for n in sorted(before.keys() - current.keys())],
            "note": "Изменение состава выборки не доказывает ошибку ЭДО: возможны фильтры, архивность или смена закрепления. Точная причина требует проверки."}


async def owner_reports(session, reports, manager_id, manager_name=None):
    """Фильтр РП независим от адресата письма: сводку можно послать другому сотруднику."""
    if manager_id is not None and manager_name is not None:
        raise ValueError("Укажите либо manager_id, либо manager_name")
    if manager_name is not None:
        needle = normalized_name(manager_name)
        if len(needle) < 3:
            raise ValueError("Для поиска РП укажите минимум три символа имени или фамилии")
        candidates = {normalized_name(name): name for _, _, report in reports
                      for name in re.split(r"[;\n]", report.get("Руководитель проекта") or "") if name.strip()}
        matches = ([candidates[needle]] if needle in candidates else
                   [name for key, name in candidates.items() if needle in key])
        if len(matches) != 1:
            raise ValueError("Уточните имя РП: найдено " + str(len(matches)) +
                             " совпадений" + (": " + "; ".join(matches[:10]) if matches else ""))
        return [row for row in reports if manager_matches(row[2].get("Руководитель проекта"), matches)]
    if manager_id is None:
        return reports
    manager = await session.get(Employee, manager_id)
    if manager is None or not manager.active or manager.directory_active is False:
        raise ValueError("РП не найден в справочнике или отключён")
    names = employee_names(manager)
    return [row for row in reports if manager_matches(row[2].get("Руководитель проекта"), names)]


async def find_project_candidates(session, actor, query="", manager_id=None, page=1, manager_name=None):
    if page < 1:
        raise ValueError("Номер страницы должен быть положительным")
    scope = await UserService.project_scope(session, actor)
    snapshot = await session.scalar(select(Snapshot).where(Snapshot.status.in_(("ready", "partial")))
                                    .order_by(Snapshot.exported_on.desc(), Snapshot.id.desc()).limit(1))
    if snapshot is None:
        raise ValueError("Нет завершённых снимков")
    reports = await owner_reports(session, await AnalyticsDAO.get_reports(session, [snapshot.id], scope), manager_id, manager_name)
    needle = title_key(query)
    matches = [{"oks_number": n, "name": r.get("Объект"), "manager": r.get("Руководитель проекта")}
               for _, n, r in reports if not needle or needle in title_key(r.get("Объект")) or needle == str(n)]
    return {"snapshot_id": snapshot.id, "exported_on": snapshot.exported_on.isoformat(),
            "total": len(matches), "page": page, "page_count": max(1, (len(matches) + 19) // 20),
            "projects": matches[(page - 1) * 20:page * 20]}


async def employee_projects(session, actor, employee_id, report_scope="employee", *,
                             oks_numbers=None, project_names=None, manager_id=None, manager_name=None):
    check_report_scope(actor, report_scope)
    employee = await session.get(Employee, employee_id)
    if employee is None or not employee.active or employee.directory_active is False:
        raise ValueError("Сотрудник не найден или отключён")
    scope = await UserService.project_scope(session, actor)
    snapshot = await session.scalar(select(Snapshot).where(Snapshot.status.in_(("ready", "partial")))
                                    .order_by(Snapshot.exported_on.desc(), Snapshot.id.desc()).limit(1))
    if snapshot is None:
        raise ValueError("Нет завершённых снимков")
    reports = await AnalyticsDAO.get_reports(session, [snapshot.id], scope)
    if report_scope == "selected":
        reports = await owner_reports(session, reports, manager_id, manager_name)
        selected = select_objects(reports, oks_numbers, project_names,
                                  owner_selected=manager_id is not None or manager_name is not None)
    else:
        if oks_numbers or project_names or manager_id is not None or manager_name is not None:
            raise ValueError("Для выбора по номерам, названиям или другому РП используйте report_scope=selected")
        selected = select_reports(reports, employee, report_scope)
    if not selected:
        raise ValueError("Нет доступных объектов по выбранным условиям" if report_scope == "selected" else
                         "Нет доступных объектов в реестре" if report_scope == "registry" else
                         "Нет доступных объектов с таким закреплением РП. Для общей сводки адресату используйте report_scope=registry (администратор/руководство); для его объектов проверьте имя в закреплениях.")
    numbers = {number for number, _ in selected}
    sources = dict(await AnalyticsDAO.get_source_issues(session, snapshot.id, numbers))
    groups = []
    for records in await AnalyticsDAO.get_monitoring_records(session, snapshot.id, numbers):
        grouped = {}
        for number, record in records:
            grouped.setdefault(number, []).append(record)
        groups.append(grouped)
    regulation = await session.get(Regulation, snapshot.regulation_id) if snapshot.regulation_id else None
    followups = (await session.scalars(select(ProjectFollowUp).where(ProjectFollowUp.oks_number.in_(numbers))
                                      .order_by(ProjectFollowUp.updated_at.desc(), ProjectFollowUp.id.desc()))).all()
    latest = {}
    for row in followups:
        latest.setdefault(row.oks_number, row)
    projects = []
    for number, report in selected:
        facts, issues = management_facts(number, report, sources.get(number) or {},
                                         *(group.get(number, []) for group in groups),
                                         regulation.rules if regulation else {})
        followup = latest.get(number)
        projects.append({"oks_number": number, "name": report.get("Объект"),
                         "stage": report.get("Стадия"), "status": report.get("Статус"),
                         "manager": report.get("Руководитель проекта"),
                         "facts": facts, "issues": issues,
                         "reason": followup.reason if followup else None,
                         "next_action": followup.next_action if followup else None})
    return employee, snapshot, projects


async def find_employees(session, actor, query):
    query = normalized_name(query)
    if len(query) < 2:
        raise ValueError("Введите минимум два символа имени или фамилии")
    # Справочник виден только назначенным пользователям; объекты проверяются отдельно.
    await UserService.project_scope(session, actor)
    employees = (await session.scalars(select(Employee).where(Employee.active.is_(True),
                                                            Employee.directory_active.is_not(False)).order_by(Employee.id))).all()
    return [{"employee_id": row.id, "name": row.name}
            for row in employees if any(query in normalized_name(name)
                                       for name in employee_names(row))][:25]


async def prepare_report(session, actor, employee_id, analysis="", report_scope="employee", *,
                          oks_numbers=None, project_names=None, manager_id=None, manager_name=None, attach_excel=False):
    if not analysis.strip():
        raise ValueError("Передайте в analysis полный готовый текст письма Алисы. Сервис не составляет письмо самостоятельно")
    if len(analysis) > 6000:
        raise ValueError("Текст письма Алисы должен быть не длиннее 6000 символов")
    if attach_excel and report_scope == "registry":
        raise ValueError("Excel должен содержать объекты из условия запроса. Используйте employee для объектов адресата как РП или selected с ОКС, названиями либо РП. Общая сводка registry отправляется без Excel")
    criteria = {k: v for k, v in {"oks_numbers": oks_numbers, "project_names": project_names,
                                 "manager_id": manager_id, "manager_name": manager_name}.items() if v is not None}
    employee, snapshot, projects = await employee_projects(session, actor, employee_id, report_scope, **criteria)
    recipient = corporate_email(employee.email)
    numbers = [row["oks_number"] for row in projects]
    subject = (f"ИСУП: выбранные объекты ({len(numbers)}) — снимок №{snapshot.id}" if report_scope == "selected" else
               f"ИСУП: общая сводка — снимок №{snapshot.id}" if report_scope == "registry"
               else f"ИСУП: объекты {employee.name} — снимок №{snapshot.id}")
    body = analysis
    attachment_data = attachment_name = attachment_sha256 = None
    if attach_excel:
        # Тот же экспорт, что в веб-интерфейсе. Все дочерние листы ограничены номерами выбранных ОКС.
        rows = await load_export_rows(session, snapshot.id, set(numbers), show_contacts=False)
        attachment_data = await asyncio.to_thread(build_attachment, rows, snapshot.exported_on)
        if len(attachment_data) > 10 * 1024 * 1024:
            raise ValueError("Excel превышает 10 МБ. Уменьшите выборку объектов")
        attachment_name = f"isup-snapshot-{snapshot.id}-{snapshot.exported_on:%Y%m%d}-{len(numbers)}-objects.xlsx"
        attachment_sha256 = hashlib.sha256(attachment_data).hexdigest()
    # Новый текст — новое письмо. Одинаковое содержимое и повтор одного report_id не создают дубль.
    key_data = [actor.id, employee.id, snapshot.id, recipient, numbers]
    if report_scope != "employee":
        key_data.append(report_scope)
    legacy_key = hashlib.sha256(json.dumps(key_data).encode()).hexdigest()
    fingerprint = [*key_data, "content-v2", subject, body]
    if attachment_sha256:
        fingerprint += ["excel-v1", attachment_sha256]
    key = hashlib.sha256(json.dumps(fingerprint, ensure_ascii=False).encode()).hexdigest()
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(key[:15], 16)})
    delivery = await session.scalar(select(MailDelivery).where(or_(
        MailDelivery.dedup_key == key,
        # Уже отправленные до обновления письма тоже не отправляем повторно с тем же текстом.
        and_(MailDelivery.dedup_key == legacy_key, MailDelivery.subject == subject, MailDelivery.body == body,
             MailDelivery.attachment_data.is_(None)) if not attach_excel else False,
    )))
    created = delivery is None
    if delivery is None:
        delivery = MailDelivery(id=str(uuid4()), user_id=actor.id, employee_id=employee.id,
                                snapshot_id=snapshot.id, report_scope=report_scope, recipient=recipient,
                                subject=subject, body=body,
                                selection=criteria, attachment_name=attachment_name,
                                attachment_data=attachment_data, attachment_sha256=attachment_sha256,
                                project_numbers=numbers, dedup_key=key, status="draft")
        session.add(delivery)
        await session.commit()
    return {"report_id": delivery.id, "recipient": delivery.recipient,
            "subject": delivery.subject, "body": delivery.body,
            "status": "already_submitted" if delivery.status == "submitted" else delivery.status,
            "delivery_status": delivery.status, "created": created, "sent_now": False,
            "already_submitted": delivery.status == "submitted",
            "snapshot_id": delivery.snapshot_id, "report_scope": delivery.report_scope,
            "project_count": len(delivery.project_numbers), "oks_numbers": delivery.project_numbers,
            "attachment": ({"filename": delivery.attachment_name, "size_bytes": len(delivery.attachment_data),
                            "sha256": delivery.attachment_sha256} if delivery.attachment_data is not None else None)}


async def send_report(session, actor, can_send, report_id):
    if not can_send or actor.role not in {"admin", "leadership", "manager", "deputy"}:
        raise ValueError("У ключа или пользователя нет права отправлять письма")
    delivery = await session.scalar(select(MailDelivery).where(MailDelivery.id == report_id).with_for_update())
    if delivery is None or delivery.user_id != actor.id:
        raise ValueError("Подготовленное письмо недоступно")
    if delivery.status != "draft":
        submitted_at = delivery.submitted_at
        return {"report_id": delivery.id, "recipient": delivery.recipient,
                "status": "already_submitted" if delivery.status == "submitted" else delivery.status,
                "delivery_status": delivery.status, "sent_now": False, "attempted_now": False,
                "already_submitted": delivery.status == "submitted",
                "submitted_at": submitted_at.isoformat() if submitted_at else None,
                "message": ("Письмо уже отправлено ранее. Сейчас отправка не выполнялась."
                            if delivery.status == "submitted" else
                            "Сейчас отправка не выполнялась. Требуется проверить предыдущую попытку; автоматически повторять её нельзя.")}
    if delivery.attachment_data is not None and delivery.report_scope == "registry":
        raise ValueError("В старом черновике приложен общий реестр. Подготовьте новое письмо с Excel только по объектам из условия запроса")
    criteria = delivery.selection if delivery.report_scope == "selected" else {}
    employee, snapshot, projects = await employee_projects(session, actor, delivery.employee_id, delivery.report_scope, **criteria)
    if snapshot.id != delivery.snapshot_id:
        raise ValueError("Появился новый снимок: подготовьте новую сводку")
    if corporate_email(employee.email) != delivery.recipient:
        raise ValueError("Адрес сотрудника изменился: подготовьте новую сводку")
    current_numbers = {row["oks_number"] for row in projects}
    if set(delivery.project_numbers) != current_numbers:
        raise ValueError("Закрепления или права доступа изменились: подготовьте новую сводку")
    # РП/заместитель может отправить только себе; руководитель — доступным адресатам.
    if actor.role in {"manager", "deputy"} and actor.email.casefold() != delivery.recipient:
        raise ValueError("РП и заместителю разрешена отправка только на свою корпоративную почту")
    attachment_data = delivery.attachment_data
    if attachment_data is not None and (not delivery.attachment_name or
            hashlib.sha256(attachment_data).hexdigest() != delivery.attachment_sha256):
        raise ValueError("Контрольная сумма Excel не совпадает. Подготовьте письмо заново")
    check_mail_config()
    delivery.status = "sending"
    await session.commit()
    try:
        await asyncio.to_thread(submit_mail, delivery.recipient, delivery.subject, delivery.body, delivery.id,
                                delivery.attachment_name, attachment_data)
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPAuthenticationError, smtplib.SMTPSenderRefused):
        delivery.status = "failed"
    except Exception:
        # При разрыве после DATA нельзя достоверно узнать, принял ли SMTP письмо.
        # Автоповтор мог бы отправить дубль, поэтому нужна сверка служебного ящика.
        delivery.status = "unknown"
    else:
        delivery.status = "submitted"
        delivery.submitted_at = datetime.now(timezone.utc)
    await session.commit()
    return {"report_id": delivery.id, "recipient": delivery.recipient, "status": delivery.status,
            "delivery_status": delivery.status, "attempted_now": True,
            "sent_now": delivery.status == "submitted", "already_submitted": False,
            "submitted_at": delivery.submitted_at.isoformat() if delivery.submitted_at else None,
            "message": {"submitted": "SMTP-сервер принял письмо. Это не подтверждение прочтения или доставки в ящик.",
                        "failed": "SMTP отклонил отправку. Проверьте служебную почту и её настройки.",
                        "unknown": "Результат отправки неизвестен. Проверьте журнал служебной почты; автоматически повторять нельзя."}[delivery.status]}
