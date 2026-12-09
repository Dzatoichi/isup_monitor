from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.database import Base


class MegapolisSnapshot(Base):
    __tablename__ = "megapolis_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    source_max_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    objects: Mapped[list[dict]] = mapped_column(JSONB)
    fields: Mapped[list[dict]] = mapped_column(JSONB)
