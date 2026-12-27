"""Подпись к файлу в MAX: контакт до сохранения вложения."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from test_max_intake import _setup


def test_upload_with_caption_triggers_contact_persist(
    tmp_path: Path, monkeypatch
) -> None:
    from sfrfr.integrations.max.handler import handle_max_update

    bot = _setup(tmp_path, monkeypatch)
    monkeypatch.setenv("MAX_BOT_OWNED_ENABLED", "1")
    from sfrfr.core.config import get_settings

    get_settings.cache_clear()
    persisted: list[dict] = []

    monkeypatch.setattr(
        "sfrfr.integrations.max.handler._try_persist_contact_from_text",
        lambda **kw: persisted.append(kw),
    )
    monkeypatch.setattr(
        "sfrfr.integrations.max.handler._client_has_pdn_consent",
        lambda _uid: True,
    )
    monkeypatch.setattr(
        "sfrfr.integrations.max.handler._ensure_case_for_intake",
        lambda **_k: "12345678-1234-1234-1234-123456789012",
    )
    monkeypatch.setattr(
        "sfrfr.integrations.max.handler._chat_case_id",
        lambda *_a, **_k: "12345678-1234-1234-1234-123456789012",
    )
    monkeypatch.setattr(
        "sfrfr.integrations.max.handler._ingest_max_file",
        lambda **_k: "doc-1",
    )
    with patch(
        "sfrfr.integrations.max.handler._collect_max_files",
        return_value=([("ils.pdf", b"%PDF-1.4")], []),
    ):
        with patch(
            "sfrfr.integrations.max.document_background.claim_processing_ack",
            return_value=False,
        ):
            handle_max_update(
                {
                    "message": {
                        "sender": {"user_id": 901},
                        "recipient": {"chat_id": 1, "chat_type": "dialog"},
                        "body": {"text": "Иван +7 909 195-04-08"},
                    }
                },
                bot=bot,
            )
    assert persisted
    assert "909" in str(persisted[0].get("text") or "")
    get_settings.cache_clear()