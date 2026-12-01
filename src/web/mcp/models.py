from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, LargeBinary, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.database import Base


class Employee(Base):
    """Проверенное соответствие сотрудника, корпоративной почты и имени в закреплениях."""
    __tablename__ = "notification_employees"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text, unique=True)
    assignment_names: Mapped[list] = mapped_column(JSONB)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    directory_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    directory_names: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    directory_active: Mapped[bool | None] = mapped_column(Boolean)
    directory_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AccessToken(Base):
    """Индивидуальный доступ плагина: хранится только хеш секрета."""
    __tablename__ = "mcp_access_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("web_users.id"))
    label: Mapped[str] = mapped_column(Text)
    can_send: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)


class MailDelivery(Base):
    """Неизменяемый подготовленный отчёт и результат попытки отправки."""
    __tablename__ = "mcp_mail_deliveries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("web_users.id"))
    employee_id: Mapped[int] = mapped_column(ForeignKey("notification_employees.id"))
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("snapshots.id"))
    report_scope: Mapped[str] = mapped_column(String(16), default="employee", server_default="employee")
    recipient: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    project_numbers: Mapped[list] = mapped_column(JSONB)
    selection: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    attachment_name: Mapped[str | None] = mapped_column(Text)
    attachment_data: Mapped[bytes | None] = mapped_column(LargeBinary)
    attachment_sha256: Mapped[str | None] = mapped_column(String(64))
    dedup_key: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
