from typing import Annotated, Literal

from datetime import date

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from src.web.auth.auth_dependencies import Reader
from src.web.auth.auth_service import csrf_token
from src.web.dependencies import DatabaseSession
from src.web.snapshots.snapshots_service import SnapshotService
from src.web.users.users_service import UserService
from src.web.views import templates
from src.web.projects.followups import ProjectFollowUp
from src.web.auth.auth_router import read_protected_form
from src.parser.isup.report import REPORT_TIMEZONE

from .analytics_service import AnalyticsService
from .monitoring import paginate_monitoring
from src.web.regulations.regulations_models import Regulation
from src.web.regulations.regulations_schemas import TrafficRules


router = APIRouter(prefix="/analytics", include_in_schema=False)
Screen = Literal["summary", "problems", "completeness"]
TITLES = {"summary": "Сводка", "problems": "Проблемные объекты", "completeness": "Полнота данных"}


@router.get("/{screen}")
async def analytics_page(
    screen: Screen, request: Request, session: DatabaseSession, user: Reader,
    snapshot_id: Annotated[int | None, Query(gt=0, le=2147483647)] = None,
    page: Annotated[int, Query(ge=1, le=2147483647)] = 1,
    search: Annotated[str, Query(max_length=500)] = "",
):
    scope = await UserService.project_scope(session, user)
    context = {"user": user, "csrf": csrf_token(request), "screen": screen, "title": TITLES[screen],
               "search": search, "report_timezone": REPORT_TIMEZONE}
    try:
        snapshot = await SnapshotService.resolve(session, snapshot_id)
    except HTTPException as error:
        if error.status_code not in {404, 409}:
            raise
        context["error"] = error.detail
    else:
        context["snapshot"] = snapshot
        if screen == "summary":
            regulation = await session.get(Regulation, snapshot.regulation_id) if snapshot.regulation_id else None
            context["traffic_rules"] = TrafficRules.model_validate(regulation.rules if regulation else {}).model_dump()
            context["metrics"], context["weeks"] = await AnalyticsService.summary(session, snapshot, scope)
            monitoring = await AnalyticsService.monitoring(session, snapshot, scope)
            context.update(paginate_monitoring(monitoring, page, search=search))
        elif screen == "problems":
            context["rows"] = await AnalyticsService.problems(session, snapshot, scope)
            numbers = [number for number, _, _ in context["rows"]]
            records = await session.scalars(
                select(ProjectFollowUp).where(ProjectFollowUp.oks_number.in_(numbers))
                .order_by(ProjectFollowUp.updated_at.desc(), ProjectFollowUp.id.desc())
            ) if numbers else []
            latest = {}
            for item in records:
                latest.setdefault(item.oks_number, item)
            context["followups"] = latest
            context["can_edit_followups"] = user.role in {"admin", "leadership", "manager", "deputy"}
        else:
            context["rows"] = await AnalyticsService.completeness(session, snapshot, scope)
    return templates.TemplateResponse(request, "analytics.html", context)


@router.post("/projects/{oks_number}/follow-up")
async def save_follow_up(
    request: Request,
    session: DatabaseSession,
    user: Reader,
    oks_number: int = Path(gt=0, le=9223372036854775807),
    snapshot_id: int = Query(gt=0, le=2147483647),
):
    """Сохраняет пояснение причины и план действий, указанные ответственным человеком."""
    if user.role not in {"admin", "leadership", "manager", "deputy"}:
        raise HTTPException(403, "Нет прав для изменения пояснения")
    await UserService.check_project(session, user, oks_number)
    form = await read_protected_form(request)
    reason = form.get("reason", "").strip()
    next_action = form.get("next_action", "").strip()
    if len(reason) > 4000 or len(next_action) > 4000:
        raise HTTPException(422, "Пояснение и план действий должны быть короче 4000 символов")
    raw_date = form.get("expected_on", "").strip()
    try:
        expected_on = date.fromisoformat(raw_date) if raw_date else None
    except ValueError:
        raise HTTPException(422, "Проверьте ожидаемую дату") from None
    item = ProjectFollowUp(oks_number=oks_number, reason=reason, next_action=next_action,
                           expected_on=expected_on, updated_by=user.id)
    session.add(item)
    await session.commit()
    return RedirectResponse(f"/analytics/problems?snapshot_id={snapshot_id}", status_code=303)
