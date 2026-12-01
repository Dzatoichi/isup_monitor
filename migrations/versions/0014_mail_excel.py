"""Критерии выборки и неизменяемое Excel-вложение письма."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0014_mail_excel"
down_revision = "0013_directory_sync"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("mcp_mail_deliveries", sa.Column("selection", postgresql.JSONB(), nullable=False, server_default="{}"))
    op.add_column("mcp_mail_deliveries", sa.Column("attachment_name", sa.Text()))
    op.add_column("mcp_mail_deliveries", sa.Column("attachment_data", sa.LargeBinary()))
    op.add_column("mcp_mail_deliveries", sa.Column("attachment_sha256", sa.String(64)))


def downgrade():
    for name in ("attachment_sha256", "attachment_data", "attachment_name", "selection"):
        op.drop_column("mcp_mail_deliveries", name)
