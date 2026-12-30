"""Обработка апдейтов MAX → кейс SFRFR."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from sfrfr.core.case_store import get_case_store
from sfrfr.core.config import get_settings
from sfrfr.integrations.max.attachments import (
    download_file,
    extract_downloadable_files,
    has_media_attachments,
)
from sfrfr.integrations.max.channel_ids import remember_chat_id
from sfrfr.integrations.max.client import (
    MaxBotClient,
    inline_buttons_keyboard,
    inline_callback_keyboard,
    inline_channel_choice_keyboard,
    inline_confirm_login_keyboard,
)
from sfrfr.integrations.max.intake import (
    CALL_OPERATOR_LABEL,
    CALLBACK_REQUEST_LABEL,
    CALLBACK_REQUEST_NEED_PHONE,
    CALLBACK_REQUEST_PAYLOAD,
    CALLBACK_REQUEST_PROMPT,
    CALLBACK_REQUEST_THANKS,
    DOCS_BASE_TEXT,
    DOCS_GOSUSLUGI_TEXT,
    DOCS_INFO_TEXT,
    DOCS_MISSING_TEXT,
    DOCS_SPECIAL_TEXT,
    DOCS_STAZH_TEXT,
    EMP_HOWTO_TEXT,
    ILS_HOWTO_MFC_TEXT,
    ILS_HOWTO_TEXT,
    SUMMARY_TEXT,
    UPLOAD_BLOCKED_TEXT,
    WELCOME_TEXT,
    cabinet_url_for_case,
    clear_callback_waiting,
    docs_info_keyboard,
    docs_request_keyboard,
    docs_section_keyboard,
    emp_howto_keyboard,
    employment_keyboard,
    employment_question,
    format_welcome_text,
    get_intake_store,
    goal_keyboard,
    ils_howto_keyboard,
    ils_keyboard,
    ils_question,
    is_callback_waiting,
    mark_callback_waiting,
    parse_callback_contact,
    pension_keyboard,
    pension_question,
    problem_keyboard,
    problem_question,
    problem_type_for_goal,
    summary_keyboard,
    upload_blocked_keyboard,
    welcome_parts,
    whom_keyboard,
)
from sfrfr.models.case_status import CaseStatus, status_label_ru
from sfrfr.ops.auth_log import auth_event
from sfrfr.security.login_otp import (
    CONFIRM_WEB_LOGIN_CALLBACK,
    CONFIRM_WEB_LOGIN_LABEL,
    GET_CODE_CALLBACK,
    GET_CODE_IN_BROWSER_LABEL,
    OPEN_CABINET_BUTTON_LABEL,
    START_DIALOG_CALLBACK,
    START_DIALOG_LABEL,
    ask_code_from_login_page,
    cabinet_login_with_verify_url,
    channel_choice_after_login_message,
    confirm_web_login_message,
    issue_login_link,
    login_code_message,
)
from sfrfr.security.login_pending import (
    approve,
    attach_otp_verify_ticket,
    bind_max_by_code,
    ensure_pending_for_max,
    get_pending,
    latest_for_max,
    manager_callback_payload_for,
    mark_manager_notified,
    mark_pending_manager,
    parse_confirm_callback,
    parse_manager_callback,
)

logger = logging.getLogger(__name__)

_RECENT_CALLBACK_LOCK = threading.RLock()
_RECENT_CALLBACKS: dict[tuple[str, str], float] = {}
_RECENT_CALLBACK_TTL_SEC = 12.0


@dataclass
class MaxHandleResult:
    ok: bool
    action: str
    case_id: str | None = None
    reply: str | None = None
    detail: str = ""


_LOGIN_TRIGGERS = frozenset(
    {
        "/login",
        "войти",
        "вход",
        CONFIRM_WEB_LOGIN_LABEL.lower(),
        GET_CODE_IN_BROWSER_LABEL.lower(),
        "получить код",
        "получить код для входа",
        "подтвердить вход",
        CONFIRM_WEB_LOGIN_CALLBACK,
        GET_CODE_CALLBACK,
        "confirm_web_login",
        "get_login_code",
    }
)

_START_TRIGGERS = frozenset(
    {
        "/start",
        "старт",
        "начать",
        START_DIALOG_LABEL.lower(),
        START_DIALOG_CALLBACK,
    }
)


def _user_id(update: dict[str, Any]) -> str | None:
    for key in ("user_id", "sender_id", "from_id"):
        if key in update and update[key] is not None:
            return str(update[key])
    callback = update.get("callback") or {}
    if isinstance(callback, dict):
        user = callback.get("user") or callback.get("from") or {}
        if isinstance(user, dict) and user.get("user_id") is not None:
            return str(user["user_id"])
        if callback.get("user_id") is not None:
            return str(callback["user_id"])
    message = update.get("message") or update.get("message_created") or {}
    if isinstance(message, dict):
        sender = message.get("sender") or message.get("from") or {}
        if isinstance(sender, dict) and sender.get("user_id") is not None:
            return str(sender["user_id"])
        if message.get("user_id") is not None:
            return str(message["user_id"])
    user = update.get("user") or {}
    if isinstance(user, dict) and user.get("user_id") is not None:
        return str(user["user_id"])
    return None


def _user_dict(update: dict[str, Any]) -> dict[str, Any]:
    for key in ("user", "sender", "from"):
        raw = update.get(key)
        if isinstance(raw, dict) and raw:
            return raw
    callback = update.get("callback") or {}
    if isinstance(callback, dict):
        for key in ("user", "from"):
            raw = callback.get(key)
            if isinstance(raw, dict) and raw:
                return raw
    message = update.get("message") or update.get("message_created") or {}
    if isinstance(message, dict):
        for key in ("sender", "from", "user"):
            raw = message.get(key)
            if isinstance(raw, dict) and raw:
                return raw
    return {}


def _display_name_from_update(update: dict[str, Any], user_id: str | None = None) -> str | None:
    """Имя для обращения: first_name из MAX (или имя+отчество), без фамилии."""
    from sfrfr.utils.person_name import welcome_salutation

    user = _user_dict(update)
    # Сначала только first_name профиля — так не перепутаем с фамилией.
    for key in ("first_name", "firstName"):
        val = user.get(key)
        if isinstance(val, str) and val.strip():
            how = welcome_salutation(val.strip())
            if how:
                return how
    name = user.get("name")
    if isinstance(name, str) and name.strip():
        how = welcome_salutation(name.strip())
        if how:
            return how
    if user_id:
        row = _client_row_by_max(user_id)
        if row:
            how = welcome_salutation(row.get("full_name"))
            if how:
                return how
            # Fallback: first_name из clients, если колонка есть.
            how = welcome_salutation(row.get("first_name"))
            if how:
                return how
    return None


def _welcome_for_update(update: dict[str, Any], user_id: str | None) -> str:
    return format_welcome_text(display_name=_display_name_from_update(update, user_id))


_last_max_display_names: dict[str, str] = {}


def _remember_max_display_name(user_id: str | None, display_name: str | None) -> None:
    """Имя из MAX (Владимир) — в clients.full_name, чтобы шапка чата совпала с приветствием."""
    mid = str(user_id or "").strip()
    name = (display_name or "").strip()
    if not mid or not name:
        return
    _last_max_display_names[mid] = name
    try:
        from sfrfr.db.client_channels import ClientChannelRepository

        ClientChannelRepository().apply_max_display_name(mid, name)
    except Exception:  # noqa: BLE001
        logger.debug("remember max display name skipped max=%s", mid, exc_info=True)

def _chat_id(update: dict[str, Any]) -> int | str | None:
    if update.get("chat_id") is not None:
        return update["chat_id"]
    callback = update.get("callback") or {}
    if isinstance(callback, dict):
        if callback.get("chat_id") is not None:
            return callback["chat_id"]
        msg = callback.get("message") or {}
        if isinstance(msg, dict) and msg.get("chat_id") is not None:
            return msg["chat_id"]
    message = update.get("message") or {}
    if isinstance(message, dict):
        if message.get("chat_id") is not None:
            return message["chat_id"]
        recipient = message.get("recipient") or {}
        if isinstance(recipient, dict) and recipient.get("chat_id") is not None:
            return recipient["chat_id"]
    recipient = update.get("recipient") or {}
    if isinstance(recipient, dict) and recipient.get("chat_id") is not None:
        return recipient["chat_id"]
    chat = update.get("chat")
    if isinstance(chat, dict) and chat.get("chat_id") is not None:
        return chat["chat_id"]
    if isinstance(chat, dict) and chat.get("id") is not None:
        return chat["id"]
    return None


def _looks_like_channel_update(update: dict[str, Any]) -> bool:
    """Эвристика: событие из канала (не личный диалог)."""
    for key in ("chat", "recipient", "message"):
        block = update.get(key)
        if isinstance(block, dict):
            chat_type = str(block.get("type") or block.get("chat_type") or "").upper()
            if chat_type in {"CHANNEL", "CHAT"}:
                return True
            nested = block.get("chat") or block.get("recipient")
            if isinstance(nested, dict):
                nested_type = str(nested.get("type") or nested.get("chat_type") or "").upper()
                if nested_type in {"CHANNEL", "CHAT"}:
                    return True
    return False


def _append_client_case_message(
    *,
    case_id: str | None,
    text: str,
    max_user_id: str | None = None,
    external_message_id: str | None = None,
) -> dict[str, Any] | None:
    """Сохранить текст клиента в ленту дела (или в буфер до появления дела)."""
    from sfrfr.integrations.max.case_chat_log import append_client_case_message

    return append_client_case_message(
        case_id=case_id,
        max_user_id=max_user_id,
        text=text,
        external_message_id=external_message_id,
    )


def _resolve_case_id_by_max_user(user_id: str | None) -> str | None:
    mid = str(user_id or "").strip()
    if not mid:
        return None
    try:
        from sfrfr.db.session import get_supabase_client

        client_row = (
            get_supabase_client()
            .table("clients")
            .select("id")
            .eq("max_user_id", mid)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not client_row:
            return None
        client_id = client_row[0].get("id")
        cases = (
            get_supabase_client()
            .table("cases")
            .select("id")
            .eq("client_id", client_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not cases:
            return None
        cid = str(cases[0].get("id") or "")
        return cid if len(cid) >= 32 else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("resolve case by max_user failed: %s", exc)
        return None


def _append_bot_case_message(
    *,
    case_id: str | None,
    text: str,
    attachments: list[dict[str, Any]] | None = None,
    max_user_id: str | None = None,
    external_message_id: str | None = None,
) -> dict[str, Any] | None:
    """Сохранить ответ бота MAX (текст + подписи кнопок) в ленту дела."""
    from sfrfr.integrations.max.case_chat_log import append_bot_case_message

    return append_bot_case_message(
        case_id=case_id,
        max_user_id=max_user_id,
        text=text,
        attachments=attachments,
        external_message_id=external_message_id,
    )


def _supabase_configured() -> bool:
    settings = get_settings()
    return bool(settings.supabase_url and settings.supabase_service_role_key)


def _case_id_for_max_user(user_id: str | None) -> str | None:
    """Дело по клиенту MAX или по активной диагностике.

    Не возвращаем фантомный UUID из локального intake/store: его нет в Postgres
    → insert в case_messages падает по FK. Лучше None → буфер по max_user_id.

    Без Supabase (юнит-тесты) локальный UUID допустим — не сбрасываем.
    """
    cid = _resolve_case_id_by_max_user(user_id)
    if cid:
        return cid
    mid = str(user_id or "").strip()
    if not mid:
        return None
    try:
        intake = get_intake_store().get_active(mid)
        if not intake or not intake.case_id:
            return None
        candidate = str(intake.case_id).strip()
        if len(candidate) < 32:
            return None
        if not _supabase_configured():
            return candidate
        if _case_exists_in_supabase(candidate):
            return candidate
        logger.warning(
            "phantom intake.case_id cleared max=%s case=%s",
            mid,
            candidate[:8],
        )
        intake.case_id = None
        get_intake_store().save(intake)
    except Exception:  # noqa: BLE001
        return None
    return None


def _chat_case_id(
    user_id: str | None,
    preferred: str | None = None,
) -> str | None:
    """UUID только для ленты case_messages / deep-link.

    В проде — только id из Postgres. Без Supabase (тесты) — принимаем local preferred.
    """
    pref = str(preferred or "").strip()
    if len(pref) >= 32:
        if not _supabase_configured():
            return pref
        if _case_exists_in_supabase(pref):
            return pref
    return _case_id_for_max_user(user_id)


def _max_message_id(update: dict[str, Any]) -> str | None:
    """Идентификатор входящего сообщения MAX для дедупликации webhook."""
    message = update.get("message") or update.get("message_created") or {}
    if isinstance(message, dict):
        for key in ("message_id", "id", "mid"):
            raw = message.get(key)
            if raw is not None:
                return str(raw).strip() or None
    for key in ("message_id", "id"):
        raw = update.get(key)
        if raw is not None:
            return str(raw).strip() or None
    return None


def _text(update: dict[str, Any]) -> str:
    message = update.get("message") or update.get("message_created") or update
    if not isinstance(message, dict):
        return ""
    body = message.get("body") or message.get("text") or ""
    if isinstance(body, dict):
        return str(body.get("text") or "")
    return str(body or "")


def _callback_payload(update: dict[str, Any]) -> str:
    """payload/data из message_callback."""
    update_type = str(update.get("update_type") or update.get("type") or "")
    for key in ("callback", "message_callback"):
        block = update.get(key)
        if isinstance(block, dict):
            raw = block.get("payload") or block.get("data") or block.get("callback_data")
            if raw is not None:
                return str(raw).strip()
    if "callback" in update_type or update.get("callback_id") is not None:
        raw = update.get("payload") or update.get("data") or update.get("callback_data")
        if raw is not None:
            return str(raw).strip()
    return ""


def _callback_id(update: dict[str, Any]) -> str:
    """callback_id для POST /answers."""
    for key in ("callback", "message_callback"):
        block = update.get(key)
        if isinstance(block, dict) and block.get("callback_id") is not None:
            return str(block["callback_id"]).strip()
    if update.get("callback_id") is not None:
        return str(update["callback_id"]).strip()
    return ""


def _signal_bot_typing(
    bot: MaxBotClient,
    *,
    chat_id: int | str | None,
) -> None:
    """Показать в MAX, что бот набирает ответ (до отправки сообщения)."""
    if chat_id is None:
        return
    try:
        bot.send_chat_action(chat_id=chat_id, action="typing_on")
    except Exception as exc:  # noqa: BLE001
        logger.debug("max_typing_on failed chat_id=%s err=%s", chat_id, exc)


def _update_expects_bot_reply(
    *,
    update_type: str,
    text: str,
    callback: str,
    start_hit: bool,
    login_hit: bool,
    update: dict[str, Any],
) -> bool:
    """Эвристика: входящий апдейт, на который бот ответит (не служебные события)."""
    if "bot_added" in update_type or "bot_removed" in update_type:
        return False
    if callback or start_hit or login_hit or "bot_started" in update_type:
        return True
    if text.strip():
        return True
    file_bytes = update.get("file_bytes")
    if isinstance(file_bytes, (bytes, bytearray)):
        return True
    return bool(extract_downloadable_files(update))


def _ack_message_callback(
    bot: MaxBotClient,
    update: dict[str, Any],
    *,
    notification: str | None = None,
) -> None:
    """Быстрый ACK нажатия inline-кнопки — MAX перестаёт «ждать» ответ."""
    cid = _callback_id(update)
    if not cid:
        return
    try:
        bot.answer_callback(cid, notification=notification)
    except Exception as exc:  # noqa: BLE001
        logger.debug("max_answer_callback failed id=%s err=%s", cid, exc)


def _should_notify_ops_callback(payload: str) -> bool:
    raw = (payload or "").strip()
    if not raw or raw == "intake:back":
        return False
    if raw.startswith(
        ("intake:", "diag:", "lm:", "menu:", "max:doc:", "q:", "offer:", "funnel:")
    ):
        return True
    if raw in {"start_dialog", "pdn_consent:no", "get_login_code"}:
        return True
    if raw.startswith("marketing_consent:") or raw.startswith("review:"):
        return True
    return False


def _callback_ack_notification(payload: str) -> str:
    low = (payload or "").strip().lower()
    if low.startswith("intake:docs") or low in {"intake:docs_info", "intake:restart"}:
        return "Принято. Готовлю ответ…"
    if low.startswith("intake:operator") or low == CALLBACK_REQUEST_PAYLOAD:
        return "Принято. Ждём телефон и имя…"
    if low.startswith("intake:"):
        return "Выбор принят"
    return "Принято"


def _is_rapid_repeat_callback(*, user_id: str, payload: str) -> bool:
    key = (str(user_id), str(payload).strip())
    if not key[1] or key[1] == START_DIALOG_CALLBACK:
        return False
    now = time.monotonic()
    with _RECENT_CALLBACK_LOCK:
        expired = [k for k, ts in _RECENT_CALLBACKS.items() if now - ts > _RECENT_CALLBACK_TTL_SEC]
        for old in expired:
            _RECENT_CALLBACKS.pop(old, None)
        seen = _RECENT_CALLBACKS.get(key)
        if seen is not None and now - seen <= _RECENT_CALLBACK_TTL_SEC:
            return True
        _RECENT_CALLBACKS[key] = now
        return False


def _reply(
    bot: MaxBotClient,
    *,
    user_id: str | None,
    chat_id: int | str | None,
    text: str,
    attachments: list[dict[str, Any]] | None = None,
    case_id: str | None = None,
    text_format: str | None = None,
    logical: bool = True,
) -> bool:
    try:
        from sfrfr.integrations.max.cabinet_link import CABINET_PHRASE, linkify_cabinet
        from sfrfr.services.case_chat_delivery import documents_cabinet_url

        cid = _chat_case_id(user_id, preferred=case_id)
        outgoing = text
        # Ритм напоминания о подаче/СФР + редкие soft-офферы (не ack файла).
        if logical and user_id:
            try:
                from sfrfr.integrations.max import questionnaire as _q
                from sfrfr.integrations.max import soft_offers, submission_nudge

                rec = get_intake_store().get_active(str(user_id))
                if rec is not None:
                    submission_nudge.note_logical_bot_message(rec)
                    outgoing, added_nudge = submission_nudge.maybe_append_disclaimer(
                        rec, outgoing
                    )
                    # Не во время анкеты, не с оговоркой СФР, не к «дело создано».
                    low = outgoing.lower()
                    skip_soft = (
                        added_nudge
                        or _q.is_active(rec)
                        or ("дело" in low and "создано" in low)
                    )
                    if not skip_soft:
                        soft = soft_offers.pick_soft_offer(
                            rec,
                            logical_msg_count=int(rec.logical_bot_msg_count or 0),
                            other_offer_this_turn=added_nudge,
                        )
                        if soft:
                            outgoing = f"{outgoing.rstrip()}\n\n{soft[1]}"
            except Exception:  # noqa: BLE001
                pass
        if text_format is None and CABINET_PHRASE in outgoing:
            outgoing, text_format = linkify_cabinet(outgoing, documents_cabinet_url(cid))
        result = bot.send_message(
            text=outgoing,
            user_id=user_id,
            chat_id=chat_id,
            attachments=attachments,
            text_format=text_format,
        )
        from sfrfr.services.case_chat_delivery import max_message_id_from_response

        _append_bot_case_message(
            case_id=cid,
            text=outgoing,
            attachments=attachments,
            max_user_id=str(user_id) if user_id else None,
            external_message_id=max_message_id_from_response(result),
        )
        return True
    except Exception as exc:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).warning(
            "max_reply_failed user_id=%s chat_id=%s err=%s",
            user_id,
            chat_id,
            exc,
        )
        return False


def _login_menu_keyboard() -> list[dict[str, Any]]:
    # Без ticket — подтвердит последнюю сессию с ПК для этого max_user_id
    return inline_callback_keyboard(CONFIRM_WEB_LOGIN_LABEL, CONFIRM_WEB_LOGIN_CALLBACK)


def _start_dialog_keyboard() -> list[dict[str, Any]]:
    from sfrfr.services.client_pdn_consent import PDN_CONSENT_DECLINE_CALLBACK

    return inline_buttons_keyboard(
        [
            [{"type": "callback", "text": START_DIALOG_LABEL, "payload": START_DIALOG_CALLBACK}],
            [
                {
                    "type": "callback",
                    "text": "Не согласен",
                    "payload": PDN_CONSENT_DECLINE_CALLBACK,
                }
            ],
        ]
    )


def _client_has_pdn_consent(max_user_id: str) -> bool:
    from sfrfr.services.client_pdn_consent import client_has_pdn_consent

    row = _client_row_by_max(max_user_id)
    if client_has_pdn_consent(row):
        return True
    # Согласие уже на деле
    case_id = _case_id_for_max_user(max_user_id)
    if case_id:
        try:
            from sfrfr.db.case_repository import CaseRepository

            if CaseRepository().has_consent(case_id):
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _reply_consent_gate(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
) -> MaxHandleResult:
    """Один раз: согласие ПДн перед кнопкой «Начать» — короткими сообщениями подряд.

    logical=False: текст согласия хешируется как evidence; техразбиение и ритм
    submission_nudge/soft_offers не должны менять юридические части.
    """
    from sfrfr.services.client_pdn_consent import CONSENT_GATE_PARTS, CONSENT_GATE_TEXT

    case_id = _case_id_for_max_user(user_id)
    last = len(CONSENT_GATE_PARTS) - 1
    for idx, part in enumerate(CONSENT_GATE_PARTS):
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=part,
            attachments=_start_dialog_keyboard() if idx == last else None,
            case_id=case_id,
            logical=False,
        )
    return MaxHandleResult(ok=True, action="pdn_consent_gate", reply=CONSENT_GATE_TEXT)


def _send_welcome_sequence(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    case_id: str | None,
    display_name: str | None = None,
) -> str:
    """Приветствие частями: первая сразу С кнопками, остальные с паузой.

    Кнопки на первом сообщении — чтобы клиент сразу видел шаги, не ждал 1–2 мин.
    На последней части кнопки дублируем (на случай если первая ушла вверх ленты).
    """
    import threading

    parts = welcome_parts(display_name=display_name)
    first = parts[0]
    _reply(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        text=first,
        attachments=docs_request_keyboard(),
        case_id=case_id,
    )

    delay = float(get_settings().max_welcome_part_delay_seconds)
    if delay <= 0:
        for idx, part in enumerate(parts[1:], start=1):
            attachments = docs_request_keyboard() if idx == len(parts) - 1 else None
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=part,
                attachments=attachments,
                case_id=case_id,
            )
        return first

    def _later(part: str, with_keyboard: bool) -> None:
        try:
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=part,
                attachments=docs_request_keyboard() if with_keyboard else None,
                case_id=case_id,
            )
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning("welcome_part_failed: %s", exc)

    for idx, part in enumerate(parts[1:], start=1):
        with_kb = idx == len(parts) - 1
        timer = threading.Timer(delay * idx, _later, args=(part, with_kb))
        timer.daemon = True
        timer.start()
    return first


def _channel_choice_text() -> str:
    return channel_choice_after_login_message()


def _reply_need_start(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    welcome_text: str | None = None,
) -> MaxHandleResult:
    """Первый контакт: согласие один раз, иначе приветствие частями."""
    if not _client_has_pdn_consent(user_id):
        return _reply_consent_gate(bot, user_id=user_id, chat_id=chat_id)
    return _handle_bot_start(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        store=get_case_store(),
        welcome_text=welcome_text,
        accept_consent=False,
    )


def _ensure_client_row(
    max_user_id: str,
    full_name: str | None = None,
) -> dict[str, Any] | None:
    """Гарантированно получить/создать строку clients для max_user_id."""
    import logging

    log = logging.getLogger(__name__)
    try:
        from sfrfr.db.client_channels import ClientChannelRepository

        return ClientChannelRepository().ensure_for_max_user(
            str(max_user_id),
            full_name=full_name or _last_max_display_names.get(str(max_user_id).strip()),
        )
    except Exception as exc:  # noqa: BLE001
        log.exception("ensure_client_row_failed max=%s: %s", max_user_id, exc)
        return _client_row_by_max(max_user_id)


def _ensure_supabase_max_client(max_user_id: str) -> None:
    """Неблокирующая регистрация клиента MAX в Supabase (единый профиль ТЗ-09)."""
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        return

    import threading

    def _work() -> None:
        try:
            from sfrfr.db.client_channels import ClientChannelRepository

            ClientChannelRepository().ensure_for_max_user(str(max_user_id))
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "ensure_supabase_max_client_failed max=%s", max_user_id
            )

    threading.Thread(target=_work, daemon=True, name="max-ensure-client").start()


def _resume_pending_confirm_if_any(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
) -> MaxHandleResult | None:
    """Если вход уже ждёт подтверждения — сразу завершить (без лишней кнопки)."""
    pending = latest_for_max(user_id)
    if pending is None or pending.status != "pending_confirm":
        return None
    return _complete_pc_login(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        ticket_id=pending.ticket_id,
    )


def _ensure_case_for_intake(
    *,
    user_id: str,
    chat_id: int | str | None,
    intake,
    store,
    timeout: float | None = 15.0,
) -> str:
    """Создать или найти дело: с /start для ленты чата; также кабинет / оператор.

    Для ленты кабинета нужен UUID, который есть в Postgres ``cases``.
    Локальный store.create() без Supabase даёт «фантомный» id → insert в
    case_messages падает по FK, и ответы бота пропадали из карточки.
    """

    def _finish(case_id: str) -> str:
        cid = str(case_id)
        try:
            from sfrfr.integrations.max.case_chat_log import flush_pending_case_chat

            flush_pending_case_chat(max_user_id=user_id, case_id=cid)
        except Exception as exc:  # noqa: BLE001
            logger.warning("flush pending chat failed max=%s: %s", user_id, exc)
        return cid

    if intake.case_id:
        existing = str(intake.case_id)
        # Фантомный id из локального store (нет в Supabase) — сбросить и создать заново.
        if _case_exists_in_supabase(existing):
            return _finish(existing)
        logger.warning(
            "intake case_id missing in supabase, reset max=%s case=%s",
            user_id,
            existing[:8],
        )
        intake.case_id = None
        get_intake_store().save(intake)

    # Локальный store — быстрый путь (тесты / fallback без Supabase).
    settings = get_settings()
    supabase_ready = bool(settings.supabase_url and settings.supabase_service_role_key)

    existing = store.find_by_max_user(user_id)
    if existing and (not supabase_ready or _case_exists_in_supabase(existing.case_id)):
        intake.case_id = existing.case_id
        get_intake_store().save(intake)
        return _finish(existing.case_id)

    # Локальный UUID без строки в Postgres — снять MAX-привязку (файлы не трогаем).
    if existing and supabase_ready:
        logger.warning(
            "local phantom case unbound max=%s case=%s",
            user_id,
            str(existing.case_id)[:8],
        )
        store.clear_max_binding(user_id)

    supabase_case = _try_create_supabase_case(
        user_id=user_id, intake=intake, timeout=timeout
    )
    if not supabase_case:
        # Create мог успеть в БД, а наружный таймаут/гонка вернули None.
        # Сначала ищем уже существующее дело — иначе staff получают «БД недоступна»
        # без ссылки на чат, хотя дело уже есть.
        recovered_id = _resolve_case_id_by_max_user(user_id)
        if recovered_id:
            client_row = _client_row_by_max(user_id) or {}
            client_id = str(client_row.get("id") or "") or None
            supabase_case = (recovered_id, client_id or "")
            logger.warning(
                "ensure_case: recovered existing case after create miss max=%s case=%s",
                user_id,
                recovered_id[:8],
            )
    if supabase_case:
        case_id, client_id = supabase_case
        intake.case_id = case_id
        if client_id:
            intake.client_id = client_id
        get_intake_store().save(intake)
        record = store.create(
            client_name=f"MAX user {user_id}",
            snils_masked="***-***-*** **",
            consent_given=False,
            case_id=case_id,
        )
        store.bind_max(
            record.case_id,
            max_user_id=user_id,
            max_chat_id=str(chat_id) if chat_id is not None else None,
        )
        intake.case_id = case_id
        get_intake_store().save(intake)
        return _finish(case_id)

    # Без Supabase (юнит-тесты) — локальный id допустим.
    if not supabase_ready:
        record = store.create(
            client_name=f"MAX user {user_id}",
            snils_masked="***-***-*** **",
            consent_given=False,
        )
        store.bind_max(
            record.case_id,
            max_user_id=user_id,
            max_chat_id=str(chat_id) if chat_id is not None else None,
        )
        intake.case_id = record.case_id
        get_intake_store().save(intake)
        return _finish(record.case_id)

    # Supabase настроен, но создать дело не удалось — не выдумываем фантомный UUID.
    # Ответы бота уйдут в буфер по max_user_id и сольются при следующем успешном create.
    logger.warning(
        "ensure_case: supabase case unavailable, buffering chat max=%s",
        user_id,
    )
    try:
        from sfrfr.services.lead_emergency_buffer import capture_max_lead_db_down

        name = " ".join(
            p for p in (intake.max_first_name, intake.max_last_name) if (p or "").strip()
        )
        capture_max_lead_db_down(max_user_id=user_id, full_name=name or None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("emergency max lead capture failed max=%s: %s", user_id, exc)
    return ""


def _case_exists_in_supabase(case_id: str | None) -> bool:
    cid = str(case_id or "").strip()
    if len(cid) < 32:
        return False
    try:
        from sfrfr.db.session import get_supabase_client

        rows = (
            get_supabase_client()
            .table("cases")
            .select("id")
            .eq("id", cid)
            .limit(1)
            .execute()
            .data
            or []
        )
        return bool(rows)
    except Exception:  # noqa: BLE001
        return False


def _try_create_supabase_case(
    *,
    user_id: str,
    intake,
    timeout: float | None = 15.0,
) -> tuple[str, str] | None:
    """Создать дело в Postgres. Таймаут 15 с — иначе письмо уходит на пустую ссылку."""
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        return None

    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as FuturesTimeout

    def _work() -> tuple[str, str] | None:
        client_row = _ensure_client_row(user_id)
        if not client_row or not client_row.get("id"):
            return None
        from sfrfr.db.case_repository import CaseRepository

        client_id = str(client_row["id"])
        created = CaseRepository().create_case_for_client(
            client_id=client_id,
            actor_id=None,
            problem_type=problem_type_for_goal(intake.goal),
        )
        return str(created["id"]), client_id

    if timeout is None:
        try:
            return _work()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "ensure_case_supabase_error max=%s err=%s",
                user_id,
                type(exc).__name__,
            )
            return None

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(_work).result(timeout=timeout)
    except FuturesTimeout:
        logger.warning("ensure_case_supabase_timeout max=%s limit=%s", user_id, timeout)
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "ensure_case_supabase_error max=%s err=%s",
            user_id,
            type(exc).__name__,
        )
        return None
    finally:
        # Не ждать зависший worker после timeout — иначе webhook блокируется дольше лимита.
        pool.shutdown(wait=False, cancel_futures=True)


def _notify_operator_staff(
    *,
    user_id: str,
    intake,
    case_id: str | None,
    source_label: str = "из чата MAX",
    push_amo: bool = True,
) -> None:
    """Уведомить сотрудников о заявке из чата MAX (email + чат, без amo при выключенном CRM)."""
    if not case_id:
        return
    settings = get_settings()
    crm_url: str | None = None
    full_name = ""
    phone: str | None = None
    email: str | None = None
    channel = "max_miniapp"
    try:
        from sfrfr.db.session import get_supabase_client

        rows = (
            get_supabase_client()
            .table("cases")
            .select(
                "id,b2c_status,pipeline_status,crm_external_id,problem_type,"
                "clients(full_name,phone,email,preferred_channel,max_user_id)"
            )
            .eq("id", case_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        if rows:
            case_row = rows[0]
            raw_client = case_row.get("clients")
            client_row = (
                raw_client[0]
                if isinstance(raw_client, list) and raw_client
                else raw_client if isinstance(raw_client, dict) else {}
            )
            full_name = str((client_row or {}).get("full_name") or "").strip()
            phone = str((client_row or {}).get("phone") or "").strip() or None
            email = str((client_row or {}).get("email") or "").strip() or None
            channel = str((client_row or {}).get("preferred_channel") or channel)
            if settings.amocrm_enabled and push_amo:
                from sfrfr.integrations.amocrm.sync import (
                    persist_crm_external_id,
                    push_case_to_amocrm,
                )

                amo = push_case_to_amocrm(case_row, task="max_operator")
                lead_id = amo.get("lead_id") if isinstance(amo, dict) else None
                if lead_id and amo.get("ok"):
                    persist_crm_external_id(case_id, str(lead_id))
                if isinstance(amo, dict):
                    crm_url = amo.get("crm_url")
    except Exception:
        import logging

        logging.getLogger(__name__).exception("max_operator_case_lookup_failed max=%s", user_id)

    if not full_name:
        from sfrfr.integrations.max.ops_client_label import lookup_ops_client_full_name

        full_name = lookup_ops_client_full_name(max_user_id=user_id, case_id=case_id) or full_name

    try:
        from sfrfr.services.lead_ops_notify import notify_ops_new_lead

        notify_ops_new_lead(
            case_id=case_id,
            full_name=full_name or "Клиент",
            phone=phone,
            email=email,
            channel=channel,
            source_label=source_label,
            max_user_id=user_id,
            crm_url=crm_url,
        )
    except Exception:
        import logging

        logging.getLogger(__name__).exception("max_operator_ops_notify_failed max=%s", user_id)


def _notify_operator_amocrm(*, user_id: str, intake, case_id: str | None) -> None:
    _notify_operator_staff(user_id=user_id, intake=intake, case_id=case_id)


def _mark_staff_notified(intake) -> None:
    from datetime import UTC, datetime

    if intake is None:
        return
    intake.staff_notified_at = datetime.now(UTC).isoformat()
    get_intake_store().save(intake)


def _notify_staff_max_started(*, user_id: str, intake, case_id: str | None) -> None:
    """Письмо сотруднику сразу после «Начать» — ссылка на уже созданное дело."""
    if not case_id or intake is None:
        return
    if getattr(intake, "staff_notified_at", None):
        return
    _notify_operator_staff(
        user_id=user_id,
        intake=intake,
        case_id=case_id,
        source_label="из чата MAX (нажал «Начать»)",
        push_amo=False,
    )
    _mark_staff_notified(intake)


def _schedule_case_create_and_notify(
    *,
    user_id: str,
    chat_id: int | str | None,
    intake,
    store,
) -> None:
    """Если webhook не успел создать дело — досоздать и только потом слать письмо."""
    if not _supabase_configured():
        return

    import threading

    def _work() -> None:
        try:
            fresh = get_intake_store().get_active(user_id) or intake
            cid = _ensure_case_for_intake(
                user_id=user_id,
                chat_id=chat_id,
                intake=fresh,
                store=store,
                timeout=None,
            )
            if cid:
                _notify_staff_max_started(user_id=user_id, intake=fresh, case_id=cid)
        except Exception:
            logger.exception("background ensure_case failed max=%s", user_id)

    threading.Thread(target=_work, daemon=True, name="max-ensure-case-start").start()


def _fanout_ops_text(
    text: str,
    *,
    attachments: list[dict[str, Any]] | None = None,
    dm_only: bool = False,
) -> dict[str, Any]:
    """Разослать ops-уведомление: сначала лички специалисту/админу, потом группа/канал."""
    from sfrfr.core.config import get_settings
    from sfrfr.db.staff_roles import list_ops_dm_max_user_ids
    from sfrfr.integrations.max.ops_bot import get_ops_bot

    settings = get_settings()
    bot = get_ops_bot()
    if not bot.available:
        return {"ok": False, "reason": "no_ops_bot"}
    dm_ids = list_ops_dm_max_user_ids(
        extra_ids=settings.staff_login_approver_max_user_ids,
    )
    chat_ids = (
        []
        if dm_only
        else [
            p.strip()
            for p in (settings.staff_login_approver_max_chat_ids or "").split(",")
            if p.strip()
        ]
    )
    team_channel = (
        ""
        if dm_only
        else (settings.max_specialists_channel_chat_id or "").strip()
    )
    dm_sent = 0
    for mid in dm_ids:
        try:
            bot.send_message(text=text, user_id=str(mid), attachments=attachments)
            dm_sent += 1
        except Exception:
            continue
    for cid in chat_ids:
        try:
            bot.send_message(text=text, chat_id=cid, attachments=attachments)
        except Exception:
            continue
    if team_channel:
        try:
            bot.send_message(text=text, chat_id=team_channel, attachments=attachments)
        except Exception:
            pass
    return {"ok": dm_sent > 0 or bool(chat_ids or team_channel), "dm_sent": dm_sent}


def _notify_ops_max_operator(*, user_id: str, case_id: str, crm_url: str | None) -> None:
    """Ops-бот в личку специалисту/админу: клиент нажал «Позвать специалиста»."""
    try:
        from sfrfr.integrations.amocrm.urls import (
            admin_case_max_reply_url,
            max_operator_reply_hint,
        )
        from sfrfr.integrations.max.ops_client_label import (
            format_ops_client_block,
            lookup_ops_client_full_name,
        )

        full_name = lookup_ops_client_full_name(max_user_id=user_id, case_id=case_id)
        admin = admin_case_max_reply_url(case_id) or ""
        text = (
            "Клиент ждёт ответа в MAX\n"
            f"{format_ops_client_block(max_user_id=user_id, full_name=full_name)}\n"
            f"Открыть дело и чат: {admin}\n"
            f"{max_operator_reply_hint(user_id)}\n"
        )
        if crm_url:
            text += f"amo: {crm_url}\n"
        from sfrfr.services.lead_ops_notify import staff_case_chat_link_attachments

        # Срочный вызов — только лички (не канал/группа как единственный канал).
        _fanout_ops_text(
            text,
            dm_only=True,
            attachments=staff_case_chat_link_attachments(case_id),
        )
    except Exception:
        import logging

        logging.getLogger(__name__).exception("max_operator_ops_notify_failed max=%s", user_id)


def _collect_max_files(
    update: dict[str, Any],
) -> tuple[list[tuple[str, bytes]], list[dict[str, Any]]]:
    """Скачать вложения; вернуть (байты, спеки с ошибкой/без url)."""
    from sfrfr.integrations.max.attachments import extract_attachment_specs

    files: list[tuple[str, bytes]] = []
    failed_specs: list[dict[str, Any]] = []
    file_name = update.get("file_name")
    file_bytes = update.get("file_bytes")
    if isinstance(file_name, str) and isinstance(file_bytes, (bytes, bytearray)):
        files.append((file_name, bytes(file_bytes)))
    for spec in extract_attachment_specs(update):
        url = spec.get("url")
        name = str(spec.get("filename") or "document")
        if not url:
            failed_specs.append({**spec, "error_code": "no_url"})
            continue
        try:
            files.append((name, download_file(str(url))))
        except Exception as exc:  # noqa: BLE001
            logger.warning("max file download failed name=%s err=%s", name, type(exc).__name__)
            failed_specs.append({**spec, "error_code": type(exc).__name__})
    return files, failed_specs


def _enqueue_failed_attachment_specs(
    *,
    user_id: str,
    chat_id: int | str | None,
    case_id: str | None,
    update: dict[str, Any],
    failed_specs: list[dict[str, Any]],
    bot: MaxBotClient,
) -> tuple[bool, bool]:
    """Поставить jobs на ретрай/fail. Возвращает (has_retryable, has_immediate_fail)."""
    from sfrfr.integrations.max import attachment_lifecycle as life
    from sfrfr.integrations.max.attachments import message_mid

    mid = message_mid(update) or _max_message_id(update)
    has_retry = False
    has_fail = False
    for spec in failed_specs:
        url = spec.get("url")
        filename = str(spec.get("filename") or "document")
        attach_key = str(spec.get("attach_key") or life.attach_key_from_parts(filename=filename))
        error_code = str(spec.get("error_code") or "download_error")
        if url:
            life.enqueue_awaiting_bytes(
                user_id=str(user_id),
                case_id=case_id,
                message_mid=mid,
                attach_key=attach_key,
                filename=filename,
                url=str(url),
                chat_id=chat_id,
                error_code=error_code,
                stage="awaiting_bytes",
            )
            has_retry = True
            continue
        # Нет URL: один sync refetch по mid, иначе честный fail.
        resolved_url: str | None = None
        if mid:
            try:
                refreshed = bot.get_message(str(mid))
                from sfrfr.integrations.max.attachments import extract_downloadable_files

                pairs = extract_downloadable_files(refreshed or {})
                if pairs:
                    resolved_url = pairs[0][1]
            except Exception:  # noqa: BLE001
                resolved_url = None
        if resolved_url:
            life.enqueue_awaiting_bytes(
                user_id=str(user_id),
                case_id=case_id,
                message_mid=mid,
                attach_key=attach_key,
                filename=filename,
                url=resolved_url,
                chat_id=chat_id,
                stage="awaiting_bytes",
            )
            has_retry = True
            continue
        life.enqueue_awaiting_bytes(
            user_id=str(user_id),
            case_id=case_id,
            message_mid=mid,
            attach_key=attach_key,
            filename=filename,
            url=None,
            chat_id=chat_id,
            error_code="no_download_mechanism",
            stage="failed",
        )
        has_fail = True
    if has_retry:
        life.schedule_drain(delay_sec=15.0)
    return has_retry, has_fail


def _handle_attachments_without_bytes(
    bot: MaxBotClient,
    *,
    update: dict[str, Any],
    user_id: str,
    chat_id: int | str | None,
    case_id: str | None,
    failed_specs: list[dict[str, Any]],
) -> MaxHandleResult:
    """Медиа без байтов / пустой апдейт — без «документы получили»."""
    from sfrfr.integrations.max import attachment_lifecycle as life

    media_intent = has_media_attachments(update) or bool(failed_specs)
    specs = failed_specs
    if media_intent and not specs:
        from sfrfr.integrations.max.attachments import extract_attachment_specs

        specs = extract_attachment_specs(update) or [
            {
                "filename": "document",
                "url": None,
                "attach_key": life.attach_key_from_parts(filename="document"),
                "error_code": "no_url",
            }
        ]
    if not media_intent and not specs:
        return MaxHandleResult(
            ok=True,
            action="empty_noop",
            case_id=case_id,
            reply="",
        )

    has_retry, has_fail = _enqueue_failed_attachment_specs(
        user_id=user_id,
        chat_id=chat_id,
        case_id=case_id,
        update=update,
        failed_specs=specs,
        bot=bot,
    )
    if has_retry:
        if life.claim_checking_notice(str(user_id)):
            reply = life.CHECKING_TEXT
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=reply,
                attachments=None,
                case_id=case_id,
            )
            return MaxHandleResult(
                ok=True,
                action="upload_media_checking",
                case_id=case_id,
                reply=reply,
            )
        return MaxHandleResult(
            ok=True,
            action="upload_media_quiet",
            case_id=case_id,
            reply="",
        )
    if has_fail:
        if life.claim_checking_notice(str(user_id)):
            reply = life.RESEND_TEXT
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=reply,
                attachments=None,
                case_id=case_id,
            )
            return MaxHandleResult(
                ok=True,
                action="upload_media_failed",
                case_id=case_id,
                reply=reply,
            )
        return MaxHandleResult(
            ok=True,
            action="upload_media_quiet",
            case_id=case_id,
            reply="",
        )
    return MaxHandleResult(
        ok=True,
        action="upload_media_quiet",
        case_id=case_id,
        reply="",
    )


def _try_max_payment_receipt(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    files: list[tuple[str, bytes]],
) -> MaxHandleResult | None:
    if not files:
        return None
    try:
        from sfrfr.services.payment_receipt import ingest_max_receipt
    except Exception:  # noqa: BLE001
        return None
    try:
        result = ingest_max_receipt(max_user_id=str(user_id), files=files)
    except Exception:  # noqa: BLE001
        logger.info("max payment receipt skipped", exc_info=True)
        return None
    if not result:
        return None
    reply = str(result.get("client_message") or "Чек получили.")
    _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
    return MaxHandleResult(
        ok=result.get("status") in {"confirmed", "already_paid"},
        action=f"payment_receipt_{result.get('status')}",
        case_id=result.get("case_id"),
        reply=reply,
    )


def _ingest_max_file(
    *,
    case_id: str,
    filename: str,
    data: bytes,
    store: Any,
    record: Any,
) -> str | None:
    """Сохранить файл дела из MAX. Возвращает document id или None.

    None также если файл сохранён, но специалист не может открыть его из дела
    (нет local_path и облако недоступно) — тогда клиенту нельзя писать «получили».
    """
    del store, record
    from sfrfr.integrations.max.attachment_lifecycle import document_is_staff_openable
    from sfrfr.integrations.max.case_chat_log import (
        append_case_chat_message,
        format_document_event,
    )
    from sfrfr.services.max_document_upload import upload_max_document

    cid = str(case_id or "").strip()
    if not cid:
        logger.warning("max upload skipped: empty case_id filename=%s", filename)
        return None

    from sfrfr.services.extra_document_intake import (
        category_to_doc_type,
        notify_extra_document_received,
    )

    extra_type = category_to_doc_type("unknown")
    row = upload_max_document(
        case_id=cid,
        filename=filename,
        data=data,
        doc_type=extra_type,
        uploaded_by=None,
    )
    if row is None:
        logger.warning(
            "max upload failed case=%s file=%s reason=rejected_or_local_fail",
            cid[:8],
            filename,
        )
        return None
    doc_id = str(row.get("id") or "").strip() or None
    if not doc_id:
        return None
    cloud_pending = str(row.get("cloud_status") or "") == "pending"
    try:
        from sfrfr.db.case_repository import CaseRepository

        notify_extra_document_received(
            repo=CaseRepository(),
            case_id=cid,
            document_id=doc_id,
            doc_type=extra_type,
            actor_id=None,
            may_affect_analysis=True,
            upload_source="max",
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("max extra notify skipped: %s", exc)
    try:
        body = format_document_event(
            filename=filename,
            document_id=doc_id,
            note="[нужна догрузка в облако]" if cloud_pending else None,
        )
        append_case_chat_message(
            case_id=cid,
            author_kind="client",
            body=body,
            channel_origin="max",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("document case_message failed: %s", exc)
    if cloud_pending:
        logger.warning(
            "max upload cloud_pending case=%s doc=%s",
            cid[:8],
            doc_id[:8],
        )
    if not document_is_staff_openable(row):
        logger.warning(
            "max upload not staff_openable case=%s doc=%s",
            cid[:8],
            doc_id[:8],
        )
        return None
    return doc_id


def _notify_staff_chat_docs(
    *,
    user_id: str,
    case_id: str | None,
    filenames: list[str],
) -> None:
    """Вложение в чат MAX принято → очередь сотруднику (ops + checklist + amo)."""
    if not case_id:
        return
    label = filenames[0] if filenames else "файл"
    extra = f" (+{len(filenames) - 1})" if len(filenames) > 1 else ""
    from sfrfr.integrations.max.staff_client_ping import ping_fingerprint, should_send_ping

    if not should_send_ping(
        key=f"file:{user_id}:{case_id}",
        fingerprint=ping_fingerprint(f"{label}{extra}"),
    ):
        return
    try:
        from sfrfr.db.case_repository import CaseRepository
        from sfrfr.services.finance_automation import ensure_staff_task

        ensure_staff_task(
            CaseRepository(),
            case_id,
            title="Документ из чата MAX",
            item_type="document",
            due_at=None,
            actor_id=None,
            note=f"Вложение в чат: {label}{extra}",
        )
    except Exception:
        logging.getLogger(__name__).info(
            "max_chat_docs staff_task skipped case=%s", (case_id or "")[:8], exc_info=True
        )
    client_from_case: dict[str, Any] | None = None
    try:
        from sfrfr.db.session import get_supabase_client
        from sfrfr.integrations.amocrm.sync import persist_crm_external_id, push_case_to_amocrm

        rows = (
            get_supabase_client()
            .table("cases")
            .select(
                "id,b2c_status,pipeline_status,crm_external_id,"
                "clients(full_name,phone,email,preferred_channel,max_user_id)"
            )
            .eq("id", case_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        if rows:
            raw_client = rows[0].get("clients")
            if isinstance(raw_client, list):
                client_from_case = raw_client[0] if raw_client else None
            elif isinstance(raw_client, dict):
                client_from_case = raw_client
            amo = push_case_to_amocrm(rows[0], task="max_chat_docs")
            lead_id = amo.get("lead_id") if isinstance(amo, dict) else None
            if lead_id and amo.get("ok"):
                persist_crm_external_id(case_id, str(lead_id))
            crm_url = amo.get("crm_url") if isinstance(amo, dict) else None
        else:
            crm_url = None
    except Exception:
        logging.getLogger(__name__).info(
            "max_chat_docs amo skipped case=%s", (case_id or "")[:8], exc_info=True
        )
        crm_url = None
    try:
        from sfrfr.integrations.amocrm.urls import admin_case_max_reply_url
        from sfrfr.integrations.max.ops_client_label import (
            format_ops_client_block,
            lookup_ops_client_full_name,
        )

        full_name = lookup_ops_client_full_name(
            max_user_id=user_id,
            case_id=case_id,
            client_row=client_from_case,
        )
        admin = admin_case_max_reply_url(case_id) or ""
        text = (
            "Клиент прислал документ в чат MAX\n"
            f"Файл: {label}{extra}\n"
            f"{format_ops_client_block(max_user_id=user_id, full_name=full_name)}\n"
            f"Дело: {admin}\n"
        )
        if crm_url:
            text += f"amo: {crm_url}\n"
        from sfrfr.services.lead_ops_notify import staff_case_chat_link_attachments

        _fanout_ops_text(text, attachments=staff_case_chat_link_attachments(case_id))
    except Exception:
        logging.getLogger(__name__).info(
            "max_chat_docs ops notify skipped case=%s", (case_id or "")[:8], exc_info=True
        )


def _notify_ops_callback_request(
    *,
    user_id: str,
    case_id: str | None,
    full_name: str | None,
    phone: str | None,
) -> None:
    """Личка ops: клиент оставил имя/телефон для обратного звонка."""
    try:
        from sfrfr.integrations.amocrm.urls import admin_case_max_reply_url
        from sfrfr.integrations.max.ops_client_label import format_ops_client_block

        admin = admin_case_max_reply_url(case_id) if case_id else ""
        name = (full_name or "").strip() or "не указано"
        phone_line = (phone or "").strip() or "не указан"
        text = (
            "Заявка на обратный звонок\n"
            f"{format_ops_client_block(max_user_id=user_id, full_name=full_name)}\n"
            f"Имя: {name}\n"
            f"Телефон: {phone_line}\n"
        )
        if admin:
            text += f"Дело: {admin}\n"
        from sfrfr.services.lead_ops_notify import staff_case_chat_link_attachments

        _fanout_ops_text(
            text,
            dm_only=True,
            attachments=staff_case_chat_link_attachments(case_id),
        )
    except Exception:
        logging.getLogger(__name__).exception(
            "max_callback_ops_notify_failed max=%s", user_id
        )


def _handle_operator(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    store,
    intake=None,
) -> MaxHandleResult:
    """Заказ звонка: просим телефон и имя в чате (не сайт)."""
    intake_store = get_intake_store()
    if intake is None:
        intake = intake_store.upsert_started(user_id)
    if intake.goal is None:
        intake.goal = "operator"
    step = intake.step()
    case_id = _ensure_case_for_intake(user_id=user_id, chat_id=chat_id, intake=intake, store=store)
    mark_callback_waiting(intake)
    intake_store.save(intake)
    _reply(bot, user_id=user_id, chat_id=chat_id, text=CALLBACK_REQUEST_PROMPT)
    return MaxHandleResult(
        ok=True,
        action="max_callback_ask",
        case_id=case_id,
        reply=CALLBACK_REQUEST_PROMPT,
        detail=step,
    )


def _try_persist_contact_from_text(
    *,
    user_id: str,
    case_id: str | None,
    text: str,
) -> None:
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return
    try:
        from sfrfr.integrations.max.contact_from_text import maybe_persist_max_contact

        maybe_persist_max_contact(
            max_user_id=str(user_id), case_id=case_id, text=raw
        )
    except Exception:  # noqa: BLE001
        logger.debug("contact_from_text persist skipped", exc_info=True)


def _handle_callback_contact_text(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    store,
    intake,
    text: str,
) -> MaxHandleResult:
    name, phone = parse_callback_contact(text)
    if not phone:
        _reply(bot, user_id=user_id, chat_id=chat_id, text=CALLBACK_REQUEST_NEED_PHONE)
        return MaxHandleResult(
            ok=True,
            action="max_callback_need_phone",
            case_id=getattr(intake, "case_id", None) or _case_id_for_max_user(user_id),
            reply=CALLBACK_REQUEST_NEED_PHONE,
        )
    case_id = _ensure_case_for_intake(
        user_id=user_id, chat_id=chat_id, intake=intake, store=store
    )
    _try_persist_contact_from_text(user_id=user_id, case_id=case_id, text=text)
    clear_callback_waiting(intake)
    from datetime import UTC, datetime

    intake.status = "handed_to_operator"
    intake.completed_at = datetime.now(UTC).isoformat()
    get_intake_store().save(intake)
    _notify_ops_callback_request(
        user_id=user_id, case_id=case_id, full_name=name, phone=phone
    )
    _notify_operator_amocrm(user_id=user_id, intake=intake, case_id=case_id)
    _reply(bot, user_id=user_id, chat_id=chat_id, text=CALLBACK_REQUEST_THANKS)
    return MaxHandleResult(
        ok=True,
        action="max_callback_received",
        case_id=case_id,
        reply=CALLBACK_REQUEST_THANKS,
    )


def _show_summary(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    store,
    intake,
) -> MaxHandleResult:
    from datetime import UTC, datetime

    case_id = _ensure_case_for_intake(user_id=user_id, chat_id=chat_id, intake=intake, store=store)
    intake.status = "completed"
    intake.completed_at = datetime.now(UTC).isoformat()
    get_intake_store().save(intake)
    cabinet_url = cabinet_url_for_case(case_id)
    attachments = summary_keyboard(
        device=intake.device_preference,
        cabinet_url=cabinet_url,
    )
    _reply(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        text=SUMMARY_TEXT,
        attachments=attachments,
    )
    return MaxHandleResult(
        ok=True,
        action="max_intake_completed",
        case_id=case_id,
        reply=SUMMARY_TEXT,
    )


def _ask_next_after_goal(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    store,
    intake,
) -> MaxHandleResult:
    if intake.goal == "operator":
        return _handle_operator(bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake)
    _reply(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        text=ils_question(),
        attachments=ils_keyboard(),
    )
    return MaxHandleResult(
        ok=True,
        action="max_goal_selected",
        case_id=intake.case_id,
        reply=ils_question(),
        detail=str(intake.goal),
    )


def _show_ils_howto(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    text: str | None = None,
) -> MaxHandleResult:
    reply = text or ILS_HOWTO_TEXT
    _reply(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        text=reply,
        attachments=ils_howto_keyboard(),
    )
    return MaxHandleResult(ok=True, action="ils_howto", reply=reply)


def _continue_after_ils(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    store,
    intake,
) -> MaxHandleResult:
    """Следующий шаг после ответа про ИЛС (или после инструкции Госуслуг)."""
    intake_store = get_intake_store()
    # После ИЛС — сразу summary (шаг «кабинет с телефона/ПК» убран).
    if intake.for_whom is not None or intake.problem_type is not None:
        intake.device_preference = intake.device_preference or "max"
        intake_store.save(intake)
        return _show_summary(bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake)
    if intake.goal == "sfr_question":
        intake.device_preference = intake.device_preference or "max"
        intake_store.save(intake)
        return _show_summary(bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake)
    _reply(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        text=employment_question(),
        attachments=employment_keyboard(),
    )
    return MaxHandleResult(ok=True, action="intake_ils", reply=employment_question())


def _continue_after_emp(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    store,
    intake,
) -> MaxHandleResult:
    intake.device_preference = intake.device_preference or "max"
    get_intake_store().save(intake)
    return _show_summary(bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake)


def _handle_intake_callback(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    store,
    payload: str,
) -> MaxHandleResult | None:
    if not payload.startswith("intake:"):
        return None
    intake_store = get_intake_store()
    intake = intake_store.get_active(user_id) or intake_store.upsert_started(user_id)
    parts = payload.split(":")
    kind = parts[1] if len(parts) > 1 else ""
    value = parts[2] if len(parts) > 2 else ""

    if kind == "restart":
        intake = intake_store.restart(user_id)
        text = format_welcome_text()
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=text,
            attachments=whom_keyboard(),
        )
        return MaxHandleResult(ok=True, action="max_intake_restart", reply=text)

    if (
        kind == "operator"
        or kind == "callback"
        or payload in {"intake:goal:operator", CALLBACK_REQUEST_PAYLOAD}
    ):
        if kind == "goal":
            intake.goal = "operator"
            intake_store.save(intake)
        return _handle_operator(bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake)

    if kind == "docs_info" or (kind == "docs" and value == "menu"):
        case_id = intake.case_id
        if case_id:
            cabinet_url = cabinet_url_for_case(case_id)
        else:
            cabinet_url = get_settings().cabinet_public_url
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=DOCS_INFO_TEXT,
            attachments=docs_info_keyboard(cabinet_url=cabinet_url),
        )
        return MaxHandleResult(ok=True, action="docs_info", case_id=case_id, reply=DOCS_INFO_TEXT)

    if kind == "docs" and value in {
        "base",
        "stazh",
        "special",
        "gosuslugi",
        "missing",
        "ils_howto",
    }:
        texts = {
            "base": DOCS_BASE_TEXT,
            "stazh": DOCS_STAZH_TEXT,
            "special": DOCS_SPECIAL_TEXT,
            "gosuslugi": DOCS_GOSUSLUGI_TEXT,
            "missing": DOCS_MISSING_TEXT,
            "ils_howto": ILS_HOWTO_TEXT,
        }
        reply = texts[value]
        attachments = (
            ils_howto_keyboard() if value == "ils_howto" else docs_section_keyboard()
        )
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=reply,
            attachments=attachments,
        )
        return MaxHandleResult(
            ok=True, action=f"docs_{value}", case_id=intake.case_id, reply=reply
        )

    if kind == "back":
        step = intake.step()
        if step == "ils_howto":
            intake.ils_available = None
            intake.ils_howto_done = False
            intake_store.save(intake)
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=ils_question(),
                attachments=ils_keyboard(),
            )
            return MaxHandleResult(ok=True, action="intake_back", reply=ils_question())
        if step == "emp_howto":
            intake.employment_records_available = None
            intake.emp_howto_done = False
            intake_store.save(intake)
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=employment_question(),
                attachments=employment_keyboard(),
            )
            return MaxHandleResult(ok=True, action="intake_back", reply=employment_question())
        if step == "device":
            intake.device_preference = None
            # Новый поток: назад к инструкции ИЛС или к вопросу про ИЛС
            if intake.for_whom is not None or intake.problem_type is not None:
                if intake.ils_available in {"need", "no", "unknown"}:
                    intake.ils_howto_done = False
                    intake_store.save(intake)
                    return _show_ils_howto(bot, user_id=user_id, chat_id=chat_id)
                intake.ils_available = None
                intake.ils_howto_done = False
                intake_store.save(intake)
                _reply(
                    bot,
                    user_id=user_id,
                    chat_id=chat_id,
                    text=ils_question(),
                    attachments=ils_keyboard(),
                )
                return MaxHandleResult(ok=True, action="intake_back", reply=ils_question())
            # Legacy: назад к трудовым документам / howto
            if intake.employment_records_available == "no":
                intake.emp_howto_done = False
                intake_store.save(intake)
                _reply(
                    bot,
                    user_id=user_id,
                    chat_id=chat_id,
                    text=EMP_HOWTO_TEXT,
                    attachments=emp_howto_keyboard(),
                )
                return MaxHandleResult(ok=True, action="intake_back", reply=EMP_HOWTO_TEXT)
            intake.employment_records_available = None
            intake.emp_howto_done = False
            intake_store.save(intake)
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=employment_question(),
                attachments=employment_keyboard(),
            )
            return MaxHandleResult(ok=True, action="intake_back", reply=employment_question())
        if step == "ils":
            if intake.for_whom is not None:
                intake.problem_type = None
                intake.goal = None
                intake_store.save(intake)
                _reply(
                    bot,
                    user_id=user_id,
                    chat_id=chat_id,
                    text=problem_question(),
                    attachments=problem_keyboard(),
                )
                return MaxHandleResult(ok=True, action="intake_back", reply=problem_question())
            intake.ils_available = None
            intake.ils_howto_done = False
            intake.employment_records_available = None
            intake.emp_howto_done = False
            intake.device_preference = None
            intake_store.save(intake)
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=ils_question(),
                attachments=ils_keyboard(),
            )
            return MaxHandleResult(ok=True, action="intake_back", reply=ils_question())
        if step == "problem":
            intake.pension_status = None
            intake_store.save(intake)
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=pension_question(),
                attachments=pension_keyboard(),
            )
            return MaxHandleResult(ok=True, action="intake_back", reply=pension_question())
        if step == "pension":
            intake.for_whom = None
            intake_store.save(intake)
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=WELCOME_TEXT,
                attachments=whom_keyboard(),
            )
            return MaxHandleResult(ok=True, action="intake_back", reply=WELCOME_TEXT)
        if step in {"employment", "summary"}:
            intake.ils_available = None
            intake.ils_howto_done = False
            intake.employment_records_available = None
            intake.emp_howto_done = False
            intake.device_preference = None
            intake_store.save(intake)
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=ils_question(),
                attachments=ils_keyboard(),
            )
            return MaxHandleResult(ok=True, action="intake_back", reply=ils_question())
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=WELCOME_TEXT,
            attachments=whom_keyboard(),
        )
        return MaxHandleResult(ok=True, action="intake_back", reply=WELCOME_TEXT)

    if kind == "whom" and value in {"self", "relative"}:
        intake.for_whom = value  # type: ignore[assignment]
        intake.pension_status = None
        intake.problem_type = None
        intake.goal = None
        intake.ils_available = None
        intake.ils_howto_done = False
        intake.device_preference = None
        intake.status = "started"
        intake_store.save(intake)
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=pension_question(),
            attachments=pension_keyboard(),
        )
        return MaxHandleResult(ok=True, action="intake_whom", reply=pension_question())

    if kind == "pension" and value in {"before", "assigned"}:
        intake.pension_status = value  # type: ignore[assignment]
        intake.problem_type = None
        intake.goal = None
        intake.ils_available = None
        intake.ils_howto_done = False
        intake.device_preference = None
        intake_store.save(intake)
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=problem_question(),
            attachments=problem_keyboard(),
        )
        return MaxHandleResult(ok=True, action="intake_pension", reply=problem_question())

    if kind == "problem" and value in {"ils_stazh", "north", "documents", "sfr_refusal"}:
        intake.problem_type = value  # type: ignore[assignment]
        intake.sync_goal_from_problem()
        intake.ils_available = None
        intake.ils_howto_done = False
        intake.device_preference = None
        intake_store.save(intake)
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=ils_question(),
            attachments=ils_keyboard(),
        )
        return MaxHandleResult(
            ok=True,
            action="intake_problem",
            reply=ils_question(),
            detail=str(intake.problem_type),
        )

    # Legacy goal payloads (старые кнопки / тесты)
    if kind == "goal" and value in {
        "check_experience",
        "missing_period",
        "sfr_question",
        "operator",
    }:
        intake.goal = value  # type: ignore[assignment]
        intake.ils_available = None
        intake.employment_records_available = None
        intake.device_preference = None
        intake.status = "started"
        intake_store.save(intake)
        return _ask_next_after_goal(
            bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake
        )

    if kind == "ils" and value in {"yes", "no", "unknown", "need"}:
        intake.ils_available = value  # type: ignore[assignment]
        if value == "yes":
            intake.ils_howto_done = True
            intake_store.save(intake)
            return _continue_after_ils(
                bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake
            )
        intake.ils_howto_done = False
        intake_store.save(intake)
        return _show_ils_howto(bot, user_id=user_id, chat_id=chat_id)

    if kind == "ils_guide" and value in {"done", "mfc"}:
        if value == "mfc":
            return _show_ils_howto(
                bot, user_id=user_id, chat_id=chat_id, text=ILS_HOWTO_MFC_TEXT
            )
        intake.ils_howto_done = True
        if intake.ils_available is None:
            intake.ils_available = "need"
        intake_store.save(intake)
        return _continue_after_ils(
            bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake
        )

    if kind == "emp" and value in {"yes", "partial", "no"}:
        intake.employment_records_available = value  # type: ignore[assignment]
        if value == "no":
            intake.emp_howto_done = False
            intake_store.save(intake)
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=EMP_HOWTO_TEXT,
                attachments=emp_howto_keyboard(),
            )
            return MaxHandleResult(ok=True, action="emp_howto", reply=EMP_HOWTO_TEXT)
        intake.emp_howto_done = True
        intake_store.save(intake)
        return _continue_after_emp(
            bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake
        )

    if kind == "emp_guide" and value == "done":
        intake.emp_howto_done = True
        if intake.employment_records_available is None:
            intake.employment_records_available = "no"
        intake_store.save(intake)
        return _continue_after_emp(
            bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake
        )

    if kind == "device" and value in {"max", "web", "help"}:
        intake.device_preference = value  # type: ignore[assignment]
        intake_store.save(intake)
        if value == "help":
            return _handle_operator(
                bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake
            )
        return _show_summary(bot, user_id=user_id, chat_id=chat_id, store=store, intake=intake)

    return MaxHandleResult(ok=False, action="intake_unknown", detail=payload)


def _handle_bot_start(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    store,
    welcome_text: str | None = None,
    accept_consent: bool = False,
    display_name: str | None = None,
    consent_evidence: dict[str, Any] | None = None,
) -> MaxHandleResult:
    """Старт после согласия: дело → приветствие частями с паузой 1 мин."""
    resumed = _resume_pending_confirm_if_any(bot, user_id=user_id, chat_id=chat_id)
    if resumed is not None:
        return resumed

    if not accept_consent and not _client_has_pdn_consent(user_id):
        return _reply_consent_gate(bot, user_id=user_id, chat_id=chat_id)

    prior = get_intake_store().get_active(user_id)
    returning_client = prior is not None and prior.status != "started"
    intake = get_intake_store().upsert_started(user_id)
    case_id = _ensure_case_for_intake(
        user_id=user_id, chat_id=chat_id, intake=intake, store=store
    )
    if not case_id:
        _schedule_case_create_and_notify(
            user_id=user_id, chat_id=chat_id, intake=intake, store=store
        )

    client_row = _ensure_client_row(user_id) or _client_row_by_max(user_id)
    client_id = str((client_row or {}).get("id") or "") or None
    if accept_consent or not _client_has_pdn_consent(user_id):
        from sfrfr.services.client_pdn_consent import accept_pdn_once

        accept_pdn_once(
            case_id=case_id or None,
            client_id=client_id,
            max_user_id=user_id,
            actor_id=None,
            evidence=consent_evidence,
        )
    elif case_id and client_id:
        from sfrfr.services.client_pdn_consent import ensure_case_consent_from_client

        ensure_case_consent_from_client(case_id=case_id, client_id=client_id)

    from sfrfr.integrations.max import questionnaire_flow

    def _q_reply(text: str, attachments: list[dict[str, Any]] | None) -> bool:
        return _reply(
            bot, user_id=user_id, chat_id=chat_id, text=text,
            attachments=attachments, case_id=case_id or None,
        )

    name = display_name or _last_max_display_names.get(str(user_id).strip())
    if not get_intake_store().claim_welcome(user_id):
        active = get_intake_store().get_active(user_id)
        if active is not None and active.q_step:
            text = questionnaire_flow.send_current_question(active, _q_reply)
            return MaxHandleResult(
                ok=True, action="max_questionnaire_step", case_id=case_id or None, reply=text
            )
        # Повторный webhook / повторное «Начать» — не дублируем приветствие.
        return MaxHandleResult(
            ok=True,
            action="max_intake_already_started",
            case_id=case_id or None,
            reply=None,
        )

    if (
        get_settings().max_questionnaire_enabled
        and not returning_client
        and not (client_row or {}).get("birth_year")
    ):
        text = questionnaire_flow.start(get_intake_store().get_active(user_id) or intake, _q_reply)
        if case_id:
            _notify_staff_max_started(user_id=user_id, intake=intake, case_id=case_id)
        return MaxHandleResult(
            ok=True, action="max_questionnaire_started", case_id=case_id or None, reply=text
        )

    text = welcome_text or format_welcome_text(display_name=name)
    _reply(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        text=text,
        attachments=goal_keyboard(),
        case_id=case_id or None,
    )
    if case_id:
        _notify_staff_max_started(user_id=user_id, intake=intake, case_id=case_id)
    return MaxHandleResult(
        ok=True,
        action="max_intake_started",
        case_id=case_id or None,
        reply=text,
    )


def _handle_questionnaire_or_menu(
    bot: MaxBotClient,
    *,
    update: dict[str, Any],
    user_id: str,
    chat_id: int | str | None,
    store,
    text: str,
    callback: str,
    skip_text: bool,
) -> MaxHandleResult | None:
    """ТЗ-35 B1/B2: анкета, выбор диагностики/чек-листа, e-mail чек-лист."""
    from sfrfr.integrations.max import checklist_offer, diag_choice, questionnaire_flow
    from sfrfr.integrations.max import questionnaire as q
    from sfrfr.integrations.max.case_chat_log import append_case_chat_message

    rec = get_intake_store().get_active(user_id)
    is_lm_callback = callback.startswith(checklist_offer.CALLBACK_PREFIX)
    is_diag_callback = callback.startswith(diag_choice.CALLBACK_PREFIX)
    if (
        not callback.startswith("menu:")
        and not is_lm_callback
        and not is_diag_callback
        and not q.is_active(rec)
        and not checklist_offer.is_active(rec)
        and not diag_choice.is_pending(rec)
    ):
        return None
    case_id = _case_id_for_max_user(user_id)

    def _log_system(body: str) -> None:
        if case_id:
            append_case_chat_message(
                case_id=case_id, max_user_id=user_id, author_kind="system", body=body
            )

    def _q_reply(body: str, attachments: list[dict[str, Any]] | None) -> bool:
        return _reply(
            bot, user_id=user_id, chat_id=chat_id, text=body,
            attachments=attachments, case_id=case_id,
        )

    if callback == q.MENU_OPERATOR:
        return _handle_operator(bot, user_id=user_id, chat_id=chat_id, store=store)
    if callback == q.MENU_UPLOAD:
        _q_reply(q.MENU_UPLOAD_TEXT, None)
        return MaxHandleResult(
            ok=True, action="menu_upload", case_id=case_id, reply=q.MENU_UPLOAD_TEXT
        )
    if callback == q.MENU_MEMO:
        from sfrfr.integrations.max.checklist_offer import memo_screen_keyboard
        from sfrfr.services.lead_magnet_checklist import build_memo_screen_message

        salutation: str | None = None
        if rec is not None:
            salutation = (rec.max_first_name or "").strip() or None
        body = build_memo_screen_message(name=salutation)
        _q_reply(body, memo_screen_keyboard())
        return MaxHandleResult(
            ok=True, action="lead_magnet_checklist", case_id=case_id, reply=body
        )
    if callback == q.MENU_STATUS:
        body = q.MENU_STATUS_FALLBACK_TEXT
        try:
            from sfrfr.services.client_case_status import reply_text, resolve_for_case

            status = resolve_for_case(case_id)
            if status.kind != "no_docs":
                body = reply_text(status)
            else:
                record = store.find_by_max_user(user_id)
                if record is not None:
                    body = (
                        f"{status_label_ru(record.ctx.status)}. "
                        f"Документов: {len(record.ctx.document_paths)}."
                    )
        except Exception:  # noqa: BLE001
            record = store.find_by_max_user(user_id)
            if record is not None:
                body = (
                    f"{status_label_ru(record.ctx.status)}. "
                    f"Документов: {len(record.ctx.document_paths)}."
                )
        _q_reply(body, None)
        return MaxHandleResult(ok=True, action="status", case_id=case_id, reply=body)

    if rec is None:
        return None
    is_q_callback = callback.startswith(q.CALLBACK_PREFIX)
    has_files = bool(update.get("file_bytes")) or bool(extract_downloadable_files(update))
    text_answer = bool(text) and not callback and not skip_text and not has_files
    if (
        not is_q_callback
        and not is_lm_callback
        and not is_diag_callback
        and not text_answer
    ):
        return None
    if text_answer:
        _append_client_case_message(
            case_id=case_id,
            max_user_id=user_id,
            text=text,
            external_message_id=_max_message_id(update),
        )
    if not q.is_active(rec):
        if is_diag_callback or diag_choice.is_pending(rec):
            out = diag_choice.handle(
                rec,
                _q_reply,
                payload=callback,
                case_id=case_id,
                max_user_id=user_id,
                log_event=_log_system,
            )
            if out is not None:
                return MaxHandleResult(
                    ok=True, action=out[0], case_id=case_id, reply=out[1]
                )
        out = checklist_offer.handle(
            rec,
            _q_reply,
            text=text if text_answer else "",
            payload=callback,
            log_event=_log_system,
        )
        if out is None:
            return None
        return MaxHandleResult(ok=True, action=out[0], case_id=case_id, reply=out[1])
    client_row = _client_row_by_max(user_id)
    action, body = questionnaire_flow.handle_answer(
        rec,
        _q_reply,
        text=text if not callback else "",
        payload=callback,
        client_id=str((client_row or {}).get("id") or "") or None,
        case_id=case_id,
        log_summary=_log_system,
    )
    return MaxHandleResult(ok=True, action=action, case_id=case_id, reply=body)


def _remember_max_profile_names(intake, update: dict[str, Any]) -> None:
    """Фамилия и имя из профиля MAX — для анкеты (ТЗ-35 B1)."""
    user = _user_dict(update)
    first = str(user.get("first_name") or user.get("firstName") or "").strip() or None
    last = str(user.get("last_name") or user.get("lastName") or "").strip() or None
    if not first and not last:
        return
    if (intake.max_first_name, intake.max_last_name) != (first, last):
        intake.max_first_name, intake.max_last_name = first, last
        get_intake_store().save(intake)


def _send_return_reminder(
    bot: MaxBotClient,
    *,
    update: dict[str, Any],
    user_id: str,
    chat_id: int | str | None,
    store,
    text: str,
) -> MaxHandleResult | None:
    """Клиент вернулся после паузы: напомнить шаг. Не None — дальше не обрабатываем."""
    from sfrfr.integrations.max import return_reminder

    if extract_downloadable_files(update) or update.get("file_bytes"):
        return None
    rec = get_intake_store().get_active(user_id)
    if rec is None:
        return None
    case_id = _case_id_for_max_user(user_id)
    record = store.find_by_max_user(user_id)
    local_docs = len(record.ctx.document_paths) if record is not None else 0
    body, stop = return_reminder.remind(
        rec,
        lambda msg, attachments: _reply(
            bot, user_id=user_id, chat_id=chat_id, text=msg,
            attachments=attachments, case_id=case_id,
        ),
        text=text,
        docs_count=return_reminder.count_case_documents(case_id, fallback=local_docs),
    )
    if not stop:
        return None
    _append_client_case_message(
        case_id=case_id,
        max_user_id=user_id,
        text=text,
        external_message_id=_max_message_id(update),
    )
    return MaxHandleResult(ok=True, action="return_reminder", case_id=case_id, reply=body)


def _resume_questionnaire_after_upload(
    bot: MaxBotClient, *, user_id: str, chat_id: int | str | None, case_id: str | None
) -> None:
    """Файл посреди анкеты принят — повторяем текущий вопрос."""
    from sfrfr.integrations.max import questionnaire as q
    from sfrfr.integrations.max import questionnaire_flow

    rec = get_intake_store().get_active(user_id)
    if rec is None or not q.is_active(rec):
        return
    questionnaire_flow.send_current_question(
        rec,
        lambda body, attachments: _reply(
            bot, user_id=user_id, chat_id=chat_id, text=body,
            attachments=attachments, case_id=case_id,
        ),
        prefix="Продолжим анкету.",
    )


def _client_row_by_max(max_user_id: str) -> dict[str, Any] | None:
    try:
        from sfrfr.db.session import get_supabase_client

        rows = (
            get_supabase_client()
            .table("clients")
            .select("*")
            .eq("max_user_id", str(max_user_id))
            .limit(1)
            .execute()
            .data
            or []
        )
        return rows[0] if rows else None
    except Exception:
        return None


def _auth_email_for_row(row: dict[str, Any], max_user_id: str) -> str:
    email = (row.get("email") or "").strip().lower()
    if email and "@" in email:
        return email
    return f"max_{max_user_id}@clients.sfrfr.local"


def _token_hash_for_email(email: str) -> str | None:
    """hashed_token magic link для указанного email (без list_users)."""
    try:
        from sfrfr.db.session import get_supabase_client
        from sfrfr.db.staff_roles import (
            find_user_by_email,
            sync_staff_role_auth_user_id,
            user_id_of,
        )

        normalized = email.strip().lower()
        if "@" not in normalized:
            return None
        client = get_supabase_client()
        existing = find_user_by_email(normalized)
        if existing is None:
            try:
                client.auth.admin.create_user(
                    {
                        "email": normalized,
                        "email_confirm": True,
                        "app_metadata": {"role_source": "staff_max_login"},
                    }
                )
            except Exception as exc:
                err = str(exc).lower()
                if "already" not in err and "registered" not in err:
                    raise
                existing = find_user_by_email(normalized)
        try:
            link = client.auth.admin.generate_link({"type": "magiclink", "email": normalized})
        except Exception:
            if existing is None:
                existing = find_user_by_email(normalized)
            if existing is None:
                return None
            link = client.auth.admin.generate_link({"type": "magiclink", "email": normalized})
        props = getattr(link, "properties", None)
        if props is None and isinstance(link, dict):
            props = link.get("properties") or link
        hashed = None
        if props is not None:
            hashed = getattr(props, "hashed_token", None) or (
                props.get("hashed_token") if isinstance(props, dict) else None
            )
        auth_user = existing or find_user_by_email(normalized)
        if auth_user is not None:
            sync_staff_role_auth_user_id(email=normalized, auth_user_id=user_id_of(auth_user))
        return str(hashed) if hashed else None
    except Exception:
        return None


def _token_hash_for_max(max_user_id: str) -> tuple[str, str] | None:
    """(email, token_hash) для Supabase session на ПК."""
    try:
        from sfrfr.db.session import get_supabase_client
        from sfrfr.db.staff_roles import find_user_by_email

        _ensure_supabase_max_client(max_user_id)
        row = _client_row_by_max(max_user_id)
        if not row:
            return None
        email = _auth_email_for_row(row, max_user_id)
        client = get_supabase_client()
        existing = find_user_by_email(email)
        if existing is None:
            client.auth.admin.create_user(
                {
                    "email": email,
                    "email_confirm": True,
                    "app_metadata": {"role_source": "max_otp_login"},
                }
            )
        hashed = _token_hash_for_email(email)
        if not hashed:
            return None
        return email, hashed
    except Exception:
        return None


def _notify_managers_staff_login(
    bot: MaxBotClient,
    *,
    pending,
) -> int:
    """Отправить руководителям кнопку одобрения через ops-бот (ТЗ-25)."""
    from sfrfr.db.staff_roles import list_manager_max_user_ids
    from sfrfr.integrations.max.ops_bot import get_ops_bot
    from sfrfr.security.login_otp import APPROVE_STAFF_LOGIN_LABEL

    # Служебные кнопки — всегда ops (fallback на клиентский токен, если ops не задан).
    _ = bot
    notify_bot = get_ops_bot()
    settings = get_settings()
    manager_ids = list_manager_max_user_ids(
        extra_ids=settings.staff_login_approver_max_user_ids,
    )
    chat_ids = [
        p.strip()
        for p in (settings.staff_login_approver_max_chat_ids or "").split(",")
        if p.strip()
    ]
    if not manager_ids and not chat_ids:
        return 0
    email = pending.staff_email or pending.contact or "сотрудник"
    text = (
        f"Запрос на вход сотрудника в кабинет.\n"
        f"Почта: {email}\n\n"
        f"Нажмите кнопку, чтобы разрешить вход."
    )
    attachments = inline_callback_keyboard(
        APPROVE_STAFF_LOGIN_LABEL,
        manager_callback_payload_for(pending.ticket_id),
    )
    sent = 0
    targets: list[str | None] = list(manager_ids) if manager_ids else [None] * max(1, len(chat_ids))
    for i, mid in enumerate(targets):
        cid = chat_ids[i] if i < len(chat_ids) else None
        try:
            notify_bot.send_message(
                text=text,
                user_id=str(mid) if mid else None,
                chat_id=cid,
                attachments=attachments,
            )
            sent += 1
        except Exception:
            # fallback: только chat_id
            if cid and mid:
                try:
                    notify_bot.send_message(
                        text=text, chat_id=cid, attachments=attachments
                    )
                    sent += 1
                except Exception:
                    continue
            continue
    if sent:
        mark_manager_notified(ticket_id=pending.ticket_id)
    return sent


def _complete_pc_login(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    ticket_id: str | None,
) -> MaxHandleResult:
    """Подтверждение с телефона → сессия для poll на ПК
    (клиент) или ожидание руководителя (staff)."""
    pending = None
    if ticket_id:
        pending = get_pending(ticket_id)
    if pending is None:
        pending = latest_for_max(user_id)
    if pending is None or pending.status not in {
        "pending_confirm",
        "pending_pair",
        "code_sent",
    }:
        reply = ask_code_from_login_page()
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=False, action="login_no_pending", reply=reply)

    if pending.status == "pending_pair" or not pending.max_user_id:
        # ещё не ввели код — привяжем текущего пользователя и сразу завершим вход
        if pending.audience == "staff":
            contact = (pending.staff_email or "").strip().lower()
            if not contact:
                reply = "Сессия устарела. Начните вход снова на admin."
                _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
                return MaxHandleResult(ok=False, action="login_staff_no_email", reply=reply)
        else:
            row = _ensure_client_row(user_id)
            if not row:
                reply = "Не удалось связать аккаунт. Пришлите 6-значный код со страницы входа."
                _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
                return MaxHandleResult(ok=False, action="login_no_client", reply=reply)
            contact = _auth_email_for_row(row, user_id)
        pending = (
            bind_max_by_code(
                pair_code=pending.pair_code,
                max_user_id=user_id,
                contact=contact,
            )
            or pending
        )
        if pending.status != "pending_confirm":
            reply = ask_code_from_login_page()
            _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
            return MaxHandleResult(ok=False, action="login_need_code", reply=reply)

    # Staff: первый вход — руководитель; дальше тот же MAX входит сам
    if pending.audience == "staff":
        from sfrfr.db.staff_roles import (
            get_staff_role_by_email,
            is_staff_login_trusted,
        )

        staff_email = (pending.staff_email or "").strip().lower()
        if not staff_email or get_staff_role_by_email(staff_email) is None:
            reply = "Нет доступа. Обратитесь к администратору."
            _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
            return MaxHandleResult(ok=False, action="login_not_staff", reply=reply)

        if is_staff_login_trusted(email=staff_email, max_user_id=user_id):
            token_hash = _token_hash_for_email(staff_email)
            if not token_hash:
                reply = "Ошибка входа. Попробуйте позже."
                _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
                return MaxHandleResult(ok=False, action="login_token_failed", reply=reply)
            approved = approve(
                ticket_id=pending.ticket_id,
                token_hash=token_hash,
                email=staff_email,
            )
            if not approved:
                reply = "Сессия устарела. Начните вход снова на компьютере."
                _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
                return MaxHandleResult(ok=False, action="login_expired", reply=reply)
            reply = "Готово. Смотрите компьютер."
            _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
            return MaxHandleResult(ok=True, action="login_approved_trusted", reply=reply)

        waiting = mark_pending_manager(ticket_id=pending.ticket_id)
        if not waiting:
            reply = "Сессия устарела. Начните вход снова на компьютере."
            _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
            return MaxHandleResult(ok=False, action="login_expired", reply=reply)
        sent = _notify_managers_staff_login(bot, pending=waiting)
        if sent == 0:
            reply = "Нет руководителя в системе. Обратитесь к администратору."
            _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
            return MaxHandleResult(
                ok=True,
                action="login_pending_manager_no_approvers",
                reply=reply,
            )
        reply = "Ждите руководителя."
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=True, action="login_pending_manager", reply=reply)

    tokens = _token_hash_for_max(user_id)
    if not tokens:
        auth_event(
            "max_login",
            outcome="error",
            max_user_id=user_id,
            ticket=pending.ticket_id,
            reason="login_token_failed",
        )
        reply = "Ошибка входа. Попробуйте позже."
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=False, action="login_token_failed", reply=reply)
    email, token_hash = tokens
    approved = approve(ticket_id=pending.ticket_id, token_hash=token_hash, email=email)
    if not approved:
        auth_event(
            "max_login",
            outcome="denied",
            max_user_id=user_id,
            ticket=pending.ticket_id,
            reason="login_expired",
        )
        reply = "Сессия устарела. Начните вход снова на компьютере."
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=False, action="login_expired", reply=reply)

    auth_event(
        "max_login",
        outcome="ok",
        max_user_id=user_id,
        ticket=pending.ticket_id,
        status="approved",
    )
    _send_open_cabinet_link(bot, user_id=user_id, chat_id=chat_id, contact=email)
    reply = channel_choice_after_login_message()
    return MaxHandleResult(ok=True, action="login_approved", reply=reply)


def _approve_staff_by_manager(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    ticket_id: str,
) -> MaxHandleResult:
    """Руководитель разрешил вход сотрудника на ПК."""
    from sfrfr.db.staff_roles import (
        get_staff_role_by_email,
        list_manager_max_user_ids,
        trust_staff_login,
    )

    settings = get_settings()
    manager_ids = list_manager_max_user_ids(
        extra_ids=settings.staff_login_approver_max_user_ids,
    )
    if str(user_id) not in {str(m) for m in manager_ids}:
        reply = "Нет права на это действие."
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=False, action="manager_forbidden", reply=reply)

    pending = get_pending(ticket_id)
    if pending is None or pending.status != "pending_manager":
        reply = "Заявка уже обработана или устарела."
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=False, action="manager_no_pending", reply=reply)

    staff_email = (pending.staff_email or "").strip().lower()
    if not staff_email or get_staff_role_by_email(staff_email) is None:
        reply = "Сотрудник не найден."
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=False, action="manager_not_staff", reply=reply)

    token_hash = _token_hash_for_email(staff_email)
    if not token_hash:
        reply = "Ошибка входа. Попробуйте позже."
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=False, action="manager_token_failed", reply=reply)

    approved = approve(ticket_id=pending.ticket_id, token_hash=token_hash, email=staff_email)
    if not approved:
        reply = "Сессия устарела."
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=False, action="manager_expired", reply=reply)

    # Запомнить MAX сотрудника — следующие входы без руководителя
    employee_max = str(pending.max_user_id or "").strip()
    if employee_max:
        try:
            trust_staff_login(email=staff_email, max_user_id=employee_max)
        except Exception:
            pass

    reply = "Вход разрешён."
    _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
    # уведомить сотрудника в MAX, если известен
    if pending.max_user_id and str(pending.max_user_id) != str(user_id):
        try:
            bot.send_message(
                text="Вход разрешён. Смотрите экран компьютера.",
                user_id=str(pending.max_user_id),
            )
        except Exception:
            pass
    return MaxHandleResult(ok=True, action="manager_approved", reply=reply)


def _send_confirm_button(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    ticket_id: str,
) -> None:
    """Кнопка подтверждения: callback + link (если удалось выпустить URL)."""
    login_url: str | None = None
    try:
        _ensure_supabase_max_client(user_id)
        row = _client_row_by_max(user_id)
        if row:
            contact = _auth_email_for_row(row, user_id)
            login_url = issue_login_link(
                contact=contact,
                max_user_id=str(user_id),
            ).login_url
    except Exception as exc:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).warning("max_login_link_failed: %s", exc)

    text = confirm_web_login_message()
    if login_url:
        text = f"{text}\n{login_url}"
    attachments = inline_confirm_login_keyboard(
        ticket_id=ticket_id,
        login_url=login_url,
        label=CONFIRM_WEB_LOGIN_LABEL,
    )
    ok = _reply(bot, user_id=user_id, chat_id=chat_id, text=text, attachments=attachments)
    if not ok:
        # запас: только callback без link
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=confirm_web_login_message(),
            attachments=inline_callback_keyboard(
                CONFIRM_WEB_LOGIN_LABEL,
                f"confirm_web_login|{ticket_id}",
            ),
        )


def _send_open_cabinet_link(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    contact: str,
) -> None:
    issued = issue_login_link(contact=contact, max_user_id=str(user_id))
    attachments = inline_channel_choice_keyboard(
        app_url=issued.login_url,
        cabinet_url=issued.login_url,
    )
    _reply(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        text=channel_choice_after_login_message(),
        attachments=attachments,
    )


def _issue_login_code_to_max(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
) -> MaxHandleResult:
    """Выдать код в MAX для ввода на странице входа кабинета."""
    from sfrfr.integrations.max.client import inline_link_keyboard

    row = _ensure_client_row(user_id)
    if not row:
        reply = "Не удалось подготовить вход. Попробуйте ещё раз через минуту."
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=False, action="login_no_client", reply=reply)

    contact = _auth_email_for_row(row, user_id)
    pending = ensure_pending_for_max(max_user_id=user_id, contact=contact)
    try:
        issued = issue_login_link(contact=contact, max_user_id=user_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("issue_login_link failed max=%s: %s", user_id, exc)
        reply = "Не удалось создать код. Попробуйте позже."
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=False, action="login_code_failed", reply=reply)

    attach_otp_verify_ticket(
        ticket_id=pending.ticket_id,
        otp_verify_ticket=issued.ticket,
        otp_code=issued.code,
        max_user_id=user_id,
        contact=contact,
    )
    login_url = cabinet_login_with_verify_url(verify_ticket=issued.ticket)
    reply = login_code_message(code=issued.code, login_url=login_url)
    _reply(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        text=reply,
        attachments=inline_link_keyboard(OPEN_CABINET_BUTTON_LABEL, login_url),
    )
    auth_event(
        "max_login_code",
        outcome="ok",
        max_user_id=user_id,
        ticket=pending.ticket_id,
        status="code_sent",
    )
    return MaxHandleResult(
        ok=True,
        action="login_code_sent",
        reply=reply,
        detail=pending.ticket_id,
    )


def _handle_pair_code(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    code: str,
) -> MaxHandleResult:
    """Legacy/staff: код с экрана ПК. Клиенту — выдать код для ввода на сайте."""
    row = _ensure_client_row(user_id)
    contact = (
        _auth_email_for_row(row, user_id)
        if row
        else f"max_{user_id}@clients.sfrfr.local"
    )
    pending = bind_max_by_code(
        pair_code=code, max_user_id=user_id, contact=contact
    )
    if pending:
        auth_event(
            "max_pair",
            outcome="ok",
            max_user_id=user_id,
            ticket=pending.ticket_id,
            status=pending.status,
        )
        if pending.audience == "staff":
            from sfrfr.security.login_otp import CONFIRM_STAFF_CABINET_LOGIN_LABEL

            reply = (
                "Код принят.\n"
                f"Нажмите «{CONFIRM_STAFF_CABINET_LOGIN_LABEL}» — "
                "на компьютере откроется кабинет сотрудника."
            )
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=reply,
                attachments=inline_confirm_login_keyboard(
                    ticket_id=pending.ticket_id,
                    label=CONFIRM_STAFF_CABINET_LOGIN_LABEL,
                ),
            )
            return MaxHandleResult(ok=True, action="staff_pair_accepted", reply=reply)
        return _complete_pc_login(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            ticket_id=pending.ticket_id,
        )
    return _issue_login_code_to_max(bot, user_id=user_id, chat_id=chat_id)


def _send_confirm_web_login(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    callback_payload: str = "",
) -> MaxHandleResult:
    """Клиент в системе: подтвердить вход на ПК. Новый MAX — код для ввода на сайте."""
    ticket_from_cb = parse_confirm_callback(callback_payload)
    if ticket_from_cb is not None:
        return _complete_pc_login(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            ticket_id=ticket_from_cb or None,
        )
    pending = latest_for_max(user_id)
    if pending and pending.audience == "staff":
        return _complete_pc_login(
            bot, user_id=user_id, chat_id=chat_id, ticket_id=pending.ticket_id
        )
    row = _ensure_client_row(user_id)
    if row:
        contact = _auth_email_for_row(row, user_id)
        if not pending or pending.audience == "client":
            if not pending:
                pending = ensure_pending_for_max(max_user_id=user_id, contact=contact)
            return _complete_pc_login(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                ticket_id=pending.ticket_id,
            )
    return _issue_login_code_to_max(bot, user_id=user_id, chat_id=chat_id)


def _docs_request_text(*, has_docs: bool) -> str:
    if has_docs:
        return (
            "Пришлите следующий файл прямо в этот чат. "
            "Вопросы пишите здесь."
        )
    return (
        "Получите выписку ИЛС, затем пришлите её в этот чат. "
        "Вопросы пишите здесь."
    )


def _draft_preview(record) -> str:  # noqa: ANN001 - CaseRecord
    draft = record.ctx.draft
    if not draft:
        return "Черновик ещё не готов. Пришлите документы, затем /run."
    body = (draft.body or "").strip()
    preview = body[:1500] + ("…" if len(body) > 1500 else "")
    title = draft.title or "Черновик заявления"
    return f"{title}\n\n{preview}"


def _handle_marketing_consent(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    callback: str,
    text: str,
) -> MaxHandleResult | None:
    """Кнопки согласия на рекламу в MAX и команда СТОП."""
    from sfrfr.db.marketing_consent_repository import MarketingConsentRepository
    from sfrfr.integrations.max.marketing_consent_flow import (
        MARKETING_CONSENT_NO,
        MARKETING_CONSENT_UNSUB,
        MARKETING_CONSENT_YES,
        REVOKED_TEXT,
        THANKS_DENIED_TEXT,
        THANKS_GRANTED_TEXT,
        consent_version,
        marketing_unsub_keyboard,
    )
    from sfrfr.services.marketing_consent import (
        contact_key_for_max,
        is_stop_command,
    )

    cb = (callback or "").strip()
    stop = is_stop_command(text) or cb == MARKETING_CONSENT_UNSUB
    grant = cb == MARKETING_CONSENT_YES
    deny = cb == MARKETING_CONSENT_NO
    if not (stop or grant or deny):
        return None

    _signal_bot_typing(bot, chat_id=chat_id)
    case_id = _case_id_for_max_user(user_id)
    client_id: str | None = None
    try:
        from sfrfr.db.session import get_supabase_client

        row = (
            get_supabase_client()
            .table("clients")
            .select("id")
            .eq("max_user_id", str(user_id))
            .limit(1)
            .execute()
            .data
            or []
        )
        if row:
            client_id = str(row[0].get("id") or "") or None
    except Exception:  # noqa: BLE001
        client_id = None

    repo = MarketingConsentRepository()
    key = contact_key_for_max(str(user_id))
    if grant:
        status = "granted"
        source = "max_bot_button"
        reply = THANKS_GRANTED_TEXT
        attachments = marketing_unsub_keyboard()
        action = "marketing_consent_granted"
    elif deny:
        status = "denied"
        source = "max_bot_button"
        reply = THANKS_DENIED_TEXT
        attachments = None
        action = "marketing_consent_denied"
    else:
        status = "revoked"
        source = "stop_command" if is_stop_command(text) else "max_bot_button"
        reply = REVOKED_TEXT
        attachments = None
        action = "marketing_consent_revoked"

    try:
        repo.record_event(
            contact_key=key,
            channel="max",
            status=status,  # type: ignore[arg-type]
            source=source,
            consent_text_version=consent_version(),
            proof_id=cb or "STOP",
            case_id=case_id,
            client_id=client_id,
            suppression_reason="user_stop" if status == "revoked" else None,
            metadata={"max_user_id": str(user_id)},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("marketing_consent_record_failed: %s", exc)

    _reply(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        text=reply,
        attachments=attachments,
        case_id=case_id,
    )
    return MaxHandleResult(ok=True, action=action, case_id=case_id, reply=reply)


def _handle_client_free_text(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    store,
    text: str,
    intake,
    case_id: str | None,
    exclude_message_id: str | None = None,
) -> MaxHandleResult:
    """Свободный текст: стоп после специалиста / intake из фразы / LLM ТЗ-26."""
    from sfrfr.integrations.max.staff_client_ping import notify_staff_client_message

    notify_staff_client_message(user_id=user_id, case_id=case_id, snippet=text)
    from sfrfr.integrations.max import submission_nudge
    from sfrfr.integrations.max.bot_owned import (
        WAITING_FOR_STAFF_TEXT,
        is_handed_to_operator,
    )
    from sfrfr.integrations.max.intake_from_text import try_resolve_from_user_text

    # Прямой вопрос о гарантии/подаче/решении СФР — сразу, вне счётчика ритма.
    if submission_nudge.is_direct_submission_question(text):
        body = submission_nudge.direct_answer_text()
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=body,
            case_id=case_id,
            logical=False,
        )
        return MaxHandleResult(
            ok=True, action="submission_position_direct", case_id=case_id, reply=body
        )

    if is_handed_to_operator(intake):
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=WAITING_FOR_STAFF_TEXT,
            case_id=case_id,
        )
        return MaxHandleResult(
            ok=True,
            action="waiting_for_staff",
            case_id=case_id,
            reply=WAITING_FOR_STAFF_TEXT,
        )

    intake_pl = try_resolve_from_user_text(user_text=text, intake=intake)
    if intake_pl:
        handled = _handle_intake_callback(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            store=store,
            payload=intake_pl,
        )
        if handled is not None:
            return handled

    # Единый статус дела: не просить комплект, если документы уже есть /
    # идёт приём / задача / E/F закрыты без анализа.
    status_handled = _reply_from_case_status(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        text=text,
        case_id=case_id,
        exclude_message_id=exclude_message_id,
    )
    if status_handled is not None:
        return status_handled

    from sfrfr.integrations.max.llm_chat import reply_to_free_text

    reply, attachments, action = reply_to_free_text(
        user_text=text,
        intake=intake,
        case_id=case_id,
        exclude_message_id=exclude_message_id,
    )
    if reply:
        from sfrfr.services.max_e05_f04_path import (
            ACTION_E05_F04,
            PolicyReply,
            deliver_policy_reply_via_outbox,
            handle_result_detail_from_delivery,
        )

        delivery_detail = ""
        if action == ACTION_E05_F04 and case_id and user_id:
            outcome = deliver_policy_reply_via_outbox(
                case_id=str(case_id),
                max_user_id=str(user_id),
                reply=PolicyReply(
                    text=reply,
                    attachments=list(attachments or []),
                    action=action,
                ),
                process_now=True,
            )
            delivery_detail = handle_result_detail_from_delivery(outcome)
            # Исходы различимы: prepared≠enqueued≠sent≠read.
            # Сбой enqueue: один раз тот же policy-текст напрямую — без
            # противоречащего «фактов недостаточно», если ошибка уже подтверждена.
            # enqueued=True: второго _reply нет (даже если sent=False) — не дублируем
            # с outbox worker; исход фиксируем в detail.
            if not outcome.get("enqueued"):
                _reply(
                    bot,
                    user_id=user_id,
                    chat_id=chat_id,
                    text=reply,
                    attachments=[],
                    case_id=case_id,
                )
        else:
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=reply,
                attachments=attachments,
                case_id=case_id,
            )
        return MaxHandleResult(
            ok=True,
            action=action,
            case_id=case_id,
            reply=reply or None,
            detail=delivery_detail,
        )
    return MaxHandleResult(
        ok=True,
        action=action,
        case_id=case_id,
        reply=reply or None,
    )


def _reply_from_case_status(
    bot: MaxBotClient,
    *,
    user_id: str,
    chat_id: int | str | None,
    text: str,
    case_id: str | None,
    exclude_message_id: str | None = None,
) -> MaxHandleResult | None:
    """Ответ по SoT статуса. None — нет документов / staff ведёт / пусть LLM."""
    _ = exclude_message_id  # сообщение клиента уже сохранено выше по handler
    from sfrfr.services.client_case_status import (
        classify_user_intent,
        reply_text,
        resolve_for_case,
    )

    cid = str(case_id or "").strip() or None
    if not cid:
        return None
    try:
        status = resolve_for_case(cid)
    except Exception as exc:  # noqa: BLE001
        logger.debug("case status resolve skipped: %s", exc)
        return None
    if status.kind in {"no_docs", "staff_active"}:
        return None
    intent = classify_user_intent(text)
    body = reply_text(status, intent=intent)
    # Поверх активного оффера 3000 / pending diag — не слать receiving «обрабатываем».
    try:
        from sfrfr.integrations.max import diag_choice
        from sfrfr.integrations.max.intake import get_intake_store

        rec = get_intake_store().get_active(str(user_id))
        if diag_choice.is_pending(rec):
            if intent == "working_question":
                body = (
                    "Мы на связи. Если оформляете диагностику — нажмите "
                    "«Оформить диагностику 3 000 ₽» в сообщении выше."
                )
            elif intent == "thanks":
                body = (
                    "Пожалуйста. Кнопка «Оформить диагностику 3 000 ₽» — "
                    "в сообщении выше."
                )
            elif status.kind in {"receiving", "checking"}:
                body = (
                    "Документы в деле. Следующий шаг — кнопка диагностики "
                    "в сообщении выше или /checklist."
                )
    except Exception:  # noqa: BLE001
        pass
    if not body:
        return None
    # Не дублировать тот же статусный ответ подряд (каша «обрабатываем»).
    try:
        from sfrfr.services.case_chat_context import fetch_recent_case_messages

        recent = fetch_recent_case_messages(cid, limit=6) or []
        for row in recent:
            kind = str(row.get("author_kind") or "").lower()
            if kind not in {"bot", "system"}:
                continue
            prev = " ".join(str(row.get("body") or "").split())
            if prev and prev == " ".join(body.split()):
                return MaxHandleResult(
                    ok=True,
                    action="case_status_reply_dedup",
                    case_id=cid,
                    reply=None,
                )
            break
    except Exception:  # noqa: BLE001
        pass
    _reply(bot, user_id=user_id, chat_id=chat_id, text=body, case_id=cid)
    return MaxHandleResult(
        ok=True, action="case_status_reply", case_id=cid, reply=body
    )


def handle_max_update(
    update: dict[str, Any],
    *,
    bot: MaxBotClient | None = None,
) -> MaxHandleResult:
    """
    Сценарий ТЗ-20 (+ лента чата с /start):
    /start — диагностика и раннее дело для переписки в карточке
    intake:* — цели и вопросы
    /login — вход в веб-кабинет по коду
    /cabinet /status /documents /checklist /help — меню вернувшегося клиента
    вложения — принимаем в дело (канал чат-бот MAX); кабинет — альтернатива
    «Нужен чек-лист документов» — лид-магнит: перечень для анализа + PDF
    """
    bot = bot or MaxBotClient()
    text = _text(update).strip()
    callback = _callback_payload(update)
    user_id = _user_id(update)
    chat_id = _chat_id(update)
    update_type = str(update.get("update_type") or update.get("type") or "").lower()
    lower = text.lower()
    confirm_cb = parse_confirm_callback(callback)
    manager_ticket = parse_manager_callback(callback)
    start_hit = (
        callback == START_DIALOG_CALLBACK or lower in _START_TRIGGERS or lower.startswith("/start")
    )
    login_hit = (
        confirm_cb is not None
        or lower in _LOGIN_TRIGGERS
        or lower.startswith("/login")
        or CONFIRM_WEB_LOGIN_LABEL.lower() in lower
    )

    # Канал/группа: chat_id из bot_added (GET /chats снят с июня 2026).
    if "bot_added" in update_type or update_type.endswith("bot_added"):
        entry = remember_chat_id(
            chat_id,
            source="webhook_bot_added",
            update_type=update_type,
        )
        logger.info("max_bot_added chat_id=%s user_id=%s", chat_id, user_id)
        return MaxHandleResult(
            ok=True,
            action="bot_added",
            detail=f"chat_id={chat_id}" if entry else "no chat_id",
        )
    if "bot_removed" in update_type:
        logger.info("max_bot_removed chat_id=%s user_id=%s", chat_id, user_id)
        return MaxHandleResult(ok=True, action="bot_removed", detail=f"chat_id={chat_id}")

    if chat_id is not None and _looks_like_channel_update(update):
        remember_chat_id(chat_id, source="webhook_channel_message", update_type=update_type)

    if not user_id:
        return MaxHandleResult(ok=False, action="ignore", detail="no user_id")

    incoming_message_id = _max_message_id(update)
    if incoming_message_id and not callback:
        try:
            from sfrfr.services.case_chat_delivery import find_message_by_external_id

            existing_message = find_message_by_external_id(incoming_message_id)
        except Exception as exc:  # noqa: BLE001
            logger.debug("max webhook dedupe lookup skipped: %s", exc)
            existing_message = None
        if existing_message:
            return MaxHandleResult(
                ok=True,
                action="duplicate_webhook",
                case_id=str(existing_message.get("case_id") or "") or None,
                detail=f"external_message_id={incoming_message_id}",
            )

    store = get_case_store()
    display_name = _display_name_from_update(update, user_id)
    welcome_text = format_welcome_text(display_name=display_name)
    _remember_max_display_name(user_id, display_name)

    # Раннее дело для ленты: даже до кабинета / оператора переписка видна в карточке.
    intake_early = get_intake_store().get_active(user_id)
    if intake_early is None and (
        callback or text or "bot_started" in update_type or start_hit
    ):
        intake_early = get_intake_store().upsert_started(user_id)
    returned_after_pause = False
    if intake_early is not None:
        from sfrfr.integrations.max import return_reminder

        _remember_max_profile_names(intake_early, update)
        returned_after_pause = return_reminder.touch(intake_early)
    if intake_early is not None and not intake_early.case_id:
        try:
            _ensure_case_for_intake(
                user_id=user_id,
                chat_id=chat_id,
                intake=intake_early,
                store=store,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("early case for chat failed max=%s: %s", user_id, exc)
    try:
        from sfrfr.services.case_chat_delivery import mark_chat_activity

        active_case_id = _chat_case_id(
            user_id,
            preferred=intake_early.case_id if intake_early else None,
        )
        if active_case_id:
            mark_chat_activity(active_case_id, "max")
    except Exception as exc:  # noqa: BLE001
        logger.debug("max chat activity skipped user=%s: %s", user_id, exc)

    # Нажатие кнопки в MAX — в ленту дела (история для сотрудника).
    if callback:
        from sfrfr.integrations.max.webhook_dedupe import claim_callback_id

        callback_event_id = _callback_id(update)
        # ACK сразу — иначе MAX шлёт тот же callback повторно.
        _ack_message_callback(
            bot,
            update,
            notification=_callback_ack_notification(callback),
        )
        if callback_event_id and not claim_callback_id(callback_event_id):
            return MaxHandleResult(
                ok=True,
                action="duplicate_callback",
                detail=f"callback_id={callback_event_id}",
            )
        if _is_rapid_repeat_callback(user_id=user_id, payload=callback):
            # Пользователь нажал ту же кнопку повторно: подтверждаем и не плодим
            # одинаковые шаги. Важно: текст реально отправляем — раньше клиент
            # видел тишину и считал кнопку некликабельной.
            cooldown_text = (
                "Уже обрабатываю этот выбор. "
                "Если ответ не появился сразу, подождите пару секунд."
            )
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=cooldown_text,
                case_id=_case_id_for_max_user(user_id),
            )
            return MaxHandleResult(
                ok=True,
                action="duplicate_payload_cooldown",
                detail=f"payload={callback}",
                reply=cooldown_text,
            )

        from sfrfr.integrations.max.case_chat_log import format_button_press

        press_text = format_button_press(callback)
        case_for_cb = _case_id_for_max_user(user_id)
        _append_client_case_message(
            case_id=case_for_cb,
            max_user_id=user_id,
            text=press_text,
            external_message_id=(
                f"max_cb:{callback_event_id}" if callback_event_id else None
            ),
        )
        if case_for_cb and _should_notify_ops_callback(callback):
            try:
                from sfrfr.integrations.max.staff_client_ping import (
                    notify_staff_client_message,
                )

                notify_staff_client_message(
                    user_id=user_id,
                    case_id=case_for_cb,
                    snippet=press_text,
                    kind="callback",
                )
            except Exception:  # noqa: BLE001
                logger.debug("callback ops ping skipped", exc_info=True)
        # Soft-кнопки от DeepSeek → intake FSM если канон шага, иначе свободный текст
        if callback.startswith("llmsoft:"):
            parts = callback.split(":", 2)
            soft = parts[2].strip() if len(parts) > 2 else ""
            if soft:
                from sfrfr.integrations.max.intake_from_text import try_resolve_from_user_text
                from sfrfr.services.max_bot_invoice import resolve_offer_cta

                soft_intake = get_intake_store().get_active(user_id)
                offer_pl = resolve_offer_cta(soft)
                if offer_pl:
                    callback = offer_pl
                else:
                    intake_pl = try_resolve_from_user_text(
                        user_text=soft, intake=soft_intake
                    )
                    if intake_pl:
                        callback = intake_pl
                    else:
                        text = soft
                        callback = ""
                        lower = text.lower()

        if callback.startswith("offer:"):
            from sfrfr.services.max_bot_invoice import handle_offer_callback

            cid = _case_id_for_max_user(user_id)
            if cid:
                out = handle_offer_callback(
                    case_id=cid,
                    max_user_id=user_id,
                    payload=callback,
                    intake=get_intake_store().get_active(user_id),
                )
                if out and out.get("skipped"):
                    _reply(
                        bot,
                        user_id=user_id,
                        chat_id=chat_id,
                        text=(
                            "Хорошо — можно идти по плану диагностики самостоятельно. "
                            "Если понадобится помощь — нажмите «Заказать звонок» "
                            "и оставьте телефон с именем."
                        ),
                        case_id=cid,
                    )
                    return MaxHandleResult(
                        ok=True, action="offer_docs_skip", reply="skipped"
                    )
                if out and (
                    out.get("offered") or out.get("reminded") or out.get("order")
                ):
                    return MaxHandleResult(
                        ok=True,
                        action=f"offer_{out.get('tariff', 'step')}",
                        reply="offered",
                    )
            callback = ""

    # Marketing consent: кнопки + команда СТОП (отдельно от ПДн).
    mkt = _handle_marketing_consent(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        callback=callback,
        text=text,
    )
    if mkt is not None:
        return mkt

    # Отказ от согласия ПДн (кнопка «Не согласен»).
    from sfrfr.services.client_pdn_consent import (
        CONSENT_DECLINED_TEXT,
        PDN_CONSENT_DECLINE_CALLBACK,
        consent_declined_keyboard,
    )

    if callback == PDN_CONSENT_DECLINE_CALLBACK:
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=CONSENT_DECLINED_TEXT,
            attachments=consent_declined_keyboard(),
            case_id=_case_id_for_max_user(user_id),
        )
        return MaxHandleResult(
            ok=True, action="pdn_consent_declined", reply=CONSENT_DECLINED_TEXT
        )

    # ТЗ-35 A2: без согласия ПДн — только «Начать», вход сотрудника и код с экрана;
    # анкету, текст и файлы не принимаем.
    digits_early = "".join(ch for ch in text if ch.isdigit())
    pair_code_hit = len(digits_early) == 6 and len("".join(text.split())) <= 24
    consent_exempt = (
        start_hit or "bot_started" in update_type or manager_ticket or login_hit or pair_code_hit
    )
    if not consent_exempt and not _client_has_pdn_consent(user_id):
        return _reply_consent_gate(bot, user_id=user_id, chat_id=chat_id)

    if _update_expects_bot_reply(
        update_type=update_type,
        text=text,
        callback=callback,
        start_hit=start_hit,
        login_hit=login_hit,
        update=update,
    ):
        _signal_bot_typing(bot, chat_id=chat_id)

    # Нажатие «Начать» в MAX приходит как bot_started — раньше падало в сухой fallback.
    if "bot_started" in update_type:
        if not _client_has_pdn_consent(user_id):
            return _reply_consent_gate(bot, user_id=user_id, chat_id=chat_id)
        return _handle_bot_start(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            store=store,
            welcome_text=None,
            accept_consent=False,
            display_name=display_name,
        )

    if manager_ticket:
        return _approve_staff_by_manager(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            ticket_id=manager_ticket,
        )

    if start_hit:
        # Кнопка «Начать» = согласие + старт; /start без согласия → ворота.
        pressed_start = callback == START_DIALOG_CALLBACK or lower == START_DIALOG_LABEL.lower()
        if pressed_start:
            from sfrfr.services.client_pdn_consent import max_consent_evidence

            return _handle_bot_start(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                store=store,
                welcome_text=None,
                accept_consent=True,
                display_name=display_name,
                consent_evidence=max_consent_evidence(
                    update_type=update_type,
                    callback_id=_callback_id(update),
                    chat_id=chat_id,
                    message_id=_max_message_id(update),
                    via="button" if callback else "text",
                ),
            )
        if not _client_has_pdn_consent(user_id):
            return _reply_consent_gate(bot, user_id=user_id, chat_id=chat_id)
        return _handle_bot_start(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            store=store,
            welcome_text=None,
            accept_consent=False,
            display_name=display_name,
        )

    if returned_after_pause and text and not callback and not login_hit and not pair_code_hit:
        reminded = _send_return_reminder(
            bot, update=update, user_id=user_id, chat_id=chat_id, store=store, text=text
        )
        if reminded is not None:
            return reminded

    # «Это все документы»: итог комплекта без специалиста.
    from sfrfr.integrations.max import document_background as doc_bg

    if callback == doc_bg.DONE_PAYLOAD or (
        not callback and doc_bg.is_done_text(text)
    ):
        _done_rec = get_intake_store().get_active(user_id)
        _done_seen = bool((_done_rec.q_answers or {}).get("_docs_seen")) if _done_rec else False
        if callback == doc_bg.DONE_PAYLOAD or _done_seen:
            _done_case = _chat_case_id(
                user_id, preferred=(_done_rec.case_id if _done_rec else None)
            )
            try:
                doc_bg.reset_quiet_state()
            except Exception:  # noqa: BLE001
                pass
            _final, _complete = doc_bg.final_message_for_case(_done_case)
            _reply(bot, user_id=user_id, chat_id=chat_id, text=_final, case_id=_done_case)
            return MaxHandleResult(
                ok=True,
                action="docs_done_complete" if _complete else "docs_done_incomplete",
                case_id=_done_case,
                reply=_final,
            )

    # Старые кнопки подтверждения типа: не роняем, новых таких не шлём.
    if callback.startswith("max:doc:confirm:") or callback.startswith("max:doc:type:"):
        from sfrfr.integrations.max import document_type_flow as doc_type_flow

        intake_for_type = get_intake_store().get_active(user_id)
        if intake_for_type is None:
            intake_for_type = get_intake_store().upsert_started(user_id)
        type_case_id = _chat_case_id(
            user_id,
            preferred=(intake_for_type.case_id if intake_for_type else None),
        )

        def _type_reply(
            body: str, attachments: list[dict[str, Any]] | None = None
        ) -> None:
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=body,
                attachments=attachments,
                case_id=type_case_id,
            )

        type_out = doc_type_flow.handle(
            intake_for_type,
            _type_reply,
            payload=callback,
            case_id=type_case_id,
        )
        if type_out is not None:
            if type_out[0] in {"doc_type_confirmed", "doc_type_set"}:
                try:
                    from sfrfr.integrations.max.staff_client_ping import (
                        notify_staff_client_message,
                    )

                    notify_staff_client_message(
                        user_id=user_id,
                        case_id=type_case_id,
                        snippet=f"Клиент подтвердил тип документа. {type_out[1]}",
                        kind="doc_type",
                    )
                except Exception as exc:  # noqa: BLE001 — пинг не роняет ответ клиенту
                    logger.debug("doc_type staff ping skipped: %s", exc)
            return MaxHandleResult(
                ok=True,
                action=type_out[0],
                case_id=type_case_id,
                reply=type_out[1],
            )

    q_result = _handle_questionnaire_or_menu(
        bot,
        update=update,
        user_id=user_id,
        chat_id=chat_id,
        store=store,
        text=text,
        callback=callback,
        skip_text=login_hit or pair_code_hit or lower.startswith("/"),
    )
    if q_result is not None:
        return q_result
    if callback == "menu:docs":
        callback, text, lower = "", "/docs", "/docs"

    intake_result = _handle_intake_callback(
        bot,
        user_id=user_id,
        chat_id=chat_id,
        store=store,
        payload=callback,
    )
    if intake_result is not None:
        return intake_result

    if callback.startswith("svy:"):
        from sfrfr.integrations.max.survey_flow import handle_survey_callback

        survey = handle_survey_callback(user_id=user_id, payload=callback)
        if survey is not None:
            text = str(survey.get("text") or "")
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=text,
                attachments=survey.get("attachments"),
            )
            return MaxHandleResult(ok=True, action="survey_clarity", reply=text)

    if callback.startswith("review:"):
        from sfrfr.integrations.max.review_flow import handle_review_callback

        review = handle_review_callback(user_id=user_id, payload=callback)
        if review is not None:
            text = str(review.get("text") or "")
            _reply(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                text=text,
                attachments=review.get("attachments"),
            )
            return MaxHandleResult(ok=True, action="review_flow", reply=text)

    if lower in {
        CALL_OPERATOR_LABEL.lower(),
        CALLBACK_REQUEST_LABEL.lower(),
        "позвать специалиста",
        "заказать звонок",
        "оператор",
    }:
        return _handle_operator(bot, user_id=user_id, chat_id=chat_id, store=store)

    intake_cb = get_intake_store().get_active(user_id)
    if text and not callback and is_callback_waiting(intake_cb):
        return _handle_callback_contact_text(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            store=store,
            intake=intake_cb,
            text=text,
        )

    if login_hit:
        return _send_confirm_web_login(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            callback_payload=callback,
        )

    # Код с экрана компьютера (6 цифр), допускаем короткие фразы вокруг
    digits_only = "".join(ch for ch in text if ch.isdigit())
    compact = "".join(ch for ch in text if not ch.isspace())
    if len(digits_only) == 6 and len(compact) <= 24:
        return _handle_pair_code(bot, user_id=user_id, chat_id=chat_id, code=digits_only)

    intake = get_intake_store().get_active(user_id)
    record = store.find_by_max_user(user_id)

    # Если уже ждём кнопку подтверждения — не теряем пользователя
    resumed = _resume_pending_confirm_if_any(bot, user_id=user_id, chat_id=chat_id)
    if resumed is not None and not lower.startswith("/"):
        return resumed

    if lower.startswith("/help") or lower in {"помощь", "канал"}:
        pending = latest_for_max(user_id)
        if pending is not None and pending.status == "pending_confirm":
            return _complete_pc_login(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                ticket_id=pending.ticket_id,
            )
        reply = (
            "Команды: /start — диагностика, "
            "/documents — какие документы нужны, /checklist — чек-лист для анализа, "
            "/status — статус дела. "
            "Всегда можно позвать специалиста. "
            "Документы присылайте прямо в этот чат (PDF/JPG/PNG)."
        )
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=reply,
            attachments=goal_keyboard() if intake is None or intake.goal is None else None,
        )
        return MaxHandleResult(
            ok=True,
            action="help",
            case_id=(intake.case_id if intake else None) or (record.case_id if record else None),
            reply=reply,
        )

    if lower.startswith("/cabinet") or lower.startswith("/web"):
        if intake is None:
            intake = get_intake_store().upsert_started(user_id)
        case_id = _ensure_case_for_intake(
            user_id=user_id, chat_id=chat_id, intake=intake, store=store
        )
        cabinet_url = cabinet_url_for_case(case_id)
        reply = (
            "Документы присылайте прямо в этот чат (PDF или фото). "
            "Вопросы по делу пишите здесь."
        )
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=reply,
            attachments=upload_blocked_keyboard(cabinet_url=cabinet_url),
        )
        return MaxHandleResult(ok=True, action="cabinet_links", case_id=case_id, reply=reply)

    from sfrfr.integrations.max.checklist_offer import memo_screen_keyboard
    from sfrfr.services.lead_magnet_checklist import (
        build_memo_screen_message,
        is_lead_magnet_request,
    )

    if is_lead_magnet_request(text):
        if intake is None:
            intake = get_intake_store().upsert_started(user_id)
        reply = build_memo_screen_message(name=display_name)
        lm_case_id = _chat_case_id(
            user_id,
            preferred=(intake.case_id if intake else None)
            or (record.case_id if record else None),
        )
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=reply,
            attachments=memo_screen_keyboard(),
            case_id=lm_case_id,
        )
        return MaxHandleResult(
            ok=True, action="lead_magnet_checklist", case_id=lm_case_id, reply=reply
        )

    if (
        lower.startswith("/docs")
        or lower.startswith("/documents")
        or lower in {"документы", "что прислать"}
    ):
        if intake is None:
            intake = get_intake_store().upsert_started(user_id)
        reply = DOCS_INFO_TEXT
        docs_case_id = _chat_case_id(
            user_id,
            preferred=(intake.case_id if intake else None)
            or (record.case_id if record else None),
        )
        cabinet_url = (
            cabinet_url_for_case(docs_case_id)
            if docs_case_id
            else get_settings().cabinet_public_url
        )
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=reply,
            attachments=docs_info_keyboard(cabinet_url=cabinet_url),
        )
        return MaxHandleResult(
            ok=True, action="docs_request", case_id=docs_case_id, reply=reply
        )

    max_files, failed_attach_specs = _collect_max_files(update)
    if record is None and not max_files:
        # Уже был /start, но дело ещё не создано — не гоняем полный welcome снова.
        # Произвольный текст → intake из фразы / ТЗ-26 LLM.
        if text and intake is not None:
            return _handle_client_free_text(
                bot,
                user_id=user_id,
                chat_id=chat_id,
                store=store,
                text=text,
                intake=intake,
                case_id=None,
            )
        return _reply_need_start(
            bot, user_id=user_id, chat_id=chat_id, welcome_text=welcome_text
        )

    if record is not None and lower.startswith("/draft"):
        reply = _draft_preview(record)
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(
            ok=bool(record.ctx.draft),
            action="draft",
            case_id=record.case_id,
            reply=reply,
        )

    if record is not None and lower.startswith("/status"):
        reply = (
            f"{status_label_ru(record.ctx.status)}. "
            f"Документов: {len(record.ctx.document_paths)}. "
            "Дальше: /documents или /cabinet."
        )
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=True, action="status", case_id=record.case_id, reply=reply)

    if record is not None and lower.startswith("/run"):
        if not record.ctx.document_paths and not record.ctx.ocr_texts:
            reply = "Пришлите документы прямо в этот чат."
            _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
            return MaxHandleResult(
                ok=False,
                action="run_blocked",
                case_id=record.case_id,
                reply=reply,
            )
        updated = store.run_until(record.case_id, stop_at=CaseStatus.HUMAN_REVIEW)
        draft_note = " Откройте /draft." if updated.ctx.draft else ""
        reply = f"Готово: {status_label_ru(updated.ctx.status)}.{draft_note}"
        _reply(bot, user_id=user_id, chat_id=chat_id, text=reply)
        return MaxHandleResult(ok=True, action="run", case_id=record.case_id, reply=reply)

    receipt_handled = _try_max_payment_receipt(
        bot, user_id=user_id, chat_id=chat_id, files=max_files
    )
    if receipt_handled is not None:
        return receipt_handled

    # Канал чат-бот MAX: документы принимаем сюда (кабинет — удобная альтернатива).
    if max_files:
        from sfrfr.integrations.max import document_background
        from sfrfr.integrations.max.intake import documents_upload_keyboard
        from sfrfr.services.case_chat_delivery import documents_cabinet_url

        record_case_id = str(record.case_id) if record is not None else None
        upload_case_id = _chat_case_id(
            user_id,
            preferred=record_case_id or (intake.case_id if intake else None),
        )
        caption = " ".join(str(text or "").split()).strip()
        if caption and upload_case_id:
            _try_persist_contact_from_text(
                user_id=user_id, case_id=upload_case_id, text=caption
            )
        names: list[str] = []
        ingested: list[tuple[str, str, bytes]] = []
        if upload_case_id:
            for name, data in max_files:
                doc_id = _ingest_max_file(
                    case_id=upload_case_id,
                    filename=name,
                    data=data,
                    store=store,
                    record=record,
                )
                if doc_id:
                    names.append(name)
                    ingested.append((doc_id, name, data))
        if names:
            if failed_attach_specs:
                _enqueue_failed_attachment_specs(
                    user_id=user_id,
                    chat_id=chat_id,
                    case_id=upload_case_id,
                    update=update,
                    failed_specs=failed_attach_specs,
                    bot=bot,
                )
            _notify_staff_chat_docs(
                user_id=user_id, case_id=upload_case_id, filenames=names
            )
            intake_rec = intake or get_intake_store().get_active(user_id)
            if intake_rec is None:
                intake_rec = get_intake_store().upsert_started(user_id)
            try:
                _answers = dict(intake_rec.q_answers or {})
                _answers["_docs_seen"] = "1"
                intake_rec.q_answers = _answers
                get_intake_store().save(intake_rec)
            except Exception as exc:  # noqa: BLE001
                logger.debug("docs_seen mark skipped: %s", exc)
            # Фон: тип/журнал; settle — одно итоговое после паузы.
            for doc_id, name, data in ingested:
                try:
                    document_background.schedule_document_background(
                        case_id=upload_case_id, document_id=doc_id, filename=name, data=data
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("doc background schedule skipped: %s", exc)
            try:
                document_background.schedule_settle_notify(
                    user_id=str(user_id), case_id=upload_case_id
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("settle notify schedule skipped: %s", exc)
            # Пачка файлов → один спокойный ответ, без howto и без «пришлите следующий».
            _will_ack = document_background.claim_processing_ack(
                str(user_id), case_id=upload_case_id
            )
            if _will_ack:
                reply = document_background.processing_ack_text(count=len(names))
                _reply(
                    bot,
                    user_id=user_id,
                    chat_id=chat_id,
                    text=reply,
                    attachments=None,
                    case_id=upload_case_id,
                    logical=False,
                )
                # Файл посреди анкеты: не теряем шаг, продолжаем незавершённый вопрос.
                _resume_questionnaire_after_upload(
                    bot, user_id=user_id, chat_id=chat_id, case_id=upload_case_id
                )
                return MaxHandleResult(
                    ok=True,
                    action="upload",
                    case_id=upload_case_id or record_case_id,
                    reply=reply,
                )
            _resume_questionnaire_after_upload(
                bot, user_id=user_id, chat_id=chat_id, case_id=upload_case_id
            )
            return MaxHandleResult(
                ok=True,
                action="upload_quiet",
                case_id=upload_case_id or record_case_id,
                reply="",
            )
        docs_url = documents_cabinet_url(upload_case_id)
        reply = UPLOAD_BLOCKED_TEXT
        _append_client_case_message(
            case_id=upload_case_id,
            max_user_id=user_id,
            text="[Вложение не принято: не удалось сохранить файл]",
            external_message_id=_max_message_id(update),
        )
        _reply(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            text=reply,
            attachments=documents_upload_keyboard(cabinet_url=docs_url),
            case_id=upload_case_id,
        )
        return MaxHandleResult(
            ok=False,
            action="upload_rejected",
            case_id=upload_case_id or record_case_id,
            reply=reply,
        )

    if record is None:
        return _reply_need_start(
            bot, user_id=user_id, chat_id=chat_id, welcome_text=welcome_text
        )

    # Свободный текст: DeepSeek (Yandex AI Studio) + кнопки шага / fallback nudge (ТЗ-26).
    if text:
        if intake is None:
            get_intake_store().upsert_started(user_id)
            intake = get_intake_store().get_active(user_id)
        case_for_log = _chat_case_id(
            user_id,
            preferred=(intake.case_id if intake else None)
            or (record.case_id if record else None),
        )
        _try_persist_contact_from_text(
            user_id=user_id, case_id=case_for_log, text=text
        )
        stored = _append_client_case_message(
            case_id=case_for_log,
            max_user_id=user_id,
            text=text,
            external_message_id=_max_message_id(update),
        )
        if case_for_log and len(str(case_for_log)) >= 32:
            try:
                from sfrfr.db.case_repository import CaseRepository
                from sfrfr.services.case_chat_bot import try_immediate_rule_reply

                case_row = CaseRepository().get_case_row(str(case_for_log))
                if case_row:
                    immediate = try_immediate_rule_reply(
                        case=case_row,
                        user_text=text,
                        reply_to_message_id=str((stored or {}).get("id") or "") or None,
                        channel="max",
                    )
                    if immediate:
                        reply = str(immediate.get("body") or "").strip()
                        if reply:
                            _reply(
                                bot,
                                user_id=user_id,
                                chat_id=chat_id,
                                text=reply,
                                case_id=case_for_log,
                            )
                            return MaxHandleResult(
                                ok=True,
                                action="bot_rule_reply",
                                case_id=record.case_id,
                                reply=reply,
                            )
                    # Не enqueue bot_reply: в MAX нужен синхронный ТЗ-26 ответ
                    # с кнопками воронки. Очередь LLM — для веб-кабинета (portal).
            except Exception as exc:  # noqa: BLE001
                logger.warning("max bot_rule_reply skipped: %s", exc)
        return _handle_client_free_text(
            bot,
            user_id=user_id,
            chat_id=chat_id,
            store=store,
            text=text,
            intake=intake,
            case_id=case_for_log,
            exclude_message_id=str((stored or {}).get("id") or "") or None,
        )

    # Нет байтов: медиа без url / ошибка скачивания — не «получили».
    return _handle_attachments_without_bytes(
        bot,
        update=update,
        user_id=user_id,
        chat_id=chat_id,
        case_id=str(record.case_id) if record is not None else None,
        failed_specs=failed_attach_specs,
    )
