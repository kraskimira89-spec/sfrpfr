"""Контакт клиента из текста MAX (сообщение, подпись к файлу, OCR)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sfrfr.integrations.max.intake import parse_callback_contact
from sfrfr.services.client_fio_from_text import (
    extract_fio_from_text,
    should_replace_client_fio,
)
from sfrfr.utils.person_name import parse_person_name

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ContactExtract:
    full_name: str | None
    phone: str | None


def contact_from_text(text: str | None) -> ContactExtract:
    """Телефон и имя из свободной строки (reuse parse_callback_contact + ФИО)."""
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return ContactExtract(full_name=None, phone=None)
    name, phone = parse_callback_contact(raw)
    fio = extract_fio_from_text(raw, source="client_text")
    if fio is not None and fio.display:
        if not name or (fio.patronymic and not parse_person_name(name or "").patronymic):
            name = fio.display
    elif name and len(name) > 80:
        name = name[:80].strip() or None
    return ContactExtract(full_name=name, phone=phone)


def _client_consented(*, row: dict[str, Any], case_id: str | None) -> bool:
    from sfrfr.services.client_pdn_consent import client_has_pdn_consent

    if client_has_pdn_consent(row):
        return True
    cid = str(case_id or "").strip()
    if len(cid) < 32:
        return False
    try:
        from sfrfr.db.case_repository import CaseRepository

        return bool(CaseRepository().has_consent(cid))
    except Exception:  # noqa: BLE001
        return False


def maybe_persist_max_contact(
    *,
    max_user_id: str,
    case_id: str | None,
    text: str | None,
) -> dict[str, Any]:
    """Записать телефон/имя в clients (только пустые поля / по правилам ФИО)."""
    extracted = contact_from_text(text)
    if not extracted.phone and not extracted.full_name:
        return {"ok": True, "reason": "empty"}

    try:
        from sfrfr.db.client_channels import ClientChannelRepository
        from sfrfr.db.session import get_supabase_client
        from sfrfr.integrations.max.ops_client_label import should_store_max_display_name
    except Exception as exc:  # noqa: BLE001
        logger.debug("contact persist import skipped: %s", type(exc).__name__)
        return {"ok": False, "reason": "no_db"}

    repo = ClientChannelRepository()
    row = repo.ensure_for_max_user(str(max_user_id))
    if not _client_consented(row=row, case_id=case_id):
        return {"ok": True, "reason": "no_consent"}

    client_id = str(row.get("id") or "").strip()
    if not client_id:
        return {"ok": False, "reason": "no_client"}

    patch: dict[str, Any] = {}
    phone_applied = False
    name_applied = False

    if extracted.phone and not str(row.get("phone") or "").strip():
        patch["phone"] = extracted.phone
        phone_applied = True

    if extracted.full_name:
        parsed = parse_person_name(extracted.full_name)
        if parsed.is_usable and parsed.display and should_replace_client_fio(
            row.get("full_name"), parsed
        ):
            patch["full_name"] = parsed.display
            if parsed.surname:
                patch["last_name"] = parsed.surname
            if parsed.given:
                patch["first_name"] = parsed.given
            if parsed.patronymic:
                patch["middle_name"] = parsed.patronymic
            name_applied = True
        elif should_store_max_display_name(row.get("full_name"), extracted.full_name):
            patch["full_name"] = extracted.full_name.strip()
            name_applied = True

    if not patch:
        return {"ok": True, "reason": "nothing_to_update"}

    try:
        get_supabase_client().table("clients").update(patch).eq("id", client_id).execute()
    except Exception as exc:  # noqa: BLE001
        logger.warning("max contact persist failed: %s", type(exc).__name__)
        return {"ok": False, "reason": "update_failed"}

    cid = str(case_id or "").strip()
    if len(cid) >= 32:
        try:
            from sfrfr.integrations.max.case_chat_log import append_case_chat_message

            bits: list[str] = []
            if phone_applied:
                bits.append("телефон")
            if name_applied:
                bits.append("имя")
            append_case_chat_message(
                case_id=cid,
                author_kind="system",
                body=f"Контакт из чата MAX сохранён в карточке ({', '.join(bits)}).",
                channel_origin="max",
            )
        except Exception:  # noqa: BLE001
            logger.debug("contact case_chat skipped", exc_info=True)

    return {"ok": True, "phone_applied": phone_applied, "name_applied": name_applied}


def maybe_persist_contact_from_case_document(
    *,
    case_id: str,
    text: str | None,
) -> dict[str, Any]:
    """Телефон из OCR документа → clients (если есть max_user_id у дела)."""
    cid = str(case_id or "").strip()
    if len(cid) < 32:
        return {"ok": True, "reason": "no_case"}
    try:
        from sfrfr.db.case_repository import CaseRepository

        case = CaseRepository().get_case_row(cid)
    except Exception:  # noqa: BLE001
        return {"ok": False, "reason": "case_load_failed"}
    if not case:
        return {"ok": True, "reason": "no_case"}
    client_id = str(case.get("client_id") or "").strip()
    if not client_id:
        return {"ok": True, "reason": "no_client"}
    try:
        from sfrfr.db.session import get_supabase_client

        resp = (
            get_supabase_client()
            .table("clients")
            .select("max_user_id")
            .eq("id", client_id)
            .limit(1)
            .execute()
        )
        rows = list(resp.data or [])
        max_uid = str((rows[0] if rows else {}).get("max_user_id") or "").strip()
    except Exception:  # noqa: BLE001
        return {"ok": False, "reason": "client_load_failed"}
    if not max_uid:
        return {"ok": True, "reason": "no_max_user"}
    return maybe_persist_max_contact(max_user_id=max_uid, case_id=cid, text=text)