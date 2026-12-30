"""Тесты ленты переписки MAX → case_messages."""

from __future__ import annotations

from pathlib import Path

from sfrfr.integrations.max.case_chat_log import (
    append_bot_case_message,
    append_client_case_message,
    flush_pending_case_chat,
    format_button_press,
    format_document_event,
    label_for_callback,
    reset_pending_for_tests,
)


def test_label_for_callback_human() -> None:
    assert label_for_callback("intake:whom:self") == "За себя"
    assert "Нажал кнопку: За себя" == format_button_press("intake:whom:self")
    assert label_for_callback("llmsoft:1:Нужна помощь") == "Нужна помощь"
    assert label_for_callback("pdn_consent:no") == "Не согласен на обработку ПДн"
    assert "отказ от согласия" in format_button_press("pdn_consent:no").lower()
    assert "Начать" in format_button_press("start_dialog")
    assert "pdn_consent:no" not in format_button_press("pdn_consent:no")
    assert label_for_callback("intake:ils:no") == "Нет выписки ИЛС"
    assert label_for_callback("intake:emp:no") == "Документов о работе нет"
    assert "рассылк" in format_button_press("marketing_consent:yes").lower()
    assert "отзыв" in label_for_callback("review:start").lower()
    assert "код входа" in format_button_press("get_login_code").lower()
    assert "unknown:weird:payload" not in format_button_press("unknown:weird:payload")
    assert "кнопка" in label_for_callback("unknown:weird:payload").lower()
    assert "→" not in label_for_callback("max:foo:bar")
    assert "max:foo:bar" not in format_button_press("max:foo:bar")


def test_menu_and_checklist_button_labels() -> None:
    """Меню после анкеты и чек-лист — с названием кнопки, не «кнопка в чате»."""
    assert format_button_press("menu:upload") == "Нажал кнопку: Загрузить документы"
    assert format_button_press("menu:memo") == "Нажал кнопку: Памятка и чек-лист"
    assert format_button_press("menu:docs") == "Нажал кнопку: Какие документы нужны"
    assert format_button_press("menu:status") == "Нажал кнопку: Статус моего дела"
    assert format_button_press("menu:operator") == "Нажал кнопку: Заказать звонок"
    assert "меню" not in format_button_press("menu:upload").lower()
    assert format_button_press("lm:send") == "Нажал кнопку: Получить на почту"
    assert format_button_press("lm:have") == "Нажал кнопку: Памятка уже есть"
    assert format_button_press("lm:cancel") == "Нажал кнопку: Чек-лист не нужен"
    assert format_button_press("lm:fmt:pdf") == "Нажал кнопку: Чек-лист в PDF"
    assert format_button_press("lm:fmt:docx") == "Нажал кнопку: Чек-лист в Word"
    assert format_button_press("diag:yes") == "Нажал кнопку: Оформить диагностику 3 000 ₽"
    assert format_button_press("diag:checklist") == "Нажал кнопку: Только памятка, без оплаты"
    assert format_button_press("diag:detail_yes") == "Клиент нажал «Да, подробный разбор»"
    assert format_button_press("diag:detail_no") == "Клиент нажал «Пока нет»"
    assert format_button_press("max:doc:done") == "Клиент нажал «Это все документы»"
    assert format_button_press("q:skip:email") == "Нажал кнопку: Пропустить e-mail"


def test_format_button_press_never_raw_client_payloads() -> None:
    """Ключевые клиентские payload не должны светиться в ленте как есть."""
    for payload in (
        "pdn_consent:no",
        "start_dialog",
        "get_login_code",
        "marketing_consent:no",
        "funnel:agree_plan",
        "offer:appeals",
        "intake:ils:no",
        "intake:emp:yes",
        "review:cancel",
        "max:doc:type:ils",
        "max:foo:bar",
    ):
        text = format_button_press(payload)
        assert payload not in text, payload
        assert text.strip()
        assert not text.startswith("Нажал кнопку: " + payload)


def test_format_document_event() -> None:
    assert (
        format_document_event(filename="ils.pdf", doc_type="ils")
        == "[Документ] ils.pdf · Выписка ИЛС"
    )


def test_format_document_event_includes_document_id() -> None:
    doc_id = "538c5910-f2ac-4e29-bea8-7be3a62de30e"
    body = format_document_event(
        filename="ils.pdf",
        doc_type="ils",
        document_id=doc_id,
    )
    assert body.startswith("[Документ] ils.pdf · Выписка ИЛС")
    assert f"doc_id={doc_id}" in body
    assert body.endswith(f"doc_id={doc_id}")
    # Без id — старый формат, UI не должен открывать чужой файл по имени.
    assert "doc_id=" not in format_document_event(filename="ils.pdf", doc_type="ils")


