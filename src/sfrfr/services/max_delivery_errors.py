"""Пояснения ошибок доставки staff → MAX для кабинета сотрудника."""

from __future__ import annotations


def classify_max_delivery_error(last_error: str | None) -> dict[str, str]:
    """Вернуть code + detail для HTTPException detail (без сырого токена)."""
    err = (last_error or "").strip()
    low = err.casefold()
    if not err:
        return {
            "code": "max_send_failed",
            "detail": (
                "Не удалось доставить сообщение в MAX (оно сохранено в ленте дела). "
                "Проверьте бота и привязку клиента, затем повторите."
            ),
        }
    if "no max_bot_token" in low or "max_bot_token" in low:
        return {
            "code": "max_send_no_token",
            "detail": (
                "На сервере не настроен токен MAX-бота — доставка невозможна. "
                "Проверьте MAX_BOT_TOKEN на VPS и перезапустите API."
            ),
        }
    if "401" in err or "unauthorized" in low:
        return {
            "code": "max_send_unauthorized",
            "detail": (
                "MAX отклонил запрос (401): токен бота недействителен или отозван. "
                "Обновите токен в кабинете MAX и в переменных сервера."
            ),
        }
    if "403" in err and "forbidden" in low:
        return {
            "code": "max_send_forbidden",
            "detail": (
                "MAX не разрешает писать этому клиенту (403). Обычно диалог с ботом не открыт "
                "или клиент заблокировал бота. Попросите написать боту в MAX (например "
                "«Здравствуйте»), затем повторите один раз. Спамить повтором не нужно."
            ),
        }
    preview = err.replace("\n", " ")[:220]
    return {
        "code": "max_send_failed",
        "detail": (
            "Не удалось доставить сообщение в MAX (оно сохранено в ленте дела). "
            f"Технически: {preview}"
        ),
    }