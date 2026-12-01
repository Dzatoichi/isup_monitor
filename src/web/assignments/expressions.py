"""Текущие закрепления поверх последнего снимка без перезаписи его истории."""

from sqlalchemy import Text, case, func, literal, select, or_
from sqlalchemy.dialects.postgresql import JSONB

from src.web.projects.projects_model import ProjectSnapshot
from src.web.snapshots.models import Snapshot

from .models import Assignment


def current_project_report():
    """Строит SQL-представление последнего снимка с текущими закреплениями. Сохранённый снимок не перезаписывается."""
    latest = (
        select(Snapshot.id)
        .where(Snapshot.status.in_(("ready", "partial")))
        .order_by(Snapshot.exported_on.desc(), Snapshot.id.desc())
        .limit(1).scalar_subquery()
    )
    fields = []
    for source_key, label, assigned in (
        ("project_manager", "Руководитель проекта", Assignment.manager),
        ("construction_deputy", "Строительный заместитель", Assignment.deputy),
    ):
        from_assignment = ProjectSnapshot.source_data["_assignment_fields"].contains([source_key])
        original = case(
            (from_assignment, literal(None, type_=Text)),
            else_=func.coalesce(
                func.nullif(func.btrim(ProjectSnapshot.source_data[source_key].astext), ""),
                func.nullif(func.btrim(ProjectSnapshot.report_data[label].astext), ""),
            ),
        )
        fallback = func.nullif(func.btrim(assigned), "")
        if source_key == "project_manager":
            applicable = or_(Assignment.manager_stage.is_(None), Assignment.manager_stage == ProjectSnapshot.stage)
            fallback = case((applicable, fallback), else_=literal(None, type_=Text))
            # Подтверждённое закрепление приказом важнее общей роли участника ЭДО.
            value = case(
                (Assignment.manager_source.is_not(None), func.coalesce(fallback, original)),
                else_=func.coalesce(original, fallback),
            )
        else:
            value = func.coalesce(original, fallback)
        fields.extend((label, value))
    amended = ProjectSnapshot.report_data.op("||")(func.jsonb_build_object(*fields))
    return case(
        (ProjectSnapshot.snapshot_id == latest, amended),
        else_=ProjectSnapshot.report_data,
    ).cast(JSONB)
