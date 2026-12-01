"""Разделяет адресата письма и состав объектов общей сводки."""
from alembic import op
import sqlalchemy as sa

revision = "0012_mcp_registry_reports"
down_revision = "0011_mcp_mail"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("mcp_mail_deliveries", sa.Column("report_scope", sa.String(16), nullable=False,
                                                server_default="employee"))


def downgrade():
    op.drop_column("mcp_mail_deliveries", "report_scope")
