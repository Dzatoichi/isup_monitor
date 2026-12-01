from sqlalchemy import BigInteger, ForeignKey, Text, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from src.shared.database import Base


class Assignment(Base):
    """Резервные закрепления по приказу заказчика."""
    __tablename__ = "project_assignments"

    oks_number: Mapped[int] = mapped_column(BigInteger, ForeignKey("projects.oks_number"), primary_key=True)
    manager: Mapped[str | None] = mapped_column(Text)
    manager_email: Mapped[str | None] = mapped_column(Text)
    manager_position: Mapped[str | None] = mapped_column(Text)
    manager_source: Mapped[str | None] = mapped_column(Text)
    manager_stage: Mapped[str | None] = mapped_column(Text)
    deputy: Mapped[str | None] = mapped_column(Text)
    deputy_email: Mapped[str | None] = mapped_column(Text)
    deputy_position: Mapped[str | None] = mapped_column(Text)


class AssignmentOrderEntry(Base):
    """Позиция приказа, включая объекты, ещё не сопоставленные с реестром ИСУП."""
    __tablename__ = "assignment_order_entries"
    __table_args__ = (UniqueConstraint("document_hash", "person", "section", "item_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document: Mapped[str] = mapped_column(Text)
    document_hash: Mapped[str] = mapped_column(Text)
    person: Mapped[str] = mapped_column(Text)
    position: Mapped[str] = mapped_column(Text)
    section: Mapped[str] = mapped_column(Text)
    item_number: Mapped[int] = mapped_column(Integer)
    page: Mapped[int] = mapped_column(Integer)
    object_name: Mapped[str] = mapped_column(Text)
    oks_number: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("projects.oks_number"))
    note: Mapped[str | None] = mapped_column(Text)
