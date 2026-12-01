"""Ручные пояснения ответственных к отставаниям и следующим действиям."""

from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.database import Base


class ProjectFollowUp(Base):
    __tablename__ = "project_followups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    oks_number: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.oks_number", ondelete="CASCADE"), index=True
    )
    reason: Mapped[str] = mapped_column(Text, default="")
    next_action: Mapped[str] = mapped_column(Text, default="")
    expected_on: Mapped[date | None] = mapped_column(Date)
    updated_by: Mapped[int] = mapped_column(ForeignKey("web_users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
