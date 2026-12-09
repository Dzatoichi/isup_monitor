"""Чтение сотрудников Яндекс 360 и сверка с локальными адресатами. В Яндекс ничего не записывает."""
import asyncio
import ssl
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone

import certifi
import httpx
from sqlalchemy import select, text

from src.config import settings
from .mail import corporate_email
from .mcp_models import Employee
from .mcp_service import normalized_name


class DirectoryError(ValueError):
    pass


async def fetch_directory(org_id, token, *, transport=None, page_size=100):
    """Загружает все страницы до изменения БД. Неполный/нестабильный ответ отвергается."""
    if not str(org_id).isdigit() or int(org_id) <= 0 or not token:
        raise DirectoryError("Задайте YANDEX_DIRECTORY_ORG_ID и YANDEX_DIRECTORY_TOKEN в .env")
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=certifi.where())
    users, seen, offset, total = [], set(), 0, None
    async with httpx.AsyncClient(verify=context, transport=transport, timeout=30, follow_redirects=False,
                                 headers={"Authorization": f"OAuth {token}", "Accept": "application/json"}) as client:
        for _ in range(10000):
            response = None
            for attempt in range(3):
                try:
                    response = await client.get(f"https://cloud-api.yandex.net/v1/directory/organizations/{org_id}/users",
                                                params={"limit": page_size, "offset": offset, "order_by": "id"})
                except httpx.HTTPError:
                    raise DirectoryError("Не удалось подключиться к Directory API Яндекс 360. Проверьте сеть, VPN и сертификаты") from None
                if response.status_code not in {429, 502, 503, 504} or attempt == 2:
                    break
                await asyncio.sleep(2 ** attempt)
            if response.status_code != 200:
                hint = {401: "токен недействителен или истёк", 403: "нужны directory:read_users и роль администратора/менеджера пользователей",
                        404: "проверьте ID организации", 429: "превышен лимит запросов; повторите позже"}.get(response.status_code, "повторите позже")
                raise DirectoryError(f"Directory API: HTTP {response.status_code}; {hint}")
            try:
                data = response.json()
                count, limit, returned_offset, items = data["total"], data["limit"], data["offset"], data["items"]
                if (type(count) is not int or count < 0 or type(limit) is not int or limit <= 0
                        or type(returned_offset) is not int or returned_offset != offset or not isinstance(items, list)
                        or len(items) > limit or (total is not None and count != total)):
                    raise ValueError()
                total = count
                for item in items:
                    if not isinstance(item, dict) or type(item.get("id")) is not int or item["id"] <= 0 or item["id"] in seen:
                        raise ValueError()
                    seen.add(item["id"])
                    users.append(item)
                if len(users) > total or (len(users) < total and len(items) != limit):
                    raise ValueError()
            except (ValueError, KeyError, TypeError):
                raise DirectoryError("Directory API вернул неполный или изменившийся список. Изменения не применены; повторите синхронизацию") from None
            if len(users) == total:
                return users
            if limit != page_size:
                raise DirectoryError("Directory API изменил размер страницы. Изменения не применены")
            offset += limit
    raise DirectoryError("Превышено допустимое число страниц справочника")


@dataclass
class DirectoryPerson:
    key: str
    name: str
    email: str
    names: list[str]
    enabled: bool


def normalize_directory(org_id, users):
    """ФИО берётся из структурированных полей; инициалы добавляются только без совпадений."""
    people, warnings, initials = [], [], {}
    for item in users:
        key = f"{org_id}:{item['id']}"
        if any(type(item.get(field)) is not bool for field in ("is_enabled", "is_dismissed", "is_robot")):
            raise DirectoryError(f"Неизвестен статус сотрудника {key}; изменения не применены")
        enabled = item["is_enabled"] and not item["is_dismissed"] and not item["is_robot"]
        parts = item.get("name") or {}
        if not isinstance(parts, dict):
            raise DirectoryError(f"Некорректное ФИО сотрудника {key}")
        first, middle, last = (" ".join(str(parts.get(field) or "").split()) for field in ("first", "middle", "last"))
        name = " ".join(p for p in (last, first, middle) if p)
        if not first or not last:
            warnings.append(f"{key}: нет полного имени/фамилии; новая запись не создаётся")
            continue
        # Только основной корпоративный email, не внешние контакты и не выдуманный адрес из логина.
        try:
            email = corporate_email(str(item.get("email") or ""))
        except ValueError:
            warnings.append(f"{key}: основной email отсутствует или его домен не разрешён; новая запись не создаётся")
            continue
        names = list(dict.fromkeys([name, " ".join(p for p in (first, middle, last) if p), f"{first} {last}"]))
        person = DirectoryPerson(key, name, email, names, enabled)
        people.append(person)
        if enabled and first and middle:
            initials[key] = f"{last} {first[0]}. {middle[0]}."
    counts = Counter(normalized_name(value) for value in initials.values())
    for person in people:
        short = initials.get(person.key)
        if short:
            if counts[normalized_name(short)] == 1:
                person.names.append(short)
            else:
                warnings.append(f"{person.key}: совпали фамилия и инициалы; короткий вариант не добавлен")
    return people, warnings


def plan_sync(existing, people):
    """Связывает по постоянному ID, а первый импорт — по точному email. По похожим ФИО не объединяет."""
    by_key = {row.directory_key: row for row in existing if row.directory_key}
    by_email = {row.email.casefold(): row for row in existing}
    claimed, changes, conflicts = set(), [], []
    seen_keys, seen_emails = set(), set()
    for person in people:
        if person.key in seen_keys or person.email in seen_emails:
            conflicts.append(f"{person.key}: повтор ID или основного email в ответе Яндекса")
            continue
        seen_keys.add(person.key)
        seen_emails.add(person.email)
        row = by_key.get(person.key)
        owner = by_email.get(person.email)
        if (row is not None and owner is not None and owner.id != row.id
                or row is None and owner is not None and owner.directory_key not in {None, person.key}):
            conflicts.append(f"{person.key}: email уже принадлежит другой записи; требуется ручная сверка")
            continue
        row = row or owner
        if row is not None:
            if row.id in claimed:
                conflicts.append(f"{person.key}: несколько сотрудников претендуют на одну локальную запись")
                continue
            claimed.add(row.id)
        names = list(person.names)
        # Ручной короткий вариант другого сотрудника не перезаписывается и не дублируется.
        for other in existing:
            if row is not None and other.id == row.id:
                continue
            manual = {normalized_name(v) for v in [other.name, *other.assignment_names]}
            names = [name for name in names if not (name.endswith(".") and normalized_name(name) in manual)]
        if row is None and not person.enabled:
            continue
        unchanged = row is not None and (row.directory_key, row.name, row.email, row.directory_names, row.directory_active) == (
            person.key, person.name, person.email, names, person.enabled)
        changes.append(("unchanged" if unchanged else "add" if row is None else "update", row, person, names))
    return changes, conflicts


async def sync_directory(session, users, org_id, *, apply=False):
    people, warnings = normalize_directory(org_id, users)
    statement = select(Employee).order_by(Employee.id)
    if apply:
        await session.execute(text("SELECT pg_advisory_xact_lock(3765011)"))
    existing = (await session.scalars(statement.with_for_update() if apply else statement)).all()
    changes, conflicts = plan_sync(existing, people)
    seen = {f"{org_id}:{item['id']}" for item in users}
    imported = {person.key for person in people}
    blocked = [row for row in existing if row.directory_key in seen - imported and row.directory_active is not False]
    result = {"fetched": len(users), "add": 0, "update": 0, "unchanged": 0, "block": len(blocked),
              "warnings": warnings, "conflicts": conflicts, "changes": [], "applied": False}
    for action, row, person, names in changes:
        result[action] += 1
        result["changes"].append({"action": action, "name": person.name, "email": person.email,
                                  "directory_key": person.key, "directory_active": person.enabled})
    for row in blocked:
        result["changes"].append({"action": "block", "name": row.name, "email": row.email,
                                  "directory_key": row.directory_key, "directory_active": False})
    if conflicts or not apply:
        return result
    now = datetime.now(timezone.utc)
    for action, row, person, names in changes:
        if row is None:
            row = Employee(name=person.name, email=person.email, assignment_names=[], active=True)
            session.add(row)
        row.directory_key, row.directory_names = person.key, names
        row.name, row.email, row.directory_active = person.name, person.email, person.enabled
        row.directory_synced_at = now
    # Если уже связанный сотрудник вернулся с непригодными ФИО/email, запрещаем отправку,
    # сохраняя старый адрес для истории. Отсутствующие в ответе записи не удаляем.
    for row in existing:
        if row.directory_key in seen - imported:
            row.directory_active = False
            row.directory_synced_at = now
    await session.commit()
    result["applied"] = True
    return result


async def sync_from_settings(session, *, apply=False):
    secret = settings.YANDEX_DIRECTORY_TOKEN
    users = await fetch_directory(settings.YANDEX_DIRECTORY_ORG_ID, secret.get_secret_value() if secret else "")
    return await sync_directory(session, users, str(int(settings.YANDEX_DIRECTORY_ORG_ID)), apply=apply)
