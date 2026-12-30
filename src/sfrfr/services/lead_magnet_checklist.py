"""Лид-магнит: чек-лист документов, нужных для анализа дела.

Канон перечня: scripts/assets/copy/documents-checklist.md §1.
PDF рассылки: /pension-checklist-a4.pdf (PUB-6).
"""

from __future__ import annotations

import re

LEAD_MAGNET_PDF_URL = "https://proverkastaza.ru/pension-checklist-a4.pdf"
LEAD_MAGNET_DOCX_URL = "https://proverkastaza.ru/pension-checklist-a4.docx"
LEAD_MAGNET_PRINT_URL = "https://proverkastaza.ru/chek-list-dokumentov/pechat/"
LEAD_MAGNET_LANDING_URL = "https://proverkastaza.ru/chek-list-dokumentov/"
LEAD_MAGNET_SITE_URL = "https://proverkastaza.ru/"
LEAD_MAGNET_BOT_URL = "https://max.ru/id8905998693_1_bot?startapp"
LEAD_MAGNET_CHANNEL_URL = "https://max.ru/channel_proverkastaza"
LEAD_MAGNET_CHAT_URL = "https://max.ru/id8905998693_1_bot"

# Канон: scripts/assets/copy/checklist-gosuslugi-mfc-fallback.md
CHECKLIST_GOSUSLUGI_MFC_HINT = (
    "Если с телефона или компьютера на Госуслугах заказать выписку самому трудно — "
    "возьмите этот чек-лист (PDF или распечатку) в МФЦ: по перечню подскажут, "
    "какие документы можно получить на приёме. Сначала проверьте услугу на "
    "Госуслугах или порядок в СФР (sfr.gov.ru). Возможность обращения через МФЦ "
    "зависит от региона и конкретной услуги."
)

# Фразы с посадочной /chek-list-dokumentov/ и команды бота.
_REQUEST_PATTERNS = (
    re.compile(r"нужен\s+чек[-\s]?лист", re.IGNORECASE),
    re.compile(r"чек[-\s]?лист\s+документ", re.IGNORECASE),
    re.compile(r"^/checklist\b", re.IGNORECASE),
    re.compile(r"^/leadmagnet\b", re.IGNORECASE),
    re.compile(r"папк[аи]\s+пенсионн", re.IGNORECASE),
)


def is_lead_magnet_request(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    for pat in _REQUEST_PATTERNS:
        if pat.search(raw):
            return True
    return False


def build_lead_magnet_message(*, name: str | None = None) -> str:
    """Текст выдачи: перечень для анализа + ссылка на PDF."""
    greeting = "Здравствуйте"
    clean = (name or "").strip()
    if clean:
        greeting = f"Здравствуйте, {clean}"

    return (
        f"{greeting}!\n\n"
        "Направляю бесплатный чек-лист документов для анализа дела "
        "(проверка стажа по выписке ИЛС).\n\n"
        "Нужно сейчас для анализа:\n"
        "1) Выписка ИЛС (СЗИ-ИЛС) — актуальная, с датой формирования.\n"
        "2) Трудовая книжка (бумажная) или выписка из электронной трудовой.\n\n"
        f"{CHECKLIST_GOSUSLUGI_MFC_HINT}\n\n"
        "Паспорт и СНИЛС — для идентификации, если попросит специалист; "
        "цифрами в чат их не пишите.\n\n"
        f"PDF (распечатать, A4):\n{LEAD_MAGNET_PDF_URL}\n\n"
        f"Word (редактировать и отмечать):\n{LEAD_MAGNET_DOCX_URL}\n\n"
        f"Рабочая тетрадь на 8 страниц:\n{LEAD_MAGNET_PRINT_URL}\n\n"
        "Куда обратиться:\n"
        f"• Чат-бот MAX: {LEAD_MAGNET_BOT_URL}\n"
        f"• Канал MAX: {LEAD_MAGNET_CHANNEL_URL}\n"
        f"• Личный чат с ботом: {LEAD_MAGNET_CHAT_URL}\n\n"
        "Когда выписка будет на руках, ответьте одним сообщением: "
        "«ИЛС получил(а)» или «Есть расхождение».\n\n"
        "Не отправляйте паспорт, СНИЛС, трудовую и выписку ИЛС в открытый канал. "
        "После согласия — личный чат MAX.\n\n"
        "Решение о пенсии и перерасчёте принимает только СФР."
    )


def build_memo_screen_message(*, name: str | None = None) -> str:
    """Короткий экран «Памятка» для /checklist и кнопки без стены URL в чате."""
    greeting = "Здравствуйте"
    clean = (name or "").strip()
    if clean:
        greeting = f"Здравствуйте, {clean}"

    return (
        f"{greeting}!\n\n"
        "Для проверки стажа сейчас нужны:\n"
        "1) Выписка ИЛС (СЗИ-ИЛС) — актуальная, с датой формирования.\n"
        "2) Трудовая книжка (бумажная) или выписка из электронной трудовой.\n\n"
        f"{CHECKLIST_GOSUSLUGI_MFC_HINT}\n\n"
        "Пришлите файлы в этот чат (PDF или фото), откройте памятку PDF "
        "или запросите тот же чек-лист на e-mail.\n\n"
        "Паспорт и СНИЛС цифрами в чат не пишите.\n\n"
        "Мы готовим документы и план — подаёте через СФР или Госуслуги вы сами. "
        "Решение принимает только СФР."
    )


def build_lead_magnet_after_start_message(*, name: str | None = None) -> str:
    """Короткая выдача чек-листа сразу после «Начать» в личном чате."""
    greeting = "Спасибо"
    clean = (name or "").strip()
    if clean:
        greeting = f"Спасибо, {clean}"

    return (
        f"{greeting}! Вот бесплатный чек-лист документов для проверки стажа.\n\n"
        "Нужно сейчас для анализа:\n"
        "1) Выписка ИЛС (СЗИ-ИЛС) — актуальная, с датой формирования.\n"
        "2) Трудовая книжка (бумажная) или выписка из электронной трудовой.\n\n"
        f"{CHECKLIST_GOSUSLUGI_MFC_HINT}\n\n"
        f"PDF (распечатать, A4):\n{LEAD_MAGNET_PDF_URL}\n\n"
        f"Word (редактировать и отмечать):\n{LEAD_MAGNET_DOCX_URL}\n\n"
        f"Рабочая тетрадь на 8 страниц:\n{LEAD_MAGNET_PRINT_URL}\n\n"
        "Паспорт и СНИЛС цифрами в чат не пишите. "
        "Когда выписка будет на руках — напишите «ИЛС получил(а)» или «Есть расхождение».\n\n"
        "Мы готовим документы и план — подаёте через СФР или Госуслуги вы сами. "
        "Решение принимает только СФР."
    )


def build_lead_magnet_email_body(*, name: str | None = None) -> str:
    """Тело письма на e-mail (тот же перечень, что в MAX)."""
    return build_lead_magnet_message(name=name)
