"""Лента переписки MAX ↔ дело: буфер до создания case + запись в case_messages."""

from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sfrfr.core.config import get_settings
from sfrfr.integrations.max.intake import (
    BACK_LABEL,
    CALL_OPERATOR_LABEL,
    CALLBACK_REQUEST_LABEL,
    DOCS_ARTICLE_LABEL,
    DOCS_BASE_LABEL,
    DOCS_GOS_LABEL,
    DOCS_INFO_LABEL,
    DOCS_MISSING_LABEL,
    DOCS_SPECIAL_LABEL,
    DOCS_STAZH_LABEL,
    EMP_CONTINUE_LABEL,
    ILS_GOT_LABEL,
    ILS_MFC_LABEL,
    OPEN_CABINET_LABEL,
    OPEN_GOSUSLUGI_LABEL,
    RESTART_LABEL,
)

logger = logging.getLogger(__name__)

_MAX_PENDING_PER_USER = 250
_lock = threading.RLock()
_pending: dict[str, list[dict[str, str]]] = {}
_loaded = False

# Подписи кнопок сценария (payload → текст для ленты дела).
CALLBACK_LABELS: dict[str, str] = {
    "intake:whom:self": "За себя",
    "intake:whom:relative": "Помогаю близкому",
    "intake:operator": CALLBACK_REQUEST_LABEL,
    "intake:callback": CALLBACK_REQUEST_LABEL,
    "intake:goal:operator": CALL_OPERATOR_LABEL,
    "intake:agree_plan": "Согласовать план со специалистом",
    "intake:pension:before": "До пенсии",
    "intake:pension:assigned": "Пенсия назначена",
    "intake:problem:ils_stazh": "ИЛС и стаж",
    "intake:problem:north": "Северный или льготный",
    "intake:problem:documents": "Документы",
    "intake:problem:sfr_refusal": "Отказ СФР",
    "intake:ils:yes": "Есть выписка ИЛС",
    "intake:ils:need": "Нужно получить выписку ИЛС",
    "intake:ils:no": "Нет выписки ИЛС",
    "intake:ils:unknown": "Не знаю, как получить ИЛС",
    "intake:ils_guide:done": ILS_GOT_LABEL,
    "intake:ils_guide:mfc": ILS_MFC_LABEL,
    "intake:emp:yes": "Документы о работе есть",
    "intake:emp:partial": "Часть документов о работе",
    "intake:emp:no": "Документов о работе нет",
    "intake:emp_guide:done": EMP_CONTINUE_LABEL,
    "intake:device:max": "С телефона",
    "intake:device:web": "С компьютера",
    "intake:device:help": "Нужна помощь с устройством",
    "intake:docs_info": DOCS_INFO_LABEL,
    "intake:docs:base": DOCS_BASE_LABEL,
    "intake:docs:stazh": DOCS_STAZH_LABEL,
    "intake:docs:special": DOCS_SPECIAL_LABEL,
    "intake:docs:gosuslugi": DOCS_GOS_LABEL,
    "intake:docs:missing": DOCS_MISSING_LABEL,
    "intake:docs:ils_howto": "Как получить ИЛС",
    "intake:restart": RESTART_LABEL,
    "intake:back": BACK_LABEL,
    "offer:appeals": "Составьте обращения",
    "offer:docs": "Готов к шагу 2",
    "offer:docs_skip": "Сам по плану",
    "offer:support": "Сопровождение 8000",
    "funnel:agree_plan": "Согласовать план со специалистом",
    "start_dialog": "Начать",
    "pdn_consent:no": "Не согласен на обработку ПДн",
    "get_login_code": "Получить код входа",
    "marketing_consent:yes": "Согласен на рассылку в MAX",
    "marketing_consent:no": "Отказ от рассылки в MAX",
    "marketing_consent:unsub": "Отписаться от рассылки",
    "review:start": "Сформулировать отзыв",
    "review:cancel": "Отмена отзыва",
    "max:doc:type:ils": "ИЛС",
    "max:doc:type:workbook": "Трудовая",
    "max:doc:type:spravka": "Справка",
    "max:doc:type:other": "Другое",
    "max:doc:confirm:yes": "Да, правильно (тип документа)",
    "max:doc:confirm:no": "Нет, другой документ",
    "max:doc:done": "Это все документы",
    "diag:detail_yes": "Да, подробный разбор",
    "diag:detail_no": "Пока нет",
    # Меню после создания дела (кнопки под приветствием бота).
    "menu:upload": "Загрузить документы",
    "menu:memo": "Памятка и чек-лист",
    "menu:docs": "Какие документы нужны",
    "menu:status": "Статус моего дела",
    "menu:operator": CALLBACK_REQUEST_LABEL,
    # Чек-лист «Как самому проверить стаж».
    "lm:send": "Получить на почту",
    "lm:have": "Памятка уже есть",
    "lm:cancel": "Чек-лист не нужен",
    "lm:use_known": "Отправить чек-лист на известный e-mail",
    "lm:change_email": "Изменить e-mail для чек-листа",
    "lm:fmt:pdf": "Чек-лист в PDF",
    "lm:fmt:docx": "Чек-лист в Word",
    # После анкеты: диагностика / чек-лист.
    "diag:yes": "Оформить диагностику 3 000 ₽",
    "diag:checklist": "Только памятка, без оплаты",
    "q:skip:email": "Пропустить e-mail",
    "q:skip:middle_name": "Пропустить отчество",
    "q:skip:problem": "Пропустить описание проблемы",
}