def test_format_document_event_note_before_doc_id() -> None:
    """Суффикс вроде «нужна догрузка» не должен идти после doc_id (ломает UI regex)."""
    doc_id = "538c5910-f2ac-4e29-bea8-7be3a62de30e"
    body = format_document_event(
        filename="scan.pdf",
        document_id=doc_id,
        note="[нужна догрузка в облако]",
    )
    assert body == (
        f"[Документ] scan.pdf [нужна догрузка в облако] · doc_id={doc_id}"
    )
    assert body.endswith(f"doc_id={doc_id}")
    assert "[нужна догрузка в облако]" in body
    assert body.index("[нужна") < body.index("doc_id=")


def test_pending_buffer_flush() -> None:
    from unittest.mock import patch

    from sfrfr.core import config as cfg

    reset_pending_for_tests()
    storage = Path("storage/test-chat-pending-uploads")
    storage.mkdir(parents=True, exist_ok=True)

    inserted: list[dict] = []

    class _FakeTable:
        def insert(self, row):
            inserted.append(row)
            return self

        def execute(self):
            return type("R", (), {"data": inserted[-1:]})()

    class _FakeClient:
        def table(self, name: str):
            assert name == "case_messages"
            return _FakeTable()

    with patch.dict("os.environ", {"STORAGE_LOCAL_PATH": str(storage.resolve())}):
        cfg.get_settings.cache_clear()
        with patch("sfrfr.db.case_messages_write.get_supabase_client", return_value=_FakeClient()):
            append_client_case_message(case_id=None, max_user_id="u1", text="Привет")
            append_bot_case_message(
                case_id=None,
                max_user_id="u1",
                text="Выберите шаг",
                attachments=[
                    {
                        "payload": {
                            "buttons": [[{"text": "За себя", "type": "callback"}]],
                        }
                    }
                ],
            )
            assert inserted == []

            case_id = "12345678-1234-1234-1234-123456789012"
            n = flush_pending_case_chat(max_user_id="u1", case_id=case_id)
            assert n == 2
            assert len(inserted) == 2
            assert inserted[0]["body"] == "Привет"
            assert inserted[0]["author_kind"] == "client"
            assert inserted[1]["author_kind"] == "system"
            assert "За себя" in inserted[1]["body"]
            assert "[Кнопки бота:" in inserted[1]["body"]
            assert flush_pending_case_chat(max_user_id="u1", case_id=case_id) == 0

    reset_pending_for_tests()
    cfg.get_settings.cache_clear()


def test_append_fk_failure_falls_back_to_buffer() -> None:
    """Фантомный case_id: insert падает → текст в буфер, не теряется."""
    from unittest.mock import patch

    from sfrfr.core import config as cfg

    reset_pending_for_tests()
    storage = Path("storage/test-chat-fk-fallback-uploads")
    storage.mkdir(parents=True, exist_ok=True)

    class _BoomTable:
        def insert(self, row):
            raise RuntimeError(
                "insert or update on table \"case_messages\" violates foreign key"
            )

        def execute(self):
            return type("R", (), {"data": []})()

    class _FakeClient:
        def table(self, name: str):
            return _BoomTable()

    inserted: list[dict] = []

    class _OkTable:
        def insert(self, row):
            inserted.append(row)
            return self

        def execute(self):
            return type("R", (), {"data": inserted[-1:]})()

    class _OkClient:
        def table(self, name: str):
            return _OkTable()

    phantom = "41935a1d-eea2-4951-b700-65a1063ff5dc"
    real = "12345678-1234-1234-1234-123456789099"

    with patch.dict("os.environ", {"STORAGE_LOCAL_PATH": str(storage.resolve())}):
        cfg.get_settings.cache_clear()
        with patch("sfrfr.db.case_messages_write.get_supabase_client", return_value=_FakeClient()):
            append_bot_case_message(
                case_id=phantom,
                max_user_id="max42",
                text="Робот ответил клиенту",
            )
            assert inserted == []

        with patch("sfrfr.db.case_messages_write.get_supabase_client", return_value=_OkClient()):
            n = flush_pending_case_chat(max_user_id="max42", case_id=real)
            assert n == 1
            assert inserted[0]["body"] == "Робот ответил клиенту"
            assert inserted[0]["author_kind"] == "system"

    reset_pending_for_tests()
    cfg.get_settings.cache_clear()
