from __future__ import annotations

from urllib.parse import urlencode, urlparse

from sfrfr.core.config import get_settings

# Клиентский бот MAX (отображаемое имя на business.max.ru, 2026)
MAX_CLIENT_BOT_DISPLAY_NAME = "Проверка стажа-личный бот"
MAX_CLIENT_BOT_USERNAME = "id8905998693_1_bot"


def _admin_origin() -> str | None:
    """Только scheme+host: ADMIN_PUBLIC_URL без хвоста ?view=cases и путей."""
    raw = (get_settings().admin_public_url or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    if not parsed.netloc:
        return None
    scheme = parsed.scheme or "https"
    return f"{scheme}://{parsed.netloc}".rstrip("/")


def admin_case_url(case_id: str | None) -> str | None:
    cid = (case_id or "").strip()
    if len(cid) < 32:
        return None
    origin = _admin_origin()
    if not origin:
        return None
    # case= в query — запас, если MAX/браузер обрежет путь /c/{uuid}.
    q = urlencode({"case": cid, "view": "cases"})
    return f"{origin}/c/{cid}?{q}"


def admin_case_max_reply_url(case_id: str | None) -> str | None:
    """Кабинет сотрудника → дело → чат с клиентом.

    Путь ``/c/{uuid}`` + ``case=`` в query (MAX часто режет path, query остаётся).
    ``focus=chat`` в query (не hash): почта и MAX отрезают ``#…``.
    """
    cid = (case_id or "").strip()
    if len(cid) < 32:
        return None
    origin = _admin_origin()
    if not origin:
        return None
    q = urlencode({"case": cid, "view": "cases", "focus": "chat"})
    return f"{origin}/c/{cid}?{q}"


def max_dialog_url(case_id: str | None = None) -> str | None:
    """Кликабельная ссылка для amo: ответ клиенту через кабинет (не бот)."""
    return admin_case_max_reply_url(case_id)


def staff_max_login_url() -> str:
    """Ops-бот для входа сотрудника в веб-кабинет (ТЗ-25)."""
    settings = get_settings()
    return (settings.max_ops_chat_url or settings.max_chat_url or "").strip()


def max_business_dialogs_url() -> str:
    """Раздел диалогов бота в MAX Business (ручной поиск по user_id)."""
    settings = get_settings()
    default = "https://business.max.ru/self"
    return (settings.max_business_dialogs_url or default).strip().rstrip("/")


def max_operator_reply_hint(max_user_id: str | None) -> str | None:
    """
    Прямого URL на переписку клиента с ботом у MAX нет.
    Для amo — короткая подсказка; основная ссылка — MAX_DIALOG_URL (кабинет).
    """
    uid = (max_user_id or "").strip()
    if not uid:
        return "Ответ: amo → Чаты (виджет MAX). Запасной: кабинет admin → «Написать в MAX»."
    bot = MAX_CLIENT_BOT_DISPLAY_NAME
    user = MAX_CLIENT_BOT_USERNAME
    return (
        f"MAX user_id {uid}. Основной ответ: amo → Чаты → диалог клиента. "
        f"Запасной: поле «Диалог MAX» (admin). "
        f"Или MAX Business → «{bot}» ({user}) → Диалоги → {uid}."
    )