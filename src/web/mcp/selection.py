"""Точный состав запрошенной выгрузки: не выбираем первый из похожих объектов."""


def title_key(value):
    return " ".join((value or "").casefold().replace("ё", "е").split())


def select_objects(reports, oks_numbers=None, project_names=None, *, owner_selected=False):
    """Явные номера и названия объединяются; фильтр РП применяется к reports заранее."""
    oks_numbers, project_names = oks_numbers or [], project_names or []
    if len(oks_numbers) > 1000 or len(project_names) > 100:
        raise ValueError("Слишком много условий выбора объектов")
    if not oks_numbers and not project_names:
        if owner_selected:
            return [(number, report) for _, number, report in reports]
        raise ValueError("Укажите oks_numbers, project_names или manager_id для выбранных объектов")
    if any(type(number) is not int or not 0 < number <= 9223372036854775807 for number in oks_numbers):
        raise ValueError("Номера ОКС должны быть положительными целыми числами")
    by_number = {number: report for _, number, report in reports}
    selected = set(oks_numbers)
    if selected - by_number.keys():
        raise ValueError("Некоторые запрошенные ОКС отсутствуют в доступной выборке; проверьте номера и фильтр РП")
    for name in project_names:
        if not isinstance(name, str) or len(title_key(name)) < 3 or len(name) > 1000:
            raise ValueError("Название объекта должно содержать от 3 до 1000 символов")
        query = title_key(name)
        exact = [number for number, report in by_number.items() if title_key(report.get("Объект")) == query]
        matches = exact or [number for number, report in by_number.items() if query in title_key(report.get("Объект"))]
        if len(matches) != 1:
            raise ValueError(f"По названию «{name}» найдено {len(matches)} объектов. Используйте find_projects и уточните номера ОКС; первый объект автоматически не выбирается")
        selected.add(matches[0])
    return [(number, by_number[number]) for number in sorted(selected)]
