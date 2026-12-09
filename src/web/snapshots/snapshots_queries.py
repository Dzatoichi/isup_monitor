from sqlalchemy import and_, case, or_, select

from .snapshots_models import Snapshot


def registry_snapshot():
    return or_(
        and_(Snapshot.coverage == "full", Snapshot.status.in_(("ready", "partial"))),
        and_(Snapshot.coverage.is_(None), Snapshot.status == "ready"),
    )


def latest_available_snapshot(column=Snapshot):
    """Выбирает полный снимок, с резервом на старые ready с неизвестным охватом."""
    return (
        select(column)
        .where(registry_snapshot())
        .order_by(case((Snapshot.coverage == "full", 0), else_=1), Snapshot.exported_on.desc(), Snapshot.id.desc())
        .limit(1)
    )
