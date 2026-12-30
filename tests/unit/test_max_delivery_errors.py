"""Классификация ошибок доставки staff → MAX."""

from __future__ import annotations

from sfrfr.services.max_delivery_errors import classify_max_delivery_error


def test_forbidden_403() -> None:
    out = classify_max_delivery_error(
        "Client error '403 Forbidden' for url 'https://platform-api2.max.ru/messages?user_id=1'"
    )
    assert out["code"] == "max_send_forbidden"
    assert "403" in out["detail"]


def test_unauthorized_401() -> None:
    out = classify_max_delivery_error("Client error '401 Unauthorized'")
    assert out["code"] == "max_send_unauthorized"


def test_no_token_hint() -> None:
    out = classify_max_delivery_error("no MAX_BOT_TOKEN")
    assert out["code"] == "max_send_no_token"