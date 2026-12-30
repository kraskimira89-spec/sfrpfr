"""Дослать PNG-открытку в MAX: канал + личка тем, кто принял текст рассылки."""

# ruff: noqa: E501

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from sfrfr.core.config import get_settings
from sfrfr.db.case_messages_write import insert_case_message
from sfrfr.db.session import get_supabase_client
from sfrfr.integrations.max.client import MaxBotClient
from sfrfr.integrations.max.ssl_context import max_ssl_verify

TAG = "[marketing_ny2026_stazh_image]"
CAPTION = (
    f"{TAG}\n"
    "Открытка к новогоднему поздравлению.\n\n"
    "Чтобы не получать сообщения, нажмите «Отписаться» или напишите: СТОП."
)
PNG = Path("docs/marketing-sales/assets/max-newyear-stazh-postcard-2026.png")
REPORT_IN = Path("storage/ny2026_max_campaign_report.json")
REPORT_OUT = Path("storage/ny2026_max_image_campaign_report.json")


def upload_image_token(bot: MaxBotClient, png_bytes: bytes) -> str:
    resp = httpx.post(
        f"{bot.api_base}/uploads",
        headers={"Authorization": bot.token},
        params={"type": "image"},
        timeout=30,
        verify=max_ssl_verify(),
    )
    resp.raise_for_status()
    upload_url = resp.json()["url"]
    up = httpx.post(
        upload_url,
        files={"file": ("max-newyear-stazh-postcard-2026.png", png_bytes, "image/png")},
        timeout=120,
        verify=max_ssl_verify(),
    )
    up.raise_for_status()
    return up.json()["photos"]["0"]["token"]


def _recipients_from_first_campaign() -> list[dict]:
    data = json.loads(REPORT_IN.read_text(encoding="utf-8"))
    out: list[dict] = []
    for row in data.get("dm", {}).get("results", []):
        if row.get("send", {}).get("ok"):
            out.append(row)
    return out


def _case_ids_with_image(sb) -> set[str]:
    rows = (
        sb.table("case_messages")
        .select("case_id")
        .ilike("body", f"%{TAG}%")
        .limit(5000)
        .execute()
        .data
        or []
    )
    return {str(r["case_id"]) for r in rows if r.get("case_id")}


def _write_report(report: dict) -> None:
    REPORT_OUT.parent.mkdir(parents=True, exist_ok=True)
    REPORT_OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--skip-channel", action="store_true")
    parser.add_argument("--sleep", type=float, default=0.35)
    args = parser.parse_args()

    if not PNG.is_file():
        print(f"Нет файла {PNG}", file=sys.stderr)
        return 1

    bot = MaxBotClient()
    if not bot.available:
        print("MAX_BOT_TOKEN недоступен", file=sys.stderr)
        return 1

    png = PNG.read_bytes()
    report: dict = {"dry_run": not args.execute, "started_at": datetime.now(UTC).isoformat()}

    sb = get_supabase_client()
    rows = _recipients_from_first_campaign()
    sent_cases = _case_ids_with_image(sb)
    todo = [r for r in rows if str(r.get("case_id") or "") not in sent_cases]
    report["dm"] = {"from_ok_text": len(rows), "already_image": len(sent_cases), "planned": len(todo), "results": []}
    _write_report(report)

    if args.execute:
        token = upload_image_token(bot, png)
        attachments = [{"type": "image", "payload": {"token": token}}]
    else:
        attachments = [{"type": "image", "payload": {"token": "dry-run"}}]

    if not args.skip_channel:
        chat_id = (get_settings().max_channel_chat_id or "").strip()
        entry = {"chat_id": chat_id, "skipped": "use --skip-channel if канал уже с картинкой"}
        if args.execute and chat_id:
            entry = {
                "chat_id": chat_id,
                "result": bot.send_message(
                    text="Открытка к новогоднему поздравлению. С Новым годом!",
                    chat_id=chat_id,
                    attachments=attachments,
                ),
            }
        report["channel"] = entry
        _write_report(report)

    stamp = datetime.now(UTC).date().isoformat()
    body_note = f"{CAPTION}\n\nny2026_stazh_image_sent: {stamp}"

    for row in todo:
        mid = str(row["max_user_id"])
        case_id = row.get("case_id")
        item: dict = {"max_user_id": mid, "case_id": case_id}
        if args.execute:
            try:
                result = bot.send_message(text=CAPTION, user_id=mid, attachments=attachments)
                ok = isinstance(result, dict) and not (
                    result.get("skipped") or result.get("ok") is False
                )
                item["send"] = {"ok": ok}
                if ok and case_id:
                    insert_case_message(
                        {
                            "case_id": case_id,
                            "author_kind": "system",
                            "body": body_note,
                            "channel_origin": "admin",
                        }
                    )
                    sent_cases.add(str(case_id))
                time.sleep(args.sleep)
            except Exception as exc:  # noqa: BLE001
                item["error"] = type(exc).__name__
        report["dm"]["results"].append(item)
        if len(report["dm"]["results"]) % 10 == 0:
            _write_report(report)

    report["finished_at"] = datetime.now(UTC).isoformat()
    sent_ok = sum(1 for x in report["dm"]["results"] if x.get("send", {}).get("ok"))
    report["dm"]["sent_ok_this_run"] = sent_ok if args.execute else 0
    _write_report(report)
    print(
        json.dumps(
            {
                "planned_dm": len(todo),
                "sent_ok": sent_ok if args.execute else 0,
                "report": str(REPORT_OUT),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())