"""Сбор и чтение независимых снимков МЕГАПОЛИС."""
import asyncio
import ssl
from contextlib import aclosing
from datetime import datetime

import httpx
from sqlalchemy import select, text

from src.config import settings
from src.parser.megapolis.megapolis_client import ClientMP
from src.shared.database import db_helper

from .models import MegapolisSnapshot


class MegapolisError(ValueError):
    pass


def source_timestamp(value):
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            return parsed
    except (TypeError, ValueError):
        pass
    raise MegapolisError("МЕГАПОЛИС вернул некорректный max_updated_at")


async def collect_snapshot(client, *, page_size=200):
    catalog = await client.get_fields()
    fields = catalog.get("fields") if isinstance(catalog, dict) else None
    if not isinstance(fields, list) or not fields:
        raise MegapolisError("МЕГАПОЛИС не вернул справочник показателей")
    codes = set()
    for field in fields:
        code = field.get("id") if isinstance(field, dict) else None
        if type(code) not in (str, int) or not str(code).strip() or str(code) in codes:
            raise MegapolisError("В справочнике МЕГАПОЛИС отсутствует или повторяется код показателя")
        codes.add(str(code))

    objects = []
    seen = set()
    expected = None
    while True:
        offset = len(objects)
        response = await client.get_objects(limit=page_size, offset=offset)
        if not isinstance(response, dict) or "max_updated_at" not in response:
            raise MegapolisError("МЕГАПОЛИС вернул некорректную страницу реестра")
        total, items = response.get("total"), response.get("items")
        updated_at = source_timestamp(response["max_updated_at"])
        if (type(total) is not int or total < offset or not isinstance(items, list)
                or response.get("offset", offset) != offset or len(items) != min(page_size, total - offset)):
            raise MegapolisError("МЕГАПОЛИС вернул неполную или некорректную страницу реестра")
        if expected is not None and expected != (total, updated_at):
            raise MegapolisError("Реестр МЕГАПОЛИС изменился во время сбора. Повторите обновление")
        expected = total, updated_at
        for item in items:
            object_id = item.get("plan_object_id") if isinstance(item, dict) else None
            if type(object_id) is not int or object_id <= 0 or object_id in seen:
                raise MegapolisError("В реестре МЕГАПОЛИС отсутствует или повторяется ID объекта")
            if not isinstance(item.get("fields"), dict) or (item.get("name") is not None and not isinstance(item["name"], str)):
                raise MegapolisError("МЕГАПОЛИС вернул некорректную карточку объекта")
            seen.add(object_id)
            objects.append(item)
        if len(objects) == total:
            return MegapolisSnapshot(source_max_updated_at=updated_at, objects=objects, fields=fields)


def configured_client():
    token = settings.MP_TOKEN.get_secret_value().strip() if settings.MP_TOKEN else ""
    base_url = settings.MP_BASE_URL.strip()
    if not token or not base_url:
        raise MegapolisError("На сервере не настроены MP_BASE_URL и MP_TOKEN")
    try:
        url = httpx.URL(base_url)
        if url.scheme != "https" or not url.host:
            raise ValueError()
        verify = ssl.create_default_context(cafile=settings.MP_CA_FILE) if settings.MP_CA_FILE else True
        return ClientMP(base_url, token, verify=verify, api_prefix=settings.MP_API_PREFIX)
    except (OSError, httpx.InvalidURL, ValueError):
        raise MegapolisError("Проверьте адрес и файл TLS-сертификата МЕГАПОЛИС в настройках сервера") from None


async def refresh_snapshot():
    async with db_helper.session_factory.begin() as session:
        acquired = await session.scalar(text("SELECT pg_try_advisory_xact_lock(3765011)"))
        if not acquired:
            raise MegapolisError("Сбор снимка МЕГАПОЛИС уже выполняется")
        try:
            async with asyncio.timeout(60), aclosing(configured_client()) as client:
                snapshot = await collect_snapshot(client)
        except httpx.HTTPStatusError as error:
            raise MegapolisError(f"МЕГАПОЛИС вернул HTTP {error.response.status_code}") from None
        except (httpx.RequestError, httpx.InvalidURL, TimeoutError):
            raise MegapolisError("Не удалось прочитать МЕГАПОЛИС. Проверьте сеть и TLS") from None
        except MegapolisError:
            raise
        except ValueError:
            raise MegapolisError("МЕГАПОЛИС вернул некорректный JSON") from None
        session.add(snapshot)
        await session.flush()
    return snapshot_info(snapshot)


async def load_snapshot(session, snapshot_id):
    if snapshot_id is None:
        snapshot = await session.scalar(select(MegapolisSnapshot).order_by(MegapolisSnapshot.id.desc()).limit(1))
    else:
        snapshot = await session.get(MegapolisSnapshot, snapshot_id)
    if snapshot is None:
        raise MegapolisError("Снимок МЕГАПОЛИС не найден" if snapshot_id is not None
                             else "Нет снимка МЕГАПОЛИС. Запросите обновление реестра")
    return snapshot


def snapshot_info(snapshot):
    return {
        "source": "megapolis",
        "status": "ready",
        "snapshot_id": snapshot.id,
        "collected_at": snapshot.collected_at.isoformat(),
        "source_max_updated_at": snapshot.source_max_updated_at.isoformat() if snapshot.source_max_updated_at else None,
        "object_count": len(snapshot.objects),
        "field_count": len(snapshot.fields),
    }


def paginate(rows, page, size):
    if page < 1:
        raise MegapolisError("Номер страницы должен быть положительным")
    return rows[(page - 1) * size:page * size], (len(rows) + size - 1) // size


def read_objects(snapshot, query, plan_object_id, field_codes, page):
    selected_codes = list(dict.fromkeys(field_codes or []))
    if len(selected_codes) > 20:
        raise MegapolisError("Укажите до 20 кодов показателей за запрос")
    query = query.strip().casefold()
    rows = [item for item in snapshot.objects
            if (plan_object_id is None or item["plan_object_id"] == plan_object_id)
            and query in (item.get("name") or "").casefold()]
    if plan_object_id is not None and not rows:
        raise MegapolisError("Объект не найден в снимке МЕГАПОЛИС")
    items, pages = paginate(rows, page, 10)
    objects = []
    for item in items:
        row = {key: item.get(key) for key in ("plan_object_id", "name", "type", "source_updated_at", "updated_at")}
        if selected_codes:
            row["fields"] = {code: item["fields"].get(code) for code in selected_codes}
        elif plan_object_id is not None:
            row["fields"] = item["fields"]
        objects.append(row)
    return {**snapshot_info(snapshot), "matched_count": len(rows), "page": page, "page_count": pages, "objects": objects}


def read_fields(snapshot, query, page):
    query = query.strip().casefold()
    rows = [field for field in snapshot.fields
            if query in str(field["id"]).casefold() or query in str(field.get("caption") or "").casefold()]
    items, pages = paginate(rows, page, 30)
    return {**snapshot_info(snapshot), "matched_count": len(rows), "page": page, "page_count": pages, "fields": items}
