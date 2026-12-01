from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from .assignments_models import Assignment, AssignmentOrderEntry


class AssignmentDAO:
    @staticmethod
    async def order_groups(session):
        """Показывает весь приказ по сотрудникам, включая несопоставленные позиции."""
        entries = (await session.scalars(select(AssignmentOrderEntry).order_by(
            AssignmentOrderEntry.person, AssignmentOrderEntry.page, AssignmentOrderEntry.item_number,
        ))).all()
        groups = {}
        for entry in entries:
            group = groups.setdefault(entry.person, {"person": entry.person, "entries": [], "numbers": set()})
            group["entries"].append(entry)
            if entry.oks_number:
                group["numbers"].add(entry.oks_number)
        return list(groups.values())

    @staticmethod
    async def get_all(session):
        return (await session.scalars(select(Assignment).order_by(Assignment.oks_number))).all()

    @staticmethod
    async def save(session, rows):
        for values in rows:
            statement = insert(Assignment).values(**values)
            await session.execute(statement.on_conflict_do_update(
                index_elements=[Assignment.oks_number],
                set_={name: getattr(statement.excluded, name) for name in values if name != "oks_number"},
            ))
