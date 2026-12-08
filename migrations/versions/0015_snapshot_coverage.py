"""Хранит охват сбора отдельно от статуса качества снимка."""
from alembic import op
import sqlalchemy as sa

revision = "0015_snapshot_coverage"
down_revision = "0014_mail_excel"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("snapshots", sa.Column("coverage", sa.String(12), nullable=True))
    op.create_check_constraint(
        "ck_snapshot_coverage", "snapshots", "coverage IN ('full', 'limited', 'selected', 'archived')",
    )


def downgrade():
    op.drop_constraint("ck_snapshot_coverage", "snapshots", type_="check")
    op.drop_column("snapshots", "coverage")
