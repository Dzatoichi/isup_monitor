"""Хранит завершённые снимки реестра МЕГАПОЛИС."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016_megapolis_snapshots"
down_revision = "0015_snapshot_coverage"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "megapolis_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("collected_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.Column("source_max_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("objects", postgresql.JSONB(), nullable=False),
        sa.Column("fields", postgresql.JSONB(), nullable=False),
    )


def downgrade():
    op.drop_table("megapolis_snapshots")
