"""Администрирование интеграции оператором сервера; секрет показывается один раз."""
import argparse
import asyncio
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.shared.database import db_helper
from src.web.users.users_models import User

from .mail import corporate_email
from .mcp_models import AccessToken, Employee, MailDelivery


async def run(args):
    async with db_helper.session_factory() as session:
        if args.command == "employee":
            email = corporate_email(args.email)
            employee = await session.scalar(select(Employee).where(Employee.email == email))
            if employee is None:
                employee = Employee(email=email)
                session.add(employee)
            employee.name = " ".join(args.name.split())
            employee.assignment_names = list(dict.fromkeys([employee.name, *args.assignment_name]))
            employee.active = True
            await session.commit()
            print(f"Сотрудник №{employee.id}: {employee.name}. Варианты закрепления: {', '.join(employee.assignment_names)}")
        elif args.command == "token":
            user = await session.get(User, args.user_id)
            if user is None or user.role == "guest":
                raise ValueError("Пользователь не найден или ему не назначена роль")
            if args.allow_send and user.role not in {"admin", "leadership", "manager", "deputy"}:
                raise ValueError("Этой роли не разрешена отправка")
            secret = secrets.token_urlsafe(48)
            token = AccessToken(token_hash=hashlib.sha256(secret.encode()).hexdigest(), user_id=user.id,
                                label=args.label, can_send=args.allow_send,
                                expires_at=datetime.now(timezone.utc) + timedelta(days=args.days), revoked=False)
            session.add(token)
            await session.commit()
            print(f"Ключ №{token.id}; пользователь №{user.id}; срок {args.days} дн. Сохраните секрет: повторно он не показывается.")
            print(secret)
        elif args.command == "revoke":
            token = await session.get(AccessToken, args.token_id)
            if token is None:
                raise ValueError("Ключ не найден")
            token.revoked = True
            await session.commit()
            print("Ключ отозван")
        elif args.command == "employees":
            for row in await session.scalars(select(Employee).order_by(Employee.id)):
                print(row.id, row.name, row.email, "активен" if row.active and row.directory_active is not False else "отключён")
        elif args.command == "sync-directory":
            from .directory import sync_from_settings
            try:
                result = await sync_from_settings(session, apply=args.apply)
            except IntegrityError:
                await session.rollback()
                raise ValueError("Конфликт записей справочника. Изменения отменены; повторите предварительную сверку") from None
            print("Синхронизация применена" if result["applied"] else "Предварительная сверка: изменения не применены")
            print(f"Получено: {result['fetched']}; добавить: {result['add']}; обновить: {result['update']}; заблокировать: {result['block']}; без изменений: {result['unchanged']}")
            for row in result["changes"]:
                if row["action"] != "unchanged":
                    print(row["action"], row["name"], row["email"], "действующий" if row["directory_active"] else "заблокирован/уволен/служебный")
            for message in result["warnings"]:
                print("Проверить:", message)
            for message in result["conflicts"]:
                print("Конфликт:", message)
            if result["conflicts"]:
                raise ValueError("Есть конфликты: ничего не применено. Сначала выполните ручную сверку")
        elif args.command == "disable-employee":
            employee = await session.get(Employee, args.employee_id)
            if employee is None:
                raise ValueError("Сотрудник не найден")
            employee.active = False
            await session.commit()
            print("Адресат отключён")
        elif args.command == "deliveries":
            for row in await session.scalars(select(MailDelivery).order_by(MailDelivery.created_at.desc()).limit(50)):
                print(row.id, row.created_at.isoformat(), row.status, row.recipient, f"снимок {row.snapshot_id}",
                      f"пользователь {row.user_id}", f"объектов {len(row.project_numbers)}",
                      f"Excel: {row.attachment_name}" if row.attachment_name else "без вложения")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    employee = sub.add_parser("employee", help="Добавить/обновить адресата по email")
    employee.add_argument("--name", required=True)
    employee.add_argument("--email", required=True)
    employee.add_argument("--assignment-name", action="append", default=[], help="Точное имя из закрепления; можно повторять")
    token = sub.add_parser("token", help="Выпустить индивидуальный ключ плагина")
    token.add_argument("--user-id", type=int, required=True)
    token.add_argument("--label", default="Алиса")
    token.add_argument("--allow-send", action="store_true")
    token.add_argument("--days", type=int, choices=range(1, 366), metavar="1..365", default=30)
    revoke = sub.add_parser("revoke")
    revoke.add_argument("token_id", type=int)
    sub.add_parser("employees")
    sync = sub.add_parser("sync-directory", help="Загрузить сотрудников Яндекс 360; по умолчанию только сверка")
    sync.add_argument("--apply", action="store_true", help="Применить изменения к локальному справочнику")
    disable = sub.add_parser("disable-employee")
    disable.add_argument("employee_id", type=int)
    sub.add_parser("deliveries")
    args = parser.parse_args()
    if args.command == "employee" and not args.name.strip():
        parser.error("ФИО не должно быть пустым")
    try:
        asyncio.run(run(args))
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