def _pending_path() -> Path:
    root = Path(get_settings().storage_local_path).resolve().parent
    return root / "max_chat_pending.json"


def _load_pending() -> None:
    global _loaded, _pending
    with _lock:
        if _loaded:
            return
        _loaded = True
        path = _pending_path()
        if not path.exists():
            _pending = {}
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8") or "{}")
            rows = raw.get("rows") or {}
            out: dict[str, list[dict[str, str]]] = {}
            for mid, items in rows.items():
                if not isinstance(items, list):
                    continue
                cleaned: list[dict[str, str]] = []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    body = str(item.get("body") or "").strip()
                    kind = str(item.get("author_kind") or "client").strip()
                    if not body:
                        continue
                    cleaned.append(
                        {
                            "author_kind": kind,
                            "body": body[:4000],
                            "created_at": str(
                                item.get("created_at") or datetime.now(UTC).isoformat()
                            ),
                            "channel_origin": str(item.get("channel_origin") or "max"),
                            **(
                                {"external_message_id": str(item["external_message_id"]).strip()}
                                if str(item.get("external_message_id") or "").strip()
                                else {}
                            ),
                        }
                    )
                if cleaned:
                    out[str(mid)] = cleaned[-_MAX_PENDING_PER_USER:]
            _pending = out
        except Exception as exc:  # noqa: BLE001
            logger.warning("max_chat_pending load failed: %s", exc)
            _pending = {}


def _save_pending() -> None:
    path = _pending_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"rows": _pending}
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        logger.warning("max_chat_pending save failed: %s", exc)


def label_for_callback(payload: str) -> str:
    """Человекочитаемая подпись нажатой кнопки."""
    raw = (payload or "").strip()
    if not raw:
        return "кнопка"
    if raw in CALLBACK_LABELS:
        return CALLBACK_LABELS[raw]
    if raw.startswith("llmsoft:"):
        parts = raw.split(":", 2)
        soft = parts[2].strip() if len(parts) > 2 else ""
        return soft or "вариант ответа"
    if raw.startswith("max:doc:type:"):
        return CALLBACK_LABELS.get(raw, "Тип документа")
    if raw.startswith("svy:"):
        return "Ответ в опросе понятности"
    if raw.startswith("review:a:"):
        return "Ответ в опросе отзыва"
    if raw.startswith("review:"):
        return CALLBACK_LABELS.get(raw, "Отзыв")
    if raw.startswith("marketing_consent:"):
        return CALLBACK_LABELS.get(raw, "Согласие на рассылку")
    if raw.startswith("funnel:"):
        return CALLBACK_LABELS.get(raw, "Шаг воронки")
    if raw.startswith("offer:"):
        return CALLBACK_LABELS.get(raw, "Предложение тарифа")
    if raw.startswith("menu:"):
        return CALLBACK_LABELS.get(raw, "Кнопка меню дела")
    if raw.startswith("lm:"):
        return CALLBACK_LABELS.get(raw, "Чек-лист")
    if raw.startswith("diag:"):
        return CALLBACK_LABELS.get(raw, "Выбор после анкеты")
    if raw.startswith("intake:"):
        return CALLBACK_LABELS.get(raw, "Шаг в диалоге с ботом")
    if raw.startswith("q:exp:"):
        return "Ответ про стаж (анкета)"
    if raw.startswith("q:skip:"):
        return CALLBACK_LABELS.get(raw, "Пропуск шага анкеты")
    if raw.startswith("confirm_web_login"):
        return "Подтверждение входа на сайт"
    # Не отдаём сырой payload в ленту — без технических путей вроде max:foo:bar.
    if ":" in raw or "_" in raw:
        return "кнопка в чате"
    return raw


def format_button_press(payload: str) -> str:
    """Событие для ленты дела: понятно сотруднику, без сырого payload."""
    raw = (payload or "").strip()
    if raw == "pdn_consent:no":
        return "Клиент нажал «Не согласен» — отказ от согласия на обработку ПДн"
    if raw == "start_dialog":
        return "Клиент нажал «Начать» — согласие на обработку ПДн"
    if raw == "marketing_consent:yes":
        return "Клиент согласился на информационную рассылку в MAX"
    if raw == "marketing_consent:no":
        return "Клиент отказался от информационной рассылки в MAX"
    if raw == "marketing_consent:unsub":
        return "Клиент отписался от информационной рассылки в MAX"
    if raw == "get_login_code":
        return "Клиент запросил код входа в кабинет"
    if raw.startswith("confirm_web_login"):
        return "Клиент подтвердил вход на сайт из MAX"
    if raw == "diag:detail_yes":
        return "Клиент нажал «Да, подробный разбор»"
    if raw == "diag:detail_no":
        return "Клиент нажал «Пока нет»"
    if raw == "max:doc:done":
        return "Клиент нажал «Это все документы»"
    if raw == "max:doc:confirm:yes":
        return "Клиент подтвердил тип документа кнопкой «Да»"
    if raw == "max:doc:confirm:no":
        return "Клиент не подтвердил тип документа кнопкой «Нет»"
    if raw.startswith("max:doc:type:"):
        label = label_for_callback(raw)
        return f"Клиент указал тип документа: {label}"
    label = label_for_callback(payload)
    if label == "кнопка в чате":
        return "Клиент нажал кнопку в чате"
    return f"Нажал кнопку: {label}"


def keyboard_button_labels(attachments: list[dict[str, Any]] | None) -> list[str]:
    labels: list[str] = []
    for att in attachments or []:
        if not isinstance(att, dict):
            continue
        payload = att.get("payload") if isinstance(att.get("payload"), dict) else att
        rows = payload.get("buttons") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, list):
                continue
            for btn in row:
                if not isinstance(btn, dict):
                    continue
                text = str(btn.get("text") or "").strip()
                if text:
                    labels.append(text)
                elif btn.get("type") == "link" and btn.get("url"):
                    labels.append(str(btn.get("text") or OPEN_GOSUSLUGI_LABEL))
    # link-кнопки кабинета тоже полезны в ленте
    extra = []
    for label in labels:
        if label in {OPEN_CABINET_LABEL, DOCS_ARTICLE_LABEL}:
            extra.append(label)
    return [x for x in labels if x]


def format_document_event(
    *,
    filename: str,
    doc_type: str | None = None,
    document_id: str | None = None,
    note: str | None = None,
) -> str:
    """Строка журнала. ``doc_id=<uuid>`` всегда в конце — UI парсит по нему signed-url."""
    name = (filename or "файл").strip() or "файл"
    raw_type = (doc_type or "").strip()
    if not raw_type:
        body = f"[Документ] {name}"
    else:
        from sfrfr.integrations.max.document_type_flow import journal_type_label

        body = f"[Документ] {name} · {journal_type_label(raw_type)}"
    extra = (note or "").strip()
    if extra:
        body = f"{body} {extra}"
    did = str(document_id or "").strip()
    if did:
        body = f"{body} · doc_id={did}"
    return body


def _insert_case_message(
    *,
    case_id: str,
    author_kind: str,
    body: str,
    created_at: str | None = None,
    channel_origin: str = "bot",
    external_message_id: str | None = None,
    client_message_id: str | None = None,
    reply_to_message_id: str | None = None,
) -> dict[str, Any] | None:
    from sfrfr.db.case_messages_write import insert_case_message

    row: dict[str, Any] = {
        "case_id": case_id,
        "author_kind": author_kind,
        "author_user_id": None,
        "body": body[:4000],
        "channel_origin": channel_origin,
    }
    if created_at:
        row["created_at"] = created_at
    ext = (external_message_id or "").strip()
    if ext:
        row["external_message_id"] = ext
    cmid = (client_message_id or "").strip()
    if cmid:
        row["client_message_id"] = cmid
    reply_to = (reply_to_message_id or "").strip()
    if reply_to:
        row["reply_to_message_id"] = reply_to
    return insert_case_message(row)


def _buffer(
    *,
    max_user_id: str,
    author_kind: str,
    body: str,
    channel_origin: str,
    external_message_id: str | None = None,
) -> None:
    _load_pending()
    mid = str(max_user_id).strip()
    text = body.strip()
    ext = str(external_message_id or "").strip()
    if not mid or not text:
        return
    with _lock:
        bucket = _pending.setdefault(mid, [])
        if ext and any(item.get("external_message_id") == ext for item in bucket):
            return
        item = {
            "author_kind": author_kind,
            "body": text[:4000],
            "created_at": datetime.now(UTC).isoformat(),
            "channel_origin": channel_origin,
        }
        if ext:
            item["external_message_id"] = ext
        bucket.append(item)
        _pending[mid] = bucket[-_MAX_PENDING_PER_USER:]
        _save_pending()


def append_case_chat_message(
    *,
    case_id: str | None,
    max_user_id: str | None = None,
    author_kind: str,
    body: str,
    channel_origin: str = "max",
    external_message_id: str | None = None,
    client_message_id: str | None = None,
    reply_to_message_id: str | None = None,
) -> dict[str, Any] | None:
    """Записать в case_messages или в буфер до появления дела.

    Важно: при ошибке insert (в т.ч. FK — «дела нет в БД») не терять текст —
    складываем в буфер по max_user_id, иначе клиент видит ответ бота в MAX,
    а в кабинете сотрудника реплики нет.
    """
    cid = (case_id or "").strip()
    text = (body or "").strip()
    mid = (max_user_id or "").strip()
    if not text:
        return None
    ext = (external_message_id or "").strip()
    if ext:
        try:
            from sfrfr.services.case_chat_delivery import find_message_by_external_id

            existing = find_message_by_external_id(ext)
            if existing:
                return existing
        except Exception:  # noqa: BLE001
            pass
    reply_to = (reply_to_message_id or "").strip()
    if reply_to and author_kind == "system":
        try:
            from sfrfr.services.case_chat_delivery import find_bot_reply_to_message_id

            existing = find_bot_reply_to_message_id(reply_to)
            if existing:
                return existing
        except Exception:  # noqa: BLE001
            pass
    if cid and len(cid) >= 32:
        try:
            row = _insert_case_message(
                case_id=cid,
                author_kind=author_kind,
                body=text,
                channel_origin=channel_origin,
                external_message_id=ext or None,
                client_message_id=client_message_id,
                reply_to_message_id=reply_to_message_id,
            )
            try:
                from sfrfr.integrations.yandex_workspace.case_mirror import (
                    maybe_export_case_chat_throttled,
                )

                maybe_export_case_chat_throttled(cid)
            except Exception:  # noqa: BLE001
                pass
            return row
        except Exception as exc:  # noqa: BLE001
            # FK 23503 = фантомный case_id: ожидаемо → буфер, без ERROR-шума.
            detail = str(exc)
            is_fk = "23503" in detail or "case_messages_case_id_fkey" in detail
            is_duplicate = (
                "duplicate" in detail.lower()
                or "unique" in detail.lower()
                or "external_message_id" in detail
            )
            if ext and is_duplicate:
                try:
                    return find_message_by_external_id(ext)
                except Exception:  # noqa: BLE001
                    return None
            log_fn = logger.info if is_fk else logger.warning
            log_fn(
                "case_message append failed case=%s: %s; fallback_buffer=%s",
                cid[:8],
                exc,
                bool(mid),
            )
            if mid:
                _buffer(
                    max_user_id=mid,
                    author_kind=author_kind,
                    body=text,
                    channel_origin=channel_origin,
                    external_message_id=ext or None,
                )
            return None
    if mid:
        _buffer(
            max_user_id=mid,
            author_kind=author_kind,
            body=text,
            channel_origin=channel_origin,
            external_message_id=ext or None,
        )
    return None


def append_bot_case_message(
    *,
    case_id: str | None,
    max_user_id: str | None = None,
    text: str,
    attachments: list[dict[str, Any]] | None = None,
    external_message_id: str | None = None,
    channel_origin: str = "max",
    reply_to_message_id: str | None = None,
) -> dict[str, Any] | None:
    body = (text or "").strip()
    if not body:
        return None
    labels = keyboard_button_labels(attachments)
    if labels:
        body = f"{body}\n\n[Кнопки бота: {' · '.join(labels)}]"
    return append_case_chat_message(
        case_id=case_id,
        max_user_id=max_user_id,
        author_kind="system",
        body=body,
        channel_origin=channel_origin,
        external_message_id=external_message_id,
        reply_to_message_id=reply_to_message_id,
    )


def append_client_case_message(
    *,
    case_id: str | None,
    max_user_id: str | None = None,
    text: str,
    external_message_id: str | None = None,
) -> dict[str, Any] | None:
    return append_case_chat_message(
        case_id=case_id,
        max_user_id=max_user_id,
        author_kind="client",
        body=text,
        channel_origin="max",
        external_message_id=external_message_id,
    )


def flush_pending_case_chat(*, max_user_id: str | None, case_id: str | None) -> int:
    """Слить буфер переписки в дело после создания case_id."""
    mid = (max_user_id or "").strip()
    cid = (case_id or "").strip()
    if not mid or not cid or len(cid) < 32:
        return 0
    _load_pending()
    with _lock:
        items = list(_pending.pop(mid, []) or [])
        _save_pending()
    if not items:
        return 0
    written = 0
    leftover: list[dict[str, str]] = []
    for item in items:
        try:
            external_id = str(item.get("external_message_id") or "").strip()
            if external_id:
                from sfrfr.services.case_chat_delivery import find_message_by_external_id

                if find_message_by_external_id(external_id):
                    continue
            _insert_case_message(
                case_id=cid,
                author_kind=str(item.get("author_kind") or "client"),
                body=str(item.get("body") or ""),
                created_at=str(item.get("created_at") or "") or None,
                channel_origin=str(item.get("channel_origin") or "max"),
                external_message_id=external_id or None,
            )
            written += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("flush case_message failed case=%s: %s", cid[:8], exc)
            leftover.append(item)
    if leftover:
        with _lock:
            bucket = _pending.setdefault(mid, [])
            # Не дублировать уже записанное — вернуть только неудавшиеся.
            _pending[mid] = (leftover + bucket)[-_MAX_PENDING_PER_USER:]
            _save_pending()
    return written


def reset_pending_for_tests() -> None:
    """Только для unit-тестов."""
    global _pending, _loaded
    with _lock:
        _pending = {}
        _loaded = True
        path = _pending_path()
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass
