"""Премодерация постов клиентского канала MAX."""

from __future__ import annotations

import uuid
from pathlib import Path

from sfrfr.core.config import get_settings
from sfrfr.integrations.max.channel_drafts import (
    _TRUNC_SUFFIX,
    ChannelDraftStore,
    _truncate_chars,
    _truncate_utf8_bytes,
    edit_payload,
    format_review_message,
    get_draft_store,
    parse_draft_callback,
    publish_payload,
    reset_draft_store,
    review_keyboard,
)
from sfrfr.integrations.max.client import MaxBotClient
from sfrfr.integrations.max.ops_bot import handle_ops_update

_TEST_ROOT = Path("var/test-tmp/max-channel-drafts")


def _draft_path() -> Path:
    _TEST_ROOT.mkdir(parents=True, exist_ok=True)
    return _TEST_ROOT / f"drafts-{uuid.uuid4().hex}.json"


class _SilentOps(MaxBotClient):
    def __init__(self) -> None:
        super().__init__(token="test-ops-token")
        self.sent: list[dict] = []
        self.answers: list[dict] = []

    def send_message(self, **kwargs):  # noqa: ANN003
        self.sent.append(kwargs)
        return {"ok": True, "message": {"url": "https://max.ru/x", "body": {"mid": "m1"}}}

    def answer_callback(self, callback_id: str, **kwargs):  # noqa: ANN003
        self.answers.append({"callback_id": callback_id, **kwargs})
        return {"ok": True}


def test_truncate_chars_respects_limit_when_suffix_would_overflow() -> None:
    long = "x" * 20
    suffix_len = len(_TRUNC_SUFFIX)
    assert len(_truncate_chars(long, 1)) <= 1
    assert _truncate_chars(long, 1) == "x"
    assert len(_truncate_chars(long, suffix_len - 1)) <= suffix_len - 1
    cut = _truncate_chars(long, 10)
    assert len(cut) <= 10
    assert cut.endswith(_TRUNC_SUFFIX)
    assert _truncate_chars("short", 100) == "short"
    assert _truncate_chars("x", 0) == ""


def test_truncate_utf8_bytes_respects_limit_when_suffix_would_overflow() -> None:
    long = "абв" * 50
    reserve = len(_TRUNC_SUFFIX.encode("utf-8"))
    assert len(_truncate_utf8_bytes(long, 1).encode("utf-8")) <= 1
    cut = _truncate_utf8_bytes(long, 80)
    assert len(cut.encode("utf-8")) <= 80
    if len(long.encode("utf-8")) > 80:
        assert cut.endswith(_TRUNC_SUFFIX)
    if reserve >= 8:
        bare = _truncate_utf8_bytes(long, 7)
        assert len(bare.encode("utf-8")) <= 7


def test_review_payload_within_max_limits_for_long_starter_post() -> None:
    """HTTP 400 на VPS: 06-four-checks — clipboard >2048 и превью >3000 байт."""
    import json
    from pathlib import Path

    from sfrfr.integrations.max.channel_drafts import (
        _MAX_CLIPBOARD_PAYLOAD_CHARS,
        _MAX_REVIEW_MESSAGE_BYTES,
        ChannelDraft,
        format_review_message,
        review_keyboard,
    )

    posts = json.loads(
        Path("scripts/assets/max-channel/starter-posts.json").read_text(encoding="utf-8")
    )
    post = next(p for p in posts if p.get("id") == "06-four-checks")
    draft = ChannelDraft(
        id="06-four-checks",
        text=str(post["text"]),
        source_id="06-four-checks",
        cta_kind=str(post.get("cta_kind") or ""),
        cta_label=str(post.get("cta_label") or ""),
    )
    clip = review_keyboard(draft)[0]["payload"]["buttons"][1][0]["payload"]
    review = format_review_message(draft)
    assert len(clip) <= _MAX_CLIPBOARD_PAYLOAD_CHARS
    assert len(review.encode("utf-8")) <= _MAX_REVIEW_MESSAGE_BYTES
    assert post["text"][:80] in clip


def test_parse_and_keyboard() -> None:
    store = ChannelDraftStore(_draft_path())
    draft = store.create(text="Текст поста", source_id="07-no-calc", draft_id="abc123")
    assert publish_payload(draft.id) == "chdraft:pub:abc123"
    assert edit_payload(draft.id) == "chdraft:edit:abc123"
    assert parse_draft_callback("chdraft:pub:abc123") == ("pub", "abc123")
    kb = review_keyboard(draft)
    buttons = kb[0]["payload"]["buttons"]
    assert buttons[0][0]["text"] == "Опубликовать"
    assert buttons[1][0]["type"] == "clipboard"
    assert buttons[2][0]["text"] == "Прислать правку"
    assert "ops-бот" in format_review_message(draft)


def test_edit_wait_replies_in_ops_dm(monkeypatch) -> None:
    path = _draft_path()
    reset_draft_store(path)
    get_draft_store(path).create(text="Старый текст", draft_id="ed1")
    get_draft_store().mark_waiting_edit("ed1", "42")

    monkeypatch.setenv("MAX_OPS_LLM_ENABLED", "0")
    monkeypatch.setenv("MAX_SPECIALISTS_CHANNEL_CHAT_ID", "-77768587291288")
    get_settings.cache_clear()
    bot = _SilentOps()
    # личка: chat_id != канал команды
    update = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 42},
            "body": {"text": "Новый текст поста для канала клиентов, достаточно длинный."},
            "recipient": {"chat_id": 42},
        },
    }
    result = handle_ops_update(update, bot=bot)
    assert result.action == "chdraft_updated"
    assert get_draft_store().get("ed1").text.startswith("Новый текст")
    last = bot.sent[-1]
    assert last.get("user_id") == "42"
    assert last.get("chat_id") is None
    assert "Опубликовать" in str(last.get("attachments"))
    get_settings.cache_clear()


def test_long_paste_in_ops_dm_creates_draft(monkeypatch) -> None:
    path = _draft_path()
    reset_draft_store(path)
    monkeypatch.setenv("MAX_OPS_LLM_ENABLED", "0")
    monkeypatch.setenv("MAX_SPECIALISTS_CHANNEL_CHAT_ID", "-77768587291288")
    get_settings.cache_clear()
    bot = _SilentOps()
    body = (
        "Пенсионерам часто предлагают калькулятор стажа.\n"
        "Мы так не делаем: готовим документы и план, подаёте вы сами."
    )
    update = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 55},
            "body": {"text": body},
            "recipient": {"chat_id": 55},
        },
    }
    result = handle_ops_update(update, bot=bot)
    assert result.action == "chdraft_created"
    last = bot.sent[-1]
    assert last.get("user_id") == "55"
    assert last.get("chat_id") is None
    assert body.split("\n")[0] in last["text"]
    get_settings.cache_clear()


def test_channel_ignores_long_paste(monkeypatch) -> None:
    path = _draft_path()
    reset_draft_store(path)
    monkeypatch.setenv("MAX_OPS_LLM_ENABLED", "0")
    monkeypatch.setenv("MAX_SPECIALISTS_CHANNEL_CHAT_ID", "-77768587291288")
    get_settings.cache_clear()
    bot = _SilentOps()
    body = "x" * 130
    update = {
        "update_type": "message_created",
        "message": {
            "sender": {"user_id": 55},
            "body": {"text": body},
            "recipient": {"chat_id": -77768587291288},
        },
    }
    result = handle_ops_update(update, bot=bot)
    assert result.action == "ops_channel_ignore"
    get_settings.cache_clear()


def test_publish_callback(monkeypatch) -> None:
    path = _draft_path()
    reset_draft_store(path)
    get_draft_store(path).create(text="К публикации", draft_id="pub1")
    monkeypatch.setenv("MAX_CHANNEL_CHAT_ID", "-77580376877720")
    get_settings.cache_clear()
    bot = _SilentOps()

    def _fake_publish(draft, **_kw):  # noqa: ANN001
        get_draft_store().mark_published(draft.id, url="https://max.ru/pub", mid="mid9")
        return {"ok": True, "url": "https://max.ru/pub", "mid": "mid9", "draft_id": draft.id}

    monkeypatch.setattr(
        "sfrfr.integrations.max.channel_review.publish_draft_to_client_channel",
        _fake_publish,
    )
    update = {
        "update_type": "message_callback",
        "callback": {
            "callback_id": "cb1",
            "payload": "chdraft:pub:pub1",
            "user": {"user_id": 7},
        },
        "message": {"recipient": {"chat_id": -777}},
    }
    result = handle_ops_update(update, bot=bot)
    assert result.action == "chdraft_published"
    assert bot.sent[-1].get("chat_id") is None
    assert bot.sent[-1].get("user_id") == "7"
    get_settings.cache_clear()


def test_edit_callback_waits_in_dm(monkeypatch) -> None:
    path = _draft_path()
    reset_draft_store(path)
    get_draft_store(path).create(text="Правка", draft_id="e2")
    monkeypatch.setenv("MAX_OPS_LLM_ENABLED", "0")
    get_settings.cache_clear()
    bot = _SilentOps()
    update = {
        "update_type": "message_callback",
        "callback": {
            "callback_id": "cb2",
            "payload": "chdraft:edit:e2",
            "user": {"user_id": 9},
        },
        "message": {"recipient": {"chat_id": -777}},
    }
    result = handle_ops_update(update, bot=bot)
    assert result.action == "chdraft_edit_wait"
    assert "9" in get_draft_store().get("e2").waiting_edit_user_ids
    assert bot.sent[-1].get("chat_id") is None
    get_settings.cache_clear()
