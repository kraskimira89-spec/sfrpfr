"""Исходящая почта через SMTP XOAUTH2 (Яндекс Почта)."""

from __future__ import annotations

import base64
import logging
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Any

from sfrfr.core.config import get_settings
from sfrfr.integrations.yandex_workspace.oauth import token_available, workspace_email

logger = logging.getLogger(__name__)

# GoTrue Send Email Hook ждёт ответ ≤5 с: Postbox должен быстро отвалиться,
# чтобы успел fallback на SMTP (~0.4 с).
_POSTBOX_TIMEOUT_SEC = 2.5


def _xoauth2_plain(user: str, access_token: str) -> str:
    """Незакодированная строка XOAUTH2 (smtplib.auth сам сделает base64)."""
    return f"user={user}\x01auth=Bearer {access_token}\x01\x01"


_PDN_SNILS = re.compile(r"\b\d{3}[- ]?\d{3}[- ]?\d{3}[ ]?\d{2}\b")
_PDN_MONEY = re.compile(r"(?i)\b\d{4,}\s*(?:₽|руб\.?)")
_PDN_WORD = re.compile(r"(?i)\b(снилс|snils|паспорт|passport)\b")


def redact_outbound_body(body: str) -> str:
    """Убрать типичные ПДн-маркеры из исходящего письма (модерация / relay WP)."""
    redacted = _PDN_SNILS.sub("[номер]", body or "")
    redacted = _PDN_MONEY.sub("[сумма]", redacted)
    return _PDN_WORD.sub("[…]", redacted)


def _xoauth2_string(user: str, access_token: str) -> str:
    """Base64 для ручного AUTH (тесты / отладка)."""
    return base64.b64encode(_xoauth2_plain(user, access_token).encode("utf-8")).decode("ascii")


_TEMPLATES: dict[str, tuple[str, str]] = {
    "request_docs": (
        "Проверка стажа: нужны документы",
        (
            "Здравствуйте!\n\n"
            "Мы получили вашу заявку на проверку стажа (дело {case_id}).\n"
            "Пожалуйста, пришлите выписку ИЛС (PDF с Госуслуг) и сканы трудовой "
            "в чат MAX или загрузите в личный кабинет на сайте — "
            "на это письмо вложениями не отвечайте.\n\n"
            "Кабинет: {cabinet_url}\n"
            "С уважением,\nСервис «Проверка стажа»"
        ),
    ),
    "reminder": (
        "Проверка стажа: напоминание",
        (
            "Здравствуйте!\n\n"
            "Напоминаем про дело {case_id}: если документы ещё не переданы — "
            "пришлите их в чат MAX или загрузите в личном кабинете на сайте "
            "({cabinet_url}).\n\n"
            "С уважением,\nСервис «Проверка стажа»"
        ),
    ),
    "custom": (
        "Проверка стажа",
        "{body}",
    ),
}


