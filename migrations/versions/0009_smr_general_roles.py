"""Обязательные генеральные роли СМР по уточнению Игоря."""

from copy import deepcopy
from datetime import date
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009_smr_general_roles"
down_revision = "0008_project_followups"
branch_labels = None
depends_on = None

VERSION = "СМР: генеральные роли — уточнение Игоря 24.11.2026"


def upgrade():
    regulations = sa.table(
        "regulations", sa.column("id", sa.Integer), sa.column("version", sa.Text),
        sa.column("effective_on", sa.Date), sa.column("rules", JSONB),
    )
    connection = op.get_bind()
    effective_on = date(2026, 11, 25)
    current = connection.execute(sa.select(regulations.c.rules).where(
        regulations.c.effective_on <= effective_on
    ).order_by(regulations.c.effective_on.desc(), regulations.c.id.desc()).limit(1)).scalar_one_or_none()
    rules = deepcopy(current) if current is not None else {}
    roles = rules.setdefault("required_roles_by_stage", {}).setdefault("СМР", [])
    rules["required_roles_by_stage"]["СМР"] = list(dict.fromkeys([
        *roles, "GENERAL_DESIGNER", "GENERAL_CONTRACTOR",
    ]))
    # Создаём отдельную версию: старые снимки остаются привязаны к прежним правилам.
    connection.execute(regulations.insert().values(
        version=VERSION, effective_on=effective_on, rules=rules,
    ))


def downgrade():
    regulations = sa.table("regulations", sa.column("version", sa.Text))
    op.get_bind().execute(regulations.delete().where(regulations.c.version == VERSION))
