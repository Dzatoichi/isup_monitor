"""Сопоставляет карточки ИСУП с проектами ЭДО по UUID интеграции."""

import asyncio
import re
from uuid import UUID
from playwright.async_api import Error as PlaywrightError

from .auth import RegistryOpenError


def bus_id(value):
    try:
        return str(UUID(value.strip())) if isinstance(value, str) else None
    except ValueError:
        return None


class EdoProjectResolver:
    def __init__(self, request):
        self.request = request
        self.lock = asyncio.Lock()
        self.index = None
        self.error = None

    async def resolve(self, card):
        identifiers = {identifier for key in ("attr_3369_", "attr_5459_")
                       if (identifier := bus_id(card.get(key)))}
        if not identifiers:
            raise RegistryOpenError("В карточке нет ID проекта ЭДО и UUID интеграции")
        if len(identifiers) != 1:
            raise RegistryOpenError("В карточке указаны разные UUID интеграции ЭДО; требуется сверка")
        identifier = next(iter(identifiers))
        if not identifiers:
            raise RegistryOpenError("В карточке нет ID проекта ЭДО и UUID интеграции")
        if len(identifiers) != 1:
            raise RegistryOpenError("В карточке указаны разные UUID интеграции ЭДО; требуется сверка")
        identifier = identifiers.pop()
        # Общий справочник загружается один раз, включая параллельный обход объектов.
        async with self.lock:
            if self.index is None and self.error is None:
                try:
                    response = await self.request("/api/project-service/projects")
                    try:
                        if not response.ok:
                            raise RegistryOpenError(f"Справочник проектов ЭДО вернул HTTP {response.status}")
                        rows = await response.json()
                    finally:
                        await response.dispose()
                    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                        raise RegistryOpenError("ЭДО вернуло некорректный справочник проектов")
                    index = {}
                    for row in rows:
                        external = bus_id(row.get("externalBusId"))
                        project_id = row.get("id")
                        if external and isinstance(project_id, str) and re.fullmatch(r"[0-9a-fA-F]{24}", project_id):
                            index.setdefault(external, set()).add(project_id)
                    self.index = index
                except (RegistryOpenError, PlaywrightError, ValueError) as error:
                    self.error = str(error) if isinstance(error, RegistryOpenError) else "Не удалось прочитать справочник проектов ЭДО"
        if self.error:
            raise RegistryOpenError(self.error)
        matches = self.index.get(identifier, set())
        if len(matches) > 1:
            raise RegistryOpenError("UUID интеграции соответствует нескольким проектам ЭДО; требуется сверка")
        if not matches:
            raise RegistryOpenError("По UUID интеграции проект не найден среди доступных проектов ЭДО")
        return next(iter(matches)), identifier
