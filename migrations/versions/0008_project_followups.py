"""Пояснения ответственных по проблемным объектам."""

from alembic import op
import sqlalchemy as sa


revision = "0008_project_followups"
down_revision = "0007_pir_documents"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "project_followups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("oks_number", sa.BigInteger(), sa.ForeignKey("projects.oks_number", ondelete="CASCADE"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("next_action", sa.Text(), nullable=False, server_default=""),
        sa.Column("expected_on", sa.Date()),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("web_users.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_project_followups_oks_number", "project_followups", ["oks_number"])


def downgrade():
    op.drop_index("ix_project_followups_oks_number", table_name="project_followups")
    op.drop_table("project_followups")
