from sqlalchemy import select

from .snapshots_models import Snapshot


def latest_available_snapshot(column=Snapshot):
    """Выбирает последний снимок, доступный для отчётов и закреплений."""
    return (
        select(column)
        .where(Snapshot.status.in_(("ready", "partial")))
        .order_by(Snapshot.exported_on.desc(), Snapshot.id.desc())
        .limit(1)
    )
