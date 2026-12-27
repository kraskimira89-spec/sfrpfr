"""Краткий vs подробный разбор для клиента в MAX (без дублирования в funnel)."""

from __future__ import annotations

from typing import Any

from sfrfr.services.max_post_diagnosis import (
    brief_recommendations_from_findings,
    sanitize_finding_line,
)


def missing_docs_hints(
    *,
    findings: list[dict[str, Any]] | None,
    have_buckets: set[str] | None = None,
) -> list[str]:
    """Дозапрос документов после подробной сверки (после оплаты DIAG)."""
    missing: list[str] = []
    have = have_buckets or set()
    if "ils" not in have:
        missing.append("выписка ИЛС")
    if "labor" not in have:
        missing.append("трудовая книжка (скан или электронная)")
    blob = " ".join(
        str((f or {}).get("detail") or (f or {}).get("type") or "").lower()
        for f in (findings or [])
        if isinstance(f, dict)
    )
    if "архив" in blob or "справк" in blob:
        missing.append("архивная справка по спорному периоду (если есть)")
    if "север" in blob:
        missing.append("документы, подтверждающие северный стаж (если есть)")
    seen: set[str] = set()
    out: list[str] = []
    for item in missing:
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out


def build_detailed_findings_message(
    *,
    findings: list[dict[str, Any]] | None,
    missing_docs: list[str] | None = None,
) -> str:
    """Подробный разбор в чат: пункты по findings + дозапрос (без ПДн и сумм пенсии)."""
    lines = ["По сверке документов:"]
    bullets = brief_recommendations_from_findings(findings, limit=6)
    if not bullets and findings:
        for row in findings[:6]:
            if not isinstance(row, dict):
                continue
            detail = sanitize_finding_line(str(row.get("detail") or row.get("type") or ""))
            if detail:
                bullets.append(detail)
    if bullets:
        for i, item in enumerate(bullets, start=1):
            lines.append(f"{i}. {item}")
    else:
        lines.append(
            "явных расхождений в автоматической сверке пока нет — "
            "специалист уточнит нюансы по комплекту."
        )
    missing = [m for m in (missing_docs or []) if m]
    if missing:
        lines.append("")
        lines.append("Ещё желательно прислать:")
        for m in missing:
            lines.append(f"• {m}")
        lines.append("Можно прислать файлы сюда в чат.")
    lines.extend(
        [
            "",
            "Мы готовим документы и план — подаёте через СФР или Госуслуги вы сами. "
            "Решение принимает только СФР.",
            "",
            "Можно согласовать план работы со специалистом кнопкой ниже.",
        ]
    )
    return "\n".join(lines)