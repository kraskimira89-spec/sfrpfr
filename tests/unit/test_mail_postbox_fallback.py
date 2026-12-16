"""При ошибке Postbox send_mail падает на Workspace SMTP, а не рвёт OTP."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from sfrfr.core.config import get_settings


@pytest.fixture(autouse=True)
def _clear_settings() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_send_mail_falls_back_to_smtp_when_postbox_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("YANDEX_POSTBOX_ENABLED", "1")
    monkeypatch.setenv("YANDEX_POSTBOX_FROM_EMAIL", "noreply@example.ru")
    monkeypatch.setenv("YANDEX_POSTBOX_ACCESS_KEY_ID", "k")
    monkeypatch.setenv("YANDEX_POSTBOX_SECRET_ACCESS_KEY", "s")
    monkeypatch.setenv("YANDEX_MAIL_ENABLED", "1")
    monkeypatch.setenv("YANDEX_WORKSPACE_EMAIL", "noreply@example.ru")
    monkeypatch.setenv("YANDEX_OAUTH_ACCESS_TOKEN", "tok")
    get_settings.cache_clear()

    from sfrfr.integrations.yandex_workspace import mail as mail_mod

    monkeypatch.setattr(
        "sfrfr.integrations.yandex_postbox.send_email_postbox",
        lambda **_kw: {
            "ok": False,
            "error": "postbox_http_error",
            "status_code": 403,
        },
    )
    smtp_calls: list[dict[str, Any]] = []

    def _fake_smtp(**kwargs: Any) -> dict[str, Any]:
        smtp_calls.append(kwargs)
        return {
            "ok": True,
            "to": kwargs.get("to"),
            "provider": "yandex_smtp",
            "template": "custom",
            "subject": "x",
            "message_id": "mid",
        }

    monkeypatch.setattr(mail_mod, "_send_via_smtp", _fake_smtp)

    result = mail_mod.send_mail(
        to="staff@example.ru",
        template="custom",
        body="code",
        track_links=False,
    )
    assert result["ok"] is True
    assert result["provider"] == "yandex_smtp"
    assert len(smtp_calls) == 1


def test_send_mail_keeps_postbox_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YANDEX_POSTBOX_ENABLED", "1")
    monkeypatch.setenv("YANDEX_POSTBOX_FROM_EMAIL", "noreply@example.ru")
    monkeypatch.setenv("YANDEX_POSTBOX_ACCESS_KEY_ID", "k")
    monkeypatch.setenv("YANDEX_POSTBOX_SECRET_ACCESS_KEY", "s")
    get_settings.cache_clear()

    from sfrfr.integrations.yandex_workspace import mail as mail_mod

    monkeypatch.setattr(
        "sfrfr.integrations.yandex_postbox.send_email_postbox",
        lambda **_kw: {"ok": True, "provider": "yandex_postbox", "message_id": "pb1"},
    )
    called = {"smtp": False}

    def _smtp_should_not_run(**_kw: Any) -> dict[str, Any]:
        called["smtp"] = True
        return {"ok": True}

    monkeypatch.setattr(mail_mod, "_send_via_smtp", _smtp_should_not_run)

    result = mail_mod.send_mail(to="a@b.ru", template="custom", body="x")
    assert result["ok"] is True
    assert result["provider"] == "yandex_postbox"
    assert called["smtp"] is False
