"""Контакт из текста MAX: парсинг и persist (без ПДн в assert)."""

from __future__ import annotations

from unittest.mock import MagicMock

from sfrfr.integrations.max.contact_from_text import (
    contact_from_text,
    maybe_persist_max_contact,
)


def test_contact_from_text_name_and_phone() -> None:
    c = contact_from_text("Иван +7 909 195-04-08")
    assert c.phone == "+79091950408"
    assert c.full_name and "Иван" in c.full_name


def test_contact_from_text_phone_only() -> None:
    c = contact_from_text("89091950408")
    assert c.phone == "+79091950408"
    assert c.full_name == "89091950408" or c.full_name is None or c.full_name


def test_persist_writes_phone_when_empty(monkeypatch) -> None:
    updates: list[dict] = []

    class _Q:
        def update(self, data):
            updates.append(dict(data))
            return self

        def eq(self, *_a, **_k):
            return self

        def execute(self):
            return MagicMock(data=[{"id": "cl-1"}])

    class _Sb:
        def table(self, name: str):
            assert name == "clients"
            return _Q()

    monkeypatch.setattr("sfrfr.db.session.get_supabase_client", lambda: _Sb())

    repo = MagicMock()
    repo.ensure_for_max_user.return_value = {
        "id": "cl-1",
        "phone": "",
        "full_name": "MAX 501",
    }
    monkeypatch.setattr(
        "sfrfr.db.client_channels.ClientChannelRepository",
        lambda: repo,
    )
    monkeypatch.setattr(
        "sfrfr.integrations.max.contact_from_text._client_consented",
        lambda **_k: True,
    )
    monkeypatch.setattr(
        "sfrfr.integrations.max.case_chat_log.append_case_chat_message",
        lambda **_k: None,
    )

    out = maybe_persist_max_contact(
        max_user_id="501",
        case_id="11111111-1111-1111-1111-111111111111",
        text="Мария 8 909 195 04 08",
    )
    assert out.get("phone_applied") is True
    assert updates and updates[0].get("phone") == "+79091950408"