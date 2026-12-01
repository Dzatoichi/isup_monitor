"""Отправка только через служебный ящик с обязательной проверкой TLS."""
import re
import smtplib
import ssl
from email.message import EmailMessage

import certifi

from src.config import settings


def corporate_email(value: str) -> str:
    value = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+\.[a-z]{2,}", value):
        raise ValueError("Укажите один корректный адрес корпоративной почты")
    allowed = {domain.strip().lower() for domain in settings.MAIL_ALLOWED_DOMAINS}
    if not allowed or value.rsplit("@", 1)[1] not in allowed:
        raise ValueError("Домен адресата не разрешён в MAIL_ALLOWED_DOMAINS")
    return value


def check_mail_config():
    if not settings.MAIL_ENABLED:
        raise ValueError("Отправка отключена: MAIL_ENABLED=false")
    if not all((settings.MAIL_SMTP_HOST, settings.MAIL_SMTP_USER,
                settings.MAIL_SMTP_PASSWORD, settings.MAIL_FROM)):
        raise ValueError("Не настроен служебный почтовый ящик")
    corporate_email(settings.MAIL_FROM)


def submit_mail(recipient: str, subject: str, body: str, delivery_id: str,
                attachment_name: str | None = None, attachment_data: bytes | None = None):
    check_mail_config()
    recipient = corporate_email(recipient)
    message = EmailMessage()
    message["From"] = settings.MAIL_FROM
    message["To"] = recipient
    message["Subject"] = subject
    message["Message-ID"] = f"<isup-{delivery_id}@{settings.MAIL_FROM.rsplit('@', 1)[1]}>"
    message.set_content(body)
    if attachment_data is not None:
        if not attachment_name or not attachment_name.endswith(".xlsx") or len(attachment_data) > 10 * 1024 * 1024:
            raise ValueError("Некорректное Excel-вложение или превышен размер 10 МБ")
        message.add_attachment(attachment_data, maintype="application",
                               subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               filename=attachment_name)
    context = ssl.create_default_context(cafile=certifi.where())
    if settings.MAIL_SMTP_STARTTLS:
        connection = smtplib.SMTP(settings.MAIL_SMTP_HOST, settings.MAIL_SMTP_PORT, timeout=30)
    else:
        connection = smtplib.SMTP_SSL(settings.MAIL_SMTP_HOST, settings.MAIL_SMTP_PORT,
                                      timeout=30, context=context)
    with connection as smtp:
        if settings.MAIL_SMTP_STARTTLS:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
        smtp.login(settings.MAIL_SMTP_USER, settings.MAIL_SMTP_PASSWORD.get_secret_value())
        if smtp.send_message(message):
            raise smtplib.SMTPRecipientsRefused({recipient: (550, b"Recipient refused")})