def _send_via_smtp(
    *,
    to: str,
    subject: str,
    body: str,
    html: str,
    from_name: str,
    template: str,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> dict[str, Any]:
    """Workspace SMTP (XOAUTH2). Вызывается напрямую или как fallback после Postbox."""
    settings = get_settings()
    if not settings.yandex_mail_enabled:
        return {"ok": False, "skipped": True, "reason": "YANDEX_MAIL_ENABLED=false"}
    if not token_available():
        return {"ok": False, "skipped": True, "reason": "no YANDEX_OAUTH_ACCESS_TOKEN"}

    to_addr = (to or "").strip()
    display = (from_name or "").strip() or "Проверка стажа"
    files = list(attachments or [])
    from_addr = workspace_email()
    from_header = formataddr((display, from_addr))
    token = (settings.yandex_oauth_access_token or "").strip()

    msg = EmailMessage()
    msg["From"] = from_header
    msg["To"] = to_addr
    msg["Subject"] = subject
    message_id = make_msgid(domain="proverkastaza.ru")
    msg["Message-ID"] = message_id
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    for fname, data, mime in files:
        maintype, _, subtype = mime.partition("/")
        if not subtype:
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(
            data,
            maintype=maintype,
            subtype=subtype,
            filename=fname,
        )

    try:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL("smtp.yandex.ru", 465, context=context, timeout=30) as smtp:
            smtp.ehlo()
            smtp.auth("XOAUTH2", lambda _challenge=None: _xoauth2_plain(from_addr, token))
            smtp.send_message(msg)
        return {
            "ok": True,
            "to": to_addr,
            "from": from_header,
            "template": template,
            "subject": subject,
            "message_id": message_id.strip("<>"),
            "provider": "yandex_smtp",
            "attachments": [n for n, _, _ in files],
        }
    except smtplib.SMTPAuthenticationError as exc:
        detail = (
            exc.smtp_error.decode("utf-8", errors="replace")
            if isinstance(exc.smtp_error, bytes)
            else str(exc.smtp_error)
        )[:300]
        hint = None
        low = detail.lower()
        if "access rights" in low or "прав" in low:
            hint = (
                "Включите в настройках Яндекс Почты: «Почтовые клиенты» → IMAP "
                "и «Пароли приложений и OAuth-токены»; в OAuth-приложении — scope mail:smtp"
            )
        return {
            "ok": False,
            "error": "smtp_auth_failed",
            "smtp_code": exc.smtp_code,
            "detail": detail,
            "hint": hint,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]}


def send_mail(
    *,
    to: str,
    template: str = "request_docs",
    case_id: str | None = None,
    subject: str | None = None,
    body: str | None = None,
    html: str | None = None,
    from_name: str | None = None,
    track_links: bool = True,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> dict[str, Any]:
    """Отправить письмо. Без СНИЛС/OCR/signed Storage URL в шаблонах.

    Канал: Yandex Cloud Postbox (если включён) → при ошибке Workspace SMTP.
    Вложения (``attachments``: имя, байты, mime) — только через SMTP; Postbox
    с вложениями не имитируем.
    """
    settings = get_settings()
    to_addr = (to or "").strip()
    if "@" not in to_addr:
        return {"ok": False, "error": "invalid_to"}

    tpl_key = template if template in _TEMPLATES else "custom"
    tpl_subject, tpl_body = _TEMPLATES[tpl_key]
    cabinet = (settings.cabinet_public_url or "").rstrip("/") + "/"
    fmt = {
        "case_id": (case_id or "—")[:36],
        "cabinet_url": cabinet,
        "body": (body or "").strip() or "Сообщение от сервиса «Проверка стажа».",
    }
    final_subject = (subject or tpl_subject).format(**fmt)[:200]
    final_body = redact_outbound_body(tpl_body.format(**fmt))
    html_body = redact_outbound_body((html or "").strip()) if (html or "").strip() else ""
    display = (from_name or "").strip() or "Проверка стажа"
    files = [
        (str(name or "file")[:180], data, str(mime or "application/octet-stream"))
        for name, data, mime in (attachments or [])
        if data
    ]

    from sfrfr.integrations.yandex_postbox import postbox_configured, send_email_postbox

    if postbox_configured() and not files:
        result = send_email_postbox(
            to=to_addr,
            subject=final_subject,
            text=final_body,
            html=html_body or None,
            from_name=display,
            track_links=track_links,
            timeout_sec=_POSTBOX_TIMEOUT_SEC,
        )
        if result.get("ok"):
            return {**result, "template": tpl_key}
        logger.warning(
            "postbox send failed, falling back to smtp: %s",
            str(result.get("error") or result.get("reason") or "send_failed")[:120],
        )

    return _send_via_smtp(
        to=to_addr,
        subject=final_subject,
        body=final_body,
        html=html_body,
        from_name=display,
        template=tpl_key,
        attachments=files,
    )
