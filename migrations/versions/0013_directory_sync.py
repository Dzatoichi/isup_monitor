"""Привязка адресатов к сотрудникам Яндекс 360 без перезаписи ручных имён."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0013_directory_sync"
down_revision = "0012_mcp_registry_reports"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("notification_employees", sa.Column("directory_key", sa.String(128)))
    op.create_unique_constraint("uq_notification_employees_directory_key", "notification_employees", ["directory_key"])
    op.add_column("notification_employees", sa.Column("directory_names", postgresql.JSONB(), nullable=False, server_default="[]"))
    op.add_column("notification_employees", sa.Column("directory_active", sa.Boolean()))
    op.add_column("notification_employees", sa.Column("directory_synced_at", sa.DateTime(timezone=True)))


def downgrade():
    op.drop_constraint("uq_notification_employees_directory_key", "notification_employees", type_="unique")
    for name in ("directory_synced_at", "directory_active", "directory_names", "directory_key"):
        op.drop_column("notification_employees", name)
