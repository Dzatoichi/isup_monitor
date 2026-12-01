"""Сохраняет позиции приказов и происхождение закрепления РП."""
from alembic import op
import sqlalchemy as sa

revision = "0010_assignment_orders"
down_revision = "0009_smr_general_roles"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("project_assignments", sa.Column("manager_source", sa.Text()))
    op.add_column("project_assignments", sa.Column("manager_stage", sa.Text()))
    op.create_table(
        "assignment_order_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("document_hash", sa.Text(), nullable=False),
        sa.Column("person", sa.Text(), nullable=False),
        sa.Column("position", sa.Text(), nullable=False),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("item_number", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("object_name", sa.Text(), nullable=False),
        sa.Column("oks_number", sa.BigInteger(), sa.ForeignKey("projects.oks_number")),
        sa.Column("note", sa.Text()),
        sa.UniqueConstraint("document_hash", "person", "section", "item_number"),
    )


def downgrade():
    op.drop_table("assignment_order_entries")
    op.drop_column("project_assignments", "manager_stage")
    op.drop_column("project_assignments", "manager_source")
