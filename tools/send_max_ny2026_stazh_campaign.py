"""Разовая рассылка NY2026: пост в канал MAX + личка каждому max_user_id (без дублей)."""

# ruff: noqa: E501 — тексты рассылки задаёт маркетинг, переносы не меняем

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from sfrfr.core.config import get_settings
from sfrfr.db.case_messages_write import insert_case_message
from sfrfr.db.session import get_supabase_client
from sfrfr.integrations.max.client import MaxBotClient

NEEDLE = "С наступающим Новым годом! Здоровья, спокойствия"
TEMPLATE_TAG = "[marketing_ny2026_stazh_docs]"

DM_BODY = """Здравствуйте!

С наступающим Новым годом! Здоровья, спокойствия и ясности по стажу.

Проверяете стаж? Сверьте выписку ИЛС с трудовой — видно, что учтено и что уточнить. Решение о пенсии принимает СФР.

Если сами не собрать документы — в МФЦ подскажут порядок (зависит от региона; ИЛС часто заказывают на Госуслугах).

В папку:
• выписка ИЛС (СФР)
• трудовая или сведения о работе
• справки, договоры, архив — если есть
• смена ФИО — если менялась
• при пенсии: справка СФР и банк за 12 мес.
• дети, опека, север/льготы — по ситуации

Готовим документы и план — подаёте в СФР/Госуслуги вы сами.

Напишите «Нужна проверка» или нажмите «Заказать звонок».

С уважением, «Проверка стажа»

Чтобы не получать сообщения, нажмите «Отписаться» или напишите: СТОП."""

CHANNEL_BODY = """С Новым годом!

Пусть в новом году будет спокойствие, здоровье и ясность по стажу.

Проверяете стаж? Сверьте выписку ИЛС с трудовой. Решение о пенсии принимает СФР.

Если сами не собрать документы — в МФЦ подскажут порядок (зависит от региона; ИЛС часто на Госуслугах).

В папку: ИЛС, трудовая или сведения о работе, справки и архив по ситуации, смена ФИО при необходимости.

Мы готовим документы и план — подаёте в СФР или Госуслуги вы сами.

Напишите боту в личном чате: «Нужна проверка» или «Заказать звонок»."""


def _already_sent_max_ids(sb) -> set[str]:
    mids: set[str] = set()
    msg_rows = (
        sb.table("case_messages")
        .select("case_id")
        .ilike("body", f"%{NEEDLE}%")
        .limit(5000)
        .execute()
        .data
        or []
    )
    case_ids = list({str(r["case_id"]) for r in msg_rows if r.get("case_id")})
    for i in range(0, len(case_ids), 100):
        chunk = case_ids[i : i + 100]
        cases = (
            sb.table("cases")
            .select("id, client_id")
            .in_("id", chunk)
            .execute()
            .data
            or []
        )
        client_ids = list({str(c["client_id"]) for c in cases if c.get("client_id")})
        if not client_ids:
            continue
        clients = (
            sb.table("clients")
            .select("id, max_user_id")
            .in_("id", client_ids)
            .execute()
            .data
            or []
        )
        for cl in clients:
            mid = str(cl.get("max_user_id") or "").strip()
            if mid:
                mids.add(mid)
    return mids


def _latest_case_id(sb, client_id: str) -> str | None:
    rows = (
        sb.table("cases")
        .select("id, created_at")
        .eq("client_id", client_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
        .data
        or []
    )
    if not rows:
        return None
    return str(rows[0]["id"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true", help="Реальная отправка")
    parser.add_argument("--skip-channel", action="store_true")
    parser.add_argument("--sleep", type=float, default=0.45)
    args = parser.parse_args()

    settings = get_settings()
    sb = get_supabase_client()
    bot = MaxBotClient()
    if not bot.available:
        print("MAX_BOT_TOKEN недоступен", file=sys.stderr)
        return 1

    report: dict = {"dry_run": not args.execute, "started_at": datetime.now(UTC).isoformat()}

    if not args.skip_channel:
        chat_id = (settings.max_channel_chat_id or "").strip()
        if not chat_id:
            print("MAX_CHANNEL_CHAT_ID не задан", file=sys.stderr)
            return 1
        report["channel"] = {"chat_id": chat_id, "chars": len(CHANNEL_BODY)}
        if args.execute:
            report["channel"]["result"] = bot.send_message(text=CHANNEL_BODY, chat_id=chat_id)

    clients = (
        sb.table("clients")
        .select("id, max_user_id")
        .not_.is_("max_user_id", "null")
        .limit(10000)
        .execute()
        .data
        or []
    )
    by_max: dict[str, str] = {}
    for row in clients:
        mid = str(row.get("max_user_id") or "").strip()
        cid = str(row.get("id") or "").strip()
        if mid and cid and mid not in by_max:
            by_max[mid] = cid

    sent_ids = _already_sent_max_ids(sb)
    dm_text = f"{TEMPLATE_TAG}\n{DM_BODY}"
    to_send = [mid for mid in sorted(by_max) if mid not in sent_ids]
    report["dm"] = {
        "total_max_clients": len(by_max),
        "already_sent": len(sent_ids & set(by_max)),
        "planned": len(to_send),
        "results": [],
    }

    for mid in to_send:
        client_id = by_max[mid]
        case_id = _latest_case_id(sb, client_id)
        entry = {"max_user_id": mid, "client_id": client_id, "case_id": case_id}
        if args.execute:
            try:
                result = bot.send_message(text=dm_text, user_id=mid)
                entry["send"] = {
                    "ok": not (
                        isinstance(result, dict)
                        and (result.get("skipped") or result.get("ok") is False)
                    )
                }
                if case_id:
                    body_note = f"{dm_text}\n\nny2026_stazh_sent: {datetime.now(UTC).date().isoformat()}"
                    insert_case_message(
                        {
                            "case_id": case_id,
                            "author_kind": "system",
                            "body": body_note,
                            "channel_origin": "admin",
                        }
                    )
                time.sleep(args.sleep)
            except Exception as exc:  # noqa: BLE001
                entry["error"] = type(exc).__name__
        report["dm"]["results"].append(entry)

    report["finished_at"] = datetime.now(UTC).isoformat()
    out_path = Path("storage") / "ny2026_max_campaign_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "dm"}, ensure_ascii=False, indent=2))
    print(
        json.dumps(
            {
                "planned_dm": report["dm"]["planned"],
                "report_file": str(out_path),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())