"""Серверный репозиторий пенсионных дел в Supabase/Postgres.

Service role намеренно используется только после проверки Principal в API.
RLS остаётся вторым уровнем защиты для browser-клиентов и Storage.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status

from sfrfr.core.config import get_settings
from sfrfr.db.session import get_supabase_client
from sfrfr.security.auth import Principal, StaffRole

CURRENT_CONSENT_VERSION = "pdn-consent-2026-10-13"


def coerce_audit_actor(actor_id: str | None) -> tuple[str | None, str]:
    """access_audit/finance_audit.actor_id — uuid; bot/max токены → None + суффикс action."""
    raw = str(actor_id or "").strip() or None
    if not raw:
        return None, ""
    try:
        return str(UUID(raw)), ""
    except ValueError:
        safe = "".join(ch if ch.isalnum() or ch in "._:-" else "_" for ch in raw)[:80]
        return None, f":{safe}"


class PaymentSlotConflict(Exception):
    """Активный платёж заказа уже существует (unique index, follow-up к B1)."""


class DocsOrderSlotConflict(Exception):
    """Открытый или оплаченный DOCS (ACCOMP≤6500) на деле уже есть (unique index)."""


class CaseRepository:
    def __init__(self) -> None:
        self.client = get_supabase_client()

    @staticmethod
    def _one_or_none(response: Any) -> dict[str, Any] | None:
        """Безопасно вытащить одну строку: пустой maybe_single даёт response=None."""
        if response is None:
            return None
        data = getattr(response, "data", None)
        if isinstance(data, dict):
            return data
        if isinstance(data, list) and data:
            return data[0]
        return None

    def _client_id(self, user_id: str) -> str | None:
        if user_id.startswith("max:"):
            max_uid = user_id.removeprefix("max:")
            row = self._one_or_none(
                self.client.table("clients")
                .select("id")
                .eq("max_user_id", max_uid)
                .limit(1)
                .execute()
            )
            return str(row["id"]) if row else None
        row = self._one_or_none(
            self.client.table("clients")
            .select("id")
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        return str(row["id"]) if row else None

    def _client_id_for_principal(self, principal: Principal) -> str | None:
        if principal.max_user_id:
            row = self._one_or_none(
                self.client.table("clients")
                .select("id")
                .eq("max_user_id", principal.max_user_id)
                .limit(1)
                .execute()
            )
            if row:
                return str(row["id"])
        return self._client_id(principal.user_id)

    def _case(self, case_id: str) -> dict[str, Any] | None:
        return self._one_or_none(
            self.client.table("cases")
            .select(
                "*, clients(full_name, phone, email, max_user_id, preferred_channel, "
                "preferred_channel_set_at, user_id), checklist_items(*), documents(*)"
            )
            .eq("id", case_id)
            .limit(1)
            .execute()
        )

    def can_access(self, principal: Principal, case: dict[str, Any]) -> bool:
        if principal.role in (StaffRole.ADMIN, StaffRole.OPERATOR):
            return True
        if principal.role is StaffRole.EXPERT:
            return str(case.get("expert_user_id")) == principal.user_id

        client_id = self._client_id_for_principal(principal)
        if client_id and str(case.get("client_id")) == client_id:
            return True
        if principal.is_max_only:
            return False
        representative = self._one_or_none(
            self.client.table("case_representatives")
            .select("case_id")
            .eq("case_id", case["id"])
            .eq("user_id", principal.user_id)
            .limit(1)
            .execute()
        )
        return bool(representative)

    def _latest_case_id_for_max_user(self, max_user_id: str) -> str | None:
        mid = str(max_user_id or "").strip()
        if not mid:
            return None
        client = self._one_or_none(
            self.client.table("clients").select("id").eq("max_user_id", mid).limit(1).execute()
        )
        if not client:
            return None
        row = self._one_or_none(
            self.client.table("cases")
            .select("id")
            .eq("client_id", client["id"])
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        cid = str((row or {}).get("id") or "").strip()
        return cid or None

    def _resolve_stale_staff_case_id(self, case_id: str) -> str | None:
        """Если ссылка из MAX/ops ведёт на несуществующий case_id — найти актуальное дело."""
        try:
            from sfrfr.integrations.max.intake import get_intake_store

            mid = get_intake_store().find_max_user_id_by_case_id(case_id)
        except Exception:  # noqa: BLE001
            return None
        if not mid:
            return None
        return self._latest_case_id_for_max_user(mid)

    def require_case(self, principal: Principal, case_id: str) -> dict[str, Any]:
        case = self._case(case_id)
        if case is None and principal.is_staff:
            alt = self._resolve_stale_staff_case_id(case_id)
            if alt and alt != case_id:
                case = self._case(alt)
        if case is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
        if not self.can_access(principal, case):
            # Не раскрываем существование чужого дела.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
        return case

    def require_case_exact(self, principal: Principal, case_id: str) -> dict[str, Any]:
        """Точное совпадение case_id без staff-remap (для write-операций даты)."""
        case = self._case(case_id)
        if case is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
        if not self.can_access(principal, case):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
        return case

    def list_cases(self, principal: Principal) -> list[dict[str, Any]]:
        query = self.client.table("cases").select(
            "*, clients(full_name, phone, email, max_user_id, preferred_channel, user_id), "
            "checklist_items(id, status, owner, title, item_type, due_at), "
            "documents(id, doc_type, created_at), "
            "orders(package_code, status, amount_rub, service_label, invoice_status, created_at), "
            "diagnostic_results(status), "
            "diagnosis_feedback(pdf_issued_at, feedback_status)"
        )
        if principal.role in (StaffRole.ADMIN, StaffRole.OPERATOR):
            return query.order("created_at", desc=True).execute().data or []
        if principal.role is StaffRole.EXPERT:
            return (
                query.eq("expert_user_id", principal.user_id)
                .order("created_at", desc=True)
                .execute()
                .data
                or []
            )

        client_id = self._client_id_for_principal(principal)
        own = (
            query.eq("client_id", client_id).order("created_at", desc=True).execute().data or []
            if client_id
            else []
        )
        primary = self.pick_primary_client_case(own)
        own = [primary] if primary else []
        if principal.is_max_only:
            return own
        represented = (
            self.client.table("case_representatives")
            .select(
                "cases(*, clients(full_name, phone, email, max_user_id, "
                "preferred_channel, user_id), "
                "checklist_items(id, status, owner, title, item_type, due_at))"
            )
            .eq("user_id", principal.user_id)
            .execute()
            .data
            or []
        )
        represented_cases = [row["cases"] for row in represented if row.get("cases")]
        by_id = {str(row["id"]): row for row in [*own, *represented_cases]}
        return list(by_id.values())

    def get_case_row(self, case_id: str) -> dict[str, Any] | None:
        return self._case(case_id)

    def update_case_status(
        self,
        case_id: str,
        status_value: str,
        actor_id: str | None,
        *,
        notify: bool = True,
    ) -> dict[str, Any]:
        previous = self._case(case_id)
        prev_status = str(previous.get("pipeline_status") or "") if previous else ""
        response = (
            self.client.table("cases")
            .update({"pipeline_status": status_value})
            .eq("id", case_id)
            .execute()
        )
        if not response.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
        self.audit(case_id, actor_id, "pipeline_status_updated")
        updated = response.data[0]
        if notify and prev_status != status_value:
            try:
                from sfrfr.integrations.client_channels.notifications import (
                    notify_case_status_change,
                )

                client_row: dict[str, Any] = {}
                client_id = updated.get("client_id") or (previous or {}).get("client_id")
                if client_id:
                    client_resp = (
                        self.client.table("clients")
                        .select("email, max_user_id, preferred_channel")
                        .eq("id", client_id)
                        .limit(1)
                        .execute()
                    )
                    rows = client_resp.data or []
                    if rows:
                        client_row = rows[0]
                notify_case_status_change(
                    case_id=case_id,
                    status_value=status_value,
                    previous_status=prev_status or None,
                    client=client_row,
                )
            except Exception:  # noqa: BLE001 — смена статуса важнее доставки
                pass
        return updated

    def audit(self, case_id: str, actor_id: str | None, action: str) -> None:
        uid, suffix = coerce_audit_actor(actor_id)
        self.client.table("access_audit").insert(
            {"case_id": case_id, "actor_id": uid, "action": f"{action}{suffix}"}
        ).execute()

    def list_representatives(self, case_id: str) -> list[dict[str, Any]]:
        rows = (
            self.client.table("case_representatives")
            .select("case_id, user_id, created_at")
            .eq("case_id", case_id)
            .execute()
            .data
            or []
        )
        result: list[dict[str, Any]] = []
        for row in rows:
            user_id = str(row["user_id"])
            client = self._one_or_none(
                self.client.table("clients")
                .select("id, full_name, email, phone, user_id")
                .eq("user_id", user_id)
                .limit(1)
                .execute()
            )
            result.append(
                {
                    "user_id": user_id,
                    "case_id": str(row["case_id"]),
                    "created_at": row.get("created_at"),
                    "full_name": (client or {}).get("full_name"),
                    "email": (client or {}).get("email"),
                    "phone": (client or {}).get("phone"),
                }
            )
        return result

    def add_representative(
        self,
        case_id: str,
        *,
        actor_id: str,
        user_id: str | None = None,
        email: str | None = None,
    ) -> dict[str, Any]:
        """Выдать доступ законному представителю (только staff через API)."""
        resolved_user_id = user_id
        if not resolved_user_id and email:
            client = self._one_or_none(
                self.client.table("clients")
                .select("user_id, email")
                .ilike("email", email.strip())
                .limit(1)
                .execute()
            )
            if not client or not client.get("user_id"):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="client with this email has no web account yet",
                )
            resolved_user_id = str(client["user_id"])
        if not resolved_user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="user_id or email required",
            )
        existing = self._one_or_none(
            self.client.table("case_representatives")
            .select("case_id, user_id")
            .eq("case_id", case_id)
            .eq("user_id", resolved_user_id)
            .limit(1)
            .execute()
        )
        if existing:
            return {
                "case_id": case_id,
                "user_id": resolved_user_id,
                "already": True,
            }
        self.client.table("case_representatives").insert(
            {"case_id": case_id, "user_id": resolved_user_id}
        ).execute()
        self.audit(case_id, actor_id, f"representative_added:{resolved_user_id[:8]}")
        return {"case_id": case_id, "user_id": resolved_user_id, "already": False}

    def remove_representative(
        self, case_id: str, *, user_id: str, actor_id: str
    ) -> dict[str, Any]:
        self.client.table("case_representatives").delete().eq("case_id", case_id).eq(
            "user_id", user_id
        ).execute()
        self.audit(case_id, actor_id, f"representative_removed:{user_id[:8]}")
        return {"ok": True, "case_id": case_id, "user_id": user_id}

    def is_representative(self, principal: Principal, case_id: str) -> bool:
        if principal.is_max_only or not principal.user_id:
            return False
        return bool(
            self._one_or_none(
                self.client.table("case_representatives")
                .select("case_id")
                .eq("case_id", case_id)
                .eq("user_id", principal.user_id)
                .limit(1)
                .execute()
            )
        )

    @staticmethod
    def _case_is_closed(case: dict[str, Any]) -> bool:
        status = str(case.get("pipeline_status") or "").lower()
        b2c = str(case.get("b2c_status") or "").lower()
        return (
            bool(case.get("closed_at"))
            or status in {"closed", "failed"}
            or b2c in {"lost", "closed"}
        )

    @staticmethod
    def pick_primary_client_case(cases: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Одно дело на клиента: с документами/согласием, иначе самое раннее открытое."""
        if not cases:
            return None
        open_cases = [row for row in cases if not CaseRepository._case_is_closed(row)] or list(
            cases
        )

        def _created_ts(raw: object) -> float:
            text = str(raw or "")
            if not text:
                return 0.0
            try:
                return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
            except ValueError:
                return 0.0

        _progress = {
            "intake": 1,
            "documents_received": 2,
            "ocr_done": 3,
            "classified": 4,
            "extracted": 5,
            "audited": 6,
            "draft_ready": 7,
            "human_review": 8,
            "completed": 9,
            "failed": 0,
            "closed": 0,
        }

        def _key(row: dict[str, Any]) -> tuple[int, int, int, float]:
            docs = row.get("documents")
            doc_n = len(docs) if isinstance(docs, list) else 0
            b2c = str(row.get("b2c_status") or "")
            consent = 0 if b2c in ("", "lead") else 1
            progress = _progress.get(str(row.get("pipeline_status") or "").lower(), 1)
            return (doc_n, consent, progress, -_created_ts(row.get("created_at")))

        return max(open_cases, key=_key)

    def create_case_for_client(
        self,
        *,
        client_id: str,
        actor_id: str | None,
        problem_type: str | None = None,
        seed_checklist: bool = True,
    ) -> dict[str, Any]:
        """Вернуть единственное дело клиента или создать его (веб / MAX)."""
        existing = (
            self.client.table("cases")
            .select("*, documents(id), checklist_items(id, status)")
            .eq("client_id", client_id)
            .order("created_at", desc=True)
            .execute()
            .data
            or []
        )
        picked = self.pick_primary_client_case(existing)
        if picked:
            return picked
        insert_payload: dict[str, Any] = {
            "client_id": client_id,
            "pipeline_status": "intake",
            "b2c_status": "lead",
            "segment": "b2c",
            "problem_type": problem_type or "client_open",
        }
        default_expert = (get_settings().staff_default_expert_user_id or "").strip()
        if default_expert:
            try:
                insert_payload["expert_user_id"] = str(UUID(default_expert))
            except ValueError:
                pass
        response = (
            self.client.table("cases")
            .insert(insert_payload)
            .execute()
        )
        if not response.data:
            raise HTTPException(status_code=502, detail="failed to create case")
        case = response.data[0]
        case_id = str(case["id"])
        if seed_checklist:
            for idx, title in enumerate(
                ("Выписка ИЛС", "Трудовая книжка / сведения о стаже")
            ):
                self.client.table("checklist_items").insert(
                    {
                        "case_id": case_id,
                        "title": title,
                        "item_type": "document",
                        "owner": "client",
                        "status": "open",
                        "sort_order": idx,
                    }
                ).execute()
        self.audit(case_id, actor_id, "case_created")
        if insert_payload.get("expert_user_id") and actor_id:
            self.audit(case_id, actor_id, "expert_assigned")
        try:
            client_rows = (
                self.client.table("clients")
                .select("full_name")
                .eq("id", client_id)
                .limit(1)
                .execute()
                .data
                or []
            )
            name = None
            if client_rows and isinstance(client_rows[0], dict):
                name = client_rows[0].get("full_name")
            from sfrfr.integrations.yandex_workspace.case_mirror import (
                sync_case_disk_folder_name_safe,
            )

            sync_case_disk_folder_name_safe(case_id, full_name=name)
        except Exception:  # noqa: BLE001
            pass
        return case

    def has_consent(self, case_id: str) -> bool:
        response = (
            self.client.table("consents")
            .select("id")
            .eq("case_id", case_id)
            .eq("version", CURRENT_CONSENT_VERSION)
            .limit(1)
            .execute()
        )
        if response.data:
            return True
        # Один раз на клиента: согласие с другого дела / профиля
        try:
            case_rows = (
                self.client.table("cases")
                .select("client_id")
                .eq("id", case_id)
                .limit(1)
                .execute()
                .data
                or []
            )
            client_id = str((case_rows[0] or {}).get("client_id") or "") if case_rows else ""
            if not client_id:
                return False
            try:
                client_rows = (
                    self.client.table("clients")
                    .select("pdn_consent_version, pdn_consent_accepted_at")
                    .eq("id", client_id)
                    .limit(1)
                    .execute()
                    .data
                    or []
                )
                if client_rows:
                    from sfrfr.services.client_pdn_consent import client_has_pdn_consent

                    if client_has_pdn_consent(client_rows[0]):
                        return True
            except Exception:  # noqa: BLE001
                pass
            sibling_cases = (
                self.client.table("cases")
                .select("id")
                .eq("client_id", client_id)
                .limit(50)
                .execute()
                .data
                or []
            )
            for row in sibling_cases if isinstance(sibling_cases, list) else []:
                sid = str(row.get("id") or "")
                if not sid or sid == case_id:
                    continue
                found = (
                    self.client.table("consents")
                    .select("id")
                    .eq("case_id", sid)
                    .eq("version", CURRENT_CONSENT_VERSION)
                    .limit(1)
                    .execute()
                    .data
                )
                if found:
                    return True
            return False
        except Exception:  # noqa: BLE001
            return False

    def list_consents(self, case_id: str) -> list[dict[str, Any]]:
        return (
            self.client.table("consents")
            .select("*")
            .eq("case_id", case_id)
            .order("accepted_at", desc=True)
            .execute()
            .data
            or []
        )

    def accept_consent(
        self,
        case_id: str,
        *,
        version: str,
        actor_id: str,
        ip: str | None = None,
        user_agent: str | None = None,
        client_id: str | None = None,
        max_user_id: str | None = None,
        text_sha256: str | None = None,
        source: str | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"case_id": case_id, "version": version}
        if ip:
            payload["ip"] = ip
        if user_agent:
            payload["user_agent"] = user_agent
        extended = dict(payload)
        for key, value in (
            ("client_id", client_id),
            ("max_user_id", max_user_id),
            ("text_sha256", text_sha256),
            ("source", source),
            ("evidence", evidence),
        ):
            if value:
                extended[key] = value
        try:
            response = self.client.table("consents").insert(extended).execute()
        except Exception:
            if extended == payload:
                raise
            # Схема до миграции 20260926150000: без колонок доказательства.
            response = self.client.table("consents").insert(payload).execute()
        self.client.table("cases").update({"b2c_status": "consent_accepted"}).eq(
            "id", case_id
        ).eq("b2c_status", "lead").execute()
        self.audit(case_id, actor_id, "consent_accepted")
        try:
            case_rows = (
                self.client.table("cases")
                .select("client_id")
                .eq("id", case_id)
                .limit(1)
                .execute()
                .data
                or []
            )
            client_id = str((case_rows[0] or {}).get("client_id") or "") if case_rows else ""
            if client_id:
                from sfrfr.services.client_pdn_consent import mark_client_pdn_consent

                if version == CURRENT_CONSENT_VERSION or str(version).startswith(
                    "pdn-consent"
                ):
                    mark_client_pdn_consent(client_id=client_id, version=version)
        except Exception:  # noqa: BLE001
            pass
        return response.data[0]

    def list_contract_acceptances(self, case_id: str) -> list[dict[str, Any]]:
        return (
            self.client.table("contract_acceptances")
            .select("*")
            .eq("case_id", case_id)
            .order("accepted_at", desc=True)
            .execute()
            .data
            or []
        )

    def has_contract(self, case_id: str) -> bool:
        """Принимал ли клиент оферту по делу (минимальный признак для work map, B1)."""
        response = (
            self.client.table("contract_acceptances")
            .select("id")
            .eq("case_id", case_id)
            .limit(1)
            .execute()
        )
        return bool(response.data)

    def accept_contract(
        self,
        case_id: str,
        *,
        offer_version: str,
        actor_id: str,
        order_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "case_id": case_id,
            "offer_version": offer_version,
            "acceptance_meta": meta or {},
        }
        if order_id:
            payload["order_id"] = order_id
        response = self.client.table("contract_acceptances").insert(payload).execute()
        self.client.table("cases").update({"b2c_status": "contract_accepted"}).eq(
            "id", case_id
        ).execute()
        self.audit(case_id, actor_id, "contract_accepted")
        try:
            from sfrfr.services.finance_automation import ensure_agreement_draft_invoice

            ensure_agreement_draft_invoice(self, case_id, actor_id)
        except Exception:  # noqa: BLE001 — соглашение важнее черновика счёта
            pass
        try:
            from sfrfr.services.max_bot_invoice import maybe_send_pay_link_after_contract

            maybe_send_pay_link_after_contract(
                repo=self, case_id=case_id, actor_id=actor_id
            )
        except Exception:  # noqa: BLE001
            pass
        return response.data[0]

    def list_orders(self, case_id: str) -> list[dict[str, Any]]:
        return (
            self.client.table("orders")
            .select("*, payments(*)")
            .eq("case_id", case_id)
            .order("created_at", desc=True)
            .execute()
            .data
            or []
        )

    def get_pipeline_draft(self, case_id: str) -> dict[str, Any] | None:
        row = self.get_pipeline_row(case_id)
        if not row:
            return None
        draft = row.get("draft")
        return draft if isinstance(draft, dict) else None

    def clear_pipeline_draft(self, case_id: str) -> None:
        """Удалить текст проекта обращения (draft), остальной snapshot пайплайна сохранить."""
        self.save_pipeline_snapshot(case_id, {"draft": None})

    def get_pipeline_row(self, case_id: str) -> dict[str, Any] | None:
        return self._one_or_none(
            self.client.table("case_pipeline_data")
            .select(
                "findings, draft, error, ocr_texts, analysis_notes, "
                "ils_periods, labor_periods, classifications, updated_at"
            )
            .eq("case_id", case_id)
            .limit(1)
            .execute()
        )

    def get_pipeline_findings(self, case_id: str) -> list[dict[str, Any]]:
        row = self.get_pipeline_row(case_id)
        if not row:
            return []
        findings = row.get("findings") or []
        return findings if isinstance(findings, list) else []

    def get_pipeline_analysis_notes(self, case_id: str) -> str | None:
        row = self.get_pipeline_row(case_id)
        if not row:
            return None
        notes = row.get("analysis_notes")
        return str(notes) if notes else None

    def save_pipeline_snapshot(
        self,
        case_id: str,
        snapshot: dict[str, Any],
        *,
        expected_version: str | None = None,
    ) -> dict[str, Any]:
        """Сохранить snapshot пайплайна атомарно (psycopg FOR UPDATE + CAS).

        Не использовать связку PostgREST get+upsert: она не защищает от гонки с
        date-op. Staff-исправления дат сохраняются merge'ем по period_id.
        Отсутствие ключа periods ≠ запись [].
        """
        from sfrfr.db.period_date_store import PostgresPeriodDateStore

        result = PostgresPeriodDateStore().save_pipeline_snapshot(
            case_id, snapshot, expected_version=expected_version
        )
        if not result.ok:
            raise RuntimeError(
                f"pipeline snapshot rejected: {result.outcome}:{result.detail or ''}"
            )
        row = self.get_pipeline_row(case_id) or {}
        row["case_id"] = case_id
        if result.version_after:
            row["pipeline_version"] = result.version_after
        return row

    @staticmethod
    def snapshot_from_case_context(ctx: Any) -> dict[str, Any]:
        """Собрать payload из CaseContext (локальный оркестратор)."""
        return {
            "ocr_texts": list(getattr(ctx, "ocr_texts", None) or []),
            "classifications": [
                c.model_dump(mode="json") if hasattr(c, "model_dump") else c
                for c in (getattr(ctx, "classifications", None) or [])
            ],
            "ils_periods": list(getattr(ctx, "ils_periods", None) or []),
            "labor_periods": list(getattr(ctx, "labor_periods", None) or []),
            "findings": [
                f.model_dump(mode="json") if hasattr(f, "model_dump") else f
                for f in (getattr(ctx, "findings", None) or [])
            ],
            "analysis_notes": getattr(ctx, "analysis_notes", None),
            "draft": (
                ctx.draft.model_dump(mode="json")
                if getattr(ctx, "draft", None) is not None and hasattr(ctx.draft, "model_dump")
                else getattr(ctx, "draft", None)
            ),
            "error": getattr(ctx, "error", None),
        }

    def list_checklist(self, case_id: str) -> list[dict[str, Any]]:
        return (
            self.client.table("checklist_items")
            .select("*")
            .eq("case_id", case_id)
            .order("sort_order")
            .execute()
            .data
            or []
        )

    def list_documents(self, case_id: str) -> list[dict[str, Any]]:
        return (
            self.client.table("documents")
            .select(
                "id, storage_path, doc_type, created_at, content_preview, document_group_id, "
                "page_index, page_order, upload_batch_id, ingest_status, progress_percent, "
                "current_stage, progress_message, placement_suggestion, requirement_code, "
                "client_declared_signed, antivirus_status, ingest_review_required, "
                "ingest_artifact_path, checksum_sha256, local_path"
            )
            .eq("case_id", case_id)
            .order("created_at", desc=True)
            .execute()
            .data
            or []
        )

    def request_pipeline_run(self, case_id: str, actor_id: str) -> dict[str, Any]:
        """Клиент/сотрудник: запросить проверку (единая семантика ТЗ-09)."""
        from sfrfr.services.message_dedupe import required_docs_missing

        case = self._case(case_id)
        if case is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
        missing = required_docs_missing(case)
        if missing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Для диагностики не хватает: {', '.join(missing)}",
            )
        docs = case.get("documents") or []
        status_now = case.get("pipeline_status") or "intake"
        message = "Проверка запрошена — дело уже у специалиста."
        if docs and status_now == "intake":
            self.update_case_status(case_id, "documents_received", actor_id)
            message = "Документы приняты, проверка запрошена."
        elif status_now in ("documents_received", "ocr_done", "classified", "extracted", "audited"):
            # Клиентский запрос продвигает к human_review, если ещё не там.
            if status_now != "human_review":
                self.update_case_status(case_id, "human_review", actor_id)
                message = "Дело передано на проверку специалисту."
        self.audit(case_id, actor_id, "pipeline_run_requested")
        refreshed = self._case(case_id) or case
        return {
            "ok": True,
            "message": message,
            "pipeline_status": refreshed.get("pipeline_status"),
            "findings": self.get_pipeline_findings(case_id),
            "analysis_notes": self.get_pipeline_analysis_notes(case_id),
            "draft": self.get_pipeline_draft(case_id),
        }

    def get_result_evidence(self, case_id: str) -> dict[str, Any] | None:
        rows = (
            self.client.table("result_evidence")
            .select("*")
            .eq("case_id", case_id)
            .order("confirmed_at", desc=True)
            .limit(1)
            .execute()
            .data
            or []
        )
        return rows[0] if rows else None

    def unread_staff_messages(self, case_id: str, user_id: str) -> int:
        _ = user_id
        query = (
            self.client.table("case_messages")
            .select("id", count="exact")
            .eq("case_id", case_id)
            .in_("author_kind", ["staff", "system", "expert", "operator"])
            .is_("read_at_client", "null")
        )
        response = query.execute()
        if response.count is not None:
            return int(response.count)
        return len(response.data or [])

    @staticmethod
    def next_client_action(case: dict[str, Any]) -> str | None:
        items = case.get("checklist_items") or []
        open_items = [
            item
            for item in items
            if item.get("status") not in ("done", "cancelled")
        ]
        open_items.sort(key=lambda item: (item.get("sort_order") or 0, item.get("title") or ""))
        client_owned = [item for item in open_items if item.get("owner") == "client"]
        chosen = client_owned[0] if client_owned else (open_items[0] if open_items else None)
        return str(chosen["title"]) if chosen and chosen.get("title") else None

    @staticmethod
    def required_document_items(case: dict[str, Any]) -> list[dict[str, Any]]:
        items = case.get("checklist_items") or []
        return [
            item
            for item in items
            if item.get("item_type") == "document"
            and item.get("owner") == "client"
            and item.get("status") not in ("done", "cancelled")
            and item.get("is_required_now", True) is not False
        ]

    def list_case_scenarios(self, case_id: str) -> list[dict[str, Any]]:
        return (
            self.client.table("case_scenarios")
            .select("*")
            .eq("case_id", case_id)
            .eq("active", True)
            .execute()
            .data
            or []
        )

    def set_case_scenarios(
        self,
        case_id: str,
        scenario_codes: set[str],
        *,
        source: str = "client",
        actor_id: str | None = None,
    ) -> list[dict[str, Any]]:
        existing = (
            self.client.table("case_scenarios")
            .select("scenario_code")
            .eq("case_id", case_id)
            .execute()
            .data
            or []
        )
        existing_codes = {str(r["scenario_code"]) for r in existing}
        for code in scenario_codes - existing_codes:
            self.client.table("case_scenarios").insert(
                {
                    "case_id": case_id,
                    "scenario_code": code,
                    "source": source,
                    "active": True,
                }
            ).execute()
        for code in existing_codes - scenario_codes:
            self.client.table("case_scenarios").update({"active": False}).eq(
                "case_id", case_id
            ).eq("scenario_code", code).execute()
        if actor_id:
            self.audit(case_id, actor_id, "case_scenarios_updated")
        return self.list_case_scenarios(case_id)

    def create_document_requirement(
        self,
        case_id: str,
        *,
        title: str,
        requirement_code: str,
        category: str,
        actor_id: str,
        reason_for_request: str | None = None,
        scenario_code: str | None = None,
        consent_required: bool = False,
        is_required_now: bool = True,
        period_from: str | None = None,
        period_to: str | None = None,
        sort_order: int = 50,
    ) -> dict[str, Any]:
        from datetime import UTC, datetime

        payload: dict[str, Any] = {
            "case_id": case_id,
            "title": title,
            "item_type": "document",
            "owner": "client",
            "status": "open",
            "sort_order": sort_order,
            "requirement_code": requirement_code,
            "category": category,
            "is_required_now": is_required_now,
            "consent_required": consent_required,
            "requested_by": actor_id,
            "requested_at": datetime.now(UTC).isoformat(),
        }
        if reason_for_request:
            payload["reason_for_request"] = reason_for_request
        if scenario_code:
            payload["scenario_code"] = scenario_code
        if period_from:
            payload["period_from"] = period_from
        if period_to:
            payload["period_to"] = period_to
        response = self.client.table("checklist_items").insert(payload).execute()
        self.audit(case_id, actor_id, f"document_requirement:{requirement_code}")
        return response.data[0]

    def bank_statement_requested(self, case: dict[str, Any]) -> bool:
        for item in case.get("checklist_items") or []:
            if str(item.get("requirement_code") or "") == "bank_statement_limited":
                if item.get("status") not in ("done", "cancelled"):
                    return True
        return False

    def list_audit(self, case_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        return (
            self.client.table("access_audit")
            .select("*")
            .eq("case_id", case_id)
            .order("at", desc=True)
            .limit(limit)
            .execute()
            .data
            or []
        )

    def list_all_orders(self) -> list[dict[str, Any]]:
        return (
            self.client.table("orders")
            .select("*, payments(*), cases(id, b2c_status, pipeline_status)")
            .order("created_at", desc=True)
            .execute()
            .data
            or []
        )

    def create_order(
        self,
        case_id: str,
        *,
        package_code: str,
        amount_rub: float,
        status_value: str,
        actor_id: str | None = None,
        due_at: str | None = None,
        service_label: str | None = None,
        invoice_status: str | None = None,
    ) -> dict[str, Any]:
        from postgrest.exceptions import APIError

        from sfrfr.services.staff_finance import invoice_number_from_id

        try:
            response = (
                self.client.table("orders")
                .insert(
                    {
                        "case_id": case_id,
                        "package_code": package_code,
                        "amount_rub": amount_rub,
                        "status": status_value,
                    }
                )
                .execute()
            )
        except APIError as exc:
            # orders_one_open_docs_per_case_uidx — гонка двух POST DOCS.
            if str(getattr(exc, "code", "")) == "23505":
                raise DocsOrderSlotConflict(
                    "Счёт на подготовку первичных обращений уже есть"
                ) from exc
            raise
        row = response.data[0]
        oid = str(row.get("id") or "")
        extra: dict[str, Any] = {}
        if oid:
            extra["invoice_number"] = invoice_number_from_id(oid)
        if due_at:
            extra["due_at"] = due_at
        if service_label:
            extra["service_label"] = service_label
        if invoice_status:
            extra["invoice_status"] = invoice_status
        elif status_value == "draft":
            extra["invoice_status"] = "draft"
        if extra and oid:
            try:
                updated = self.client.table("orders").update(extra).eq("id", oid).execute()
                if updated.data:
                    row = updated.data[0]
            except Exception:  # noqa: BLE001 — колонки finance появятся после миграции
                pass
        self.audit(case_id, actor_id, f"order_created:{package_code}")
        try:
            self.append_finance_audit(
                order_id=oid,
                case_id=case_id,
                actor_id=actor_id,
                action="order_created",
                payload={
                    "package_code": package_code,
                    "amount_rub": amount_rub,
                    "status": status_value,
                },
            )
        except Exception:  # noqa: BLE001
            pass
        return row

    def get_order_by_id(self, order_id: str) -> dict[str, Any] | None:
        return self._one_or_none(
            self.client.table("orders")
            .select("*, payments(*)")
            .eq("id", order_id)
            .limit(1)
            .execute()
        )

    def update_order_fields(
        self,
        order_id: str,
        *,
        case_id: str,
        actor_id: str | None,
        action: str,
        fields: dict[str, Any],
        audit_payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        response = self.client.table("orders").update(fields).eq("id", order_id).execute()
        row = response.data[0] if response.data else {"id": order_id, **fields}
        self.audit(case_id, actor_id, action)
        self.append_finance_audit(
            order_id=order_id,
            case_id=case_id,
            actor_id=actor_id,
            action=action,
            payload=audit_payload or fields,
        )
        return row

    def append_finance_audit(
        self,
        *,
        order_id: str,
        case_id: str,
        actor_id: str | None,
        action: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        uid, suffix = coerce_audit_actor(actor_id)
        meta = dict(payload or {})
        if suffix and actor_id:
            meta.setdefault("actor_token", str(actor_id).strip())
        self.client.table("finance_audit").insert(
            {
                "order_id": order_id,
                "case_id": case_id,
                "actor_id": uid,
                "action": f"{action}{suffix}",
                "payload": meta,
            }
        ).execute()

    def list_finance_audit(self, order_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        return (
            self.client.table("finance_audit")
            .select("id, action, payload, actor_id, at")
            .eq("order_id", order_id)
            .order("at", desc=True)
            .limit(limit)
            .execute()
            .data
            or []
        )

    def get_order(self, case_id: str, order_id: str) -> dict[str, Any] | None:
        return self._one_or_none(
            self.client.table("orders")
            .select("*, payments(*)")
            .eq("id", order_id)
            .eq("case_id", case_id)
            .limit(1)
            .execute()
        )

    # Статусы платежей ЮKassa, после которых платёж больше не активен.
    _TERMINAL_PAYMENT_STATUSES = frozenset(
        {"succeeded", "paid", "canceled", "cancelled", "failed", "expired", "refunded"}
    )

    def find_active_payment(self, order_id: str) -> dict[str, Any] | None:
        """Последний не завершённый платёж заказа (защита от дубля при /pay, B1).

        Сортировка по id (uuid), а не по created_at: миграция
        20260915090000_payments_one_active_per_order.sql добавляет created_at,
        но код обязан корректно работать и на окружениях, где она ещё не
        применена (иначе guard падает 500 вместо 409).
        """
        rows = (
            self.client.table("payments")
            .select("*")
            .eq("order_id", order_id)
            .order("id", desc=True)
            .limit(25)
            .execute()
            .data
            or []
        )
        for row in rows:
            if str(row.get("status") or "").lower() not in self._TERMINAL_PAYMENT_STATUSES:
                return row
        return None

    def create_payment_reservation(
        self,
        *,
        order_id: str,
        case_id: str,
        actor_id: str | None,
    ) -> dict[str, Any]:
        """Атомарно захватить слот активного платежа заказа (reservation-row).

        Вставляет payments(order_id, status='pending', provider_payment_id=NULL)
        ДО вызова провайдера: partial unique index
        payments_one_active_per_order_uidx гарантирует максимум один active
        payment на заказ независимо от числа воркеров.

        Возвращает строку reservation; при unique conflict (23505) бросает
        PaymentSlotConflict — вызывающий код отвечает 409 без provider call.
        """
        from postgrest.exceptions import APIError

        try:
            response = (
                self.client.table("payments")
                .insert(
                    {
                        "order_id": order_id,
                        "provider": "yookassa",
                        "provider_payment_id": None,
                        "status": "pending",
                    }
                )
                .execute()
            )
        except APIError as exc:
            if str(getattr(exc, "code", "")) == "23505":
                raise PaymentSlotConflict(
                    "active payment already exists for order"
                ) from exc
            raise
        row = response.data[0]
        self.audit(case_id, actor_id, "payment_reservation_created:yookassa")
        return row

    def update_payment_reservation(
        self,
        payment_id: str,
        *,
        provider_payment_id: str,
        status_value: str,
    ) -> dict[str, Any] | None:
        """Привязать ответ провайдера к созданной reservation-row."""
        response = (
            self.client.table("payments")
            .update(
                {
                    "provider_payment_id": provider_payment_id,
                    "status": status_value,
                }
            )
            .eq("id", payment_id)
            .execute()
        )
        return response.data[0] if response.data else None

    def mark_payment_failed(self, payment_id: str) -> dict[str, Any] | None:
        """Пометить reservation терминальной: слот освобождается для повторной попытки."""
        response = (
            self.client.table("payments")
            .update({"status": "failed"})
            .eq("id", payment_id)
            .execute()
        )
        return response.data[0] if response.data else None

    def _bind_reservation(
        self,
        *,
        order_id: str,
        provider_payment_id: str,
        status_value: str,
        allow_stale_rebind: bool = False,
    ) -> dict[str, Any] | None:
        """Привязать provider_payment_id к reservation / stale pending заказа.

        1) reservation с provider_payment_id IS NULL (webhook раньше ответа /pay);
        2) при allow_stale_rebind — active unpaid с другим provider id
           (клиент оплатил новую ссылку, в БД остался pending старой).
        Уже paid/succeeded не перепривязываем.
        """
        candidates = (
            self.client.table("payments")
            .select("*")
            .eq("order_id", order_id)
            .is_("provider_payment_id", "null")
            .order("id", desc=True)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not candidates and allow_stale_rebind:
            active = self.find_active_payment(order_id)
            if active:
                existing = str(active.get("provider_payment_id") or "")
                status_l = str(active.get("status") or "").lower()
                if (
                    status_l not in ("succeeded", "paid")
                    and existing != provider_payment_id
                ):
                    candidates = [active]
        if not candidates:
            return None
        target = candidates[0]
        response = (
            self.client.table("payments")
            .update(
                {
                    "provider_payment_id": provider_payment_id,
                    "status": status_value,
                }
            )
            .eq("id", target["id"])
            .execute()
        )
        return response.data[0] if response.data else None

    def create_payment_record(
        self,
        *,
        order_id: str,
        case_id: str,
        provider: str,
        provider_payment_id: str,
        status_value: str,
        actor_id: str | None,
        fiscal_status: str | None = None,
    ) -> dict[str, Any]:
        from postgrest.exceptions import APIError

        try:
            response = (
                self.client.table("payments")
                .insert(
                    {
                        "order_id": order_id,
                        "provider": provider,
                        "provider_payment_id": provider_payment_id,
                        "status": status_value,
                        "fiscal_status": fiscal_status,
                    }
                )
                .execute()
            )
        except APIError as exc:
            if str(getattr(exc, "code", "")) == "23505":
                raise PaymentSlotConflict(
                    "active payment already exists for order"
                ) from exc
            raise
        self.audit(case_id, actor_id, f"payment_created:{provider}")
        return response.data[0]

    def apply_provider_payment(
        self,
        *,
        provider_payment_id: str,
        status_value: str,
        order_id: str | None = None,
        paid: bool = False,
        fiscal_status: str | None = None,
        package_code: str | None = None,
        case_id: str | None = None,
    ) -> dict[str, Any]:
        """Обновить платёж по webhook провайдера; при paid — статус заказа и b2c."""
        from datetime import UTC, datetime

        query = (
            self.client.table("payments")
            .select("*, orders(id, case_id, status, package_code)")
            .eq("provider_payment_id", provider_payment_id)
        )
        if order_id:
            query = query.eq("order_id", order_id)
        rows = query.limit(1).execute().data or []
        marking_paid = bool(paid or status_value in ("succeeded", "paid"))
        if not rows and order_id:
            # Webhook пришёл раньше ответа /pay (reservation ещё без
            # provider_payment_id). Пробуем привязать существующую reservation,
            # иначе — создать запись с обработкой unique conflict.
            # При succeeded: ещё и stale pending с другим provider id.
            # status в bind оставляем pending, чтобы ниже newly_paid=True.
            bind_status = "pending" if marking_paid else status_value
            bound = self._bind_reservation(
                order_id=order_id,
                provider_payment_id=provider_payment_id,
                status_value=bind_status,
                allow_stale_rebind=marking_paid,
            )
            if not bound:
                order_row = self.get_order_by_id(order_id)
                if order_row:
                    resolved = str(case_id or order_row.get("case_id") or "")
                    try:
                        self.create_payment_record(
                            order_id=order_id,
                            case_id=resolved,
                            provider="yookassa",
                            provider_payment_id=provider_payment_id,
                            status_value="pending",
                            actor_id=None,
                        )
                    except PaymentSlotConflict:
                        # Уже есть активный платёж заказа — привязываем его.
                        self._bind_reservation(
                            order_id=order_id,
                            provider_payment_id=provider_payment_id,
                            status_value=bind_status,
                            allow_stale_rebind=marking_paid,
                        )
            rows = query.limit(1).execute().data or []
        if not rows:
            raise HTTPException(status_code=404, detail="payment not found")
        row = rows[0]
        already_paid = str(row.get("status") or "") in ("succeeded", "paid")
        newly_paid = marking_paid and not already_paid
        updates: dict[str, Any] = {"status": status_value}
        if fiscal_status is not None:
            updates["fiscal_status"] = fiscal_status
        if marking_paid:
            updates["paid_at"] = datetime.now(UTC).isoformat()
            updates["status"] = "succeeded"
        response = (
            self.client.table("payments").update(updates).eq("id", row["id"]).execute()
        )
        order = row.get("orders") or {}
        resolved_case_id = str(case_id or order.get("case_id") or "")
        oid = str(order.get("id") or row.get("order_id") or "")
        code = str(package_code or order.get("package_code") or "")
        if marking_paid and oid:
            self.client.table("orders").update({"status": "paid"}).eq("id", oid).execute()
            if resolved_case_id and newly_paid:
                self.audit(resolved_case_id, None, f"payment_succeeded:{provider_payment_id}")
                try:
                    from sfrfr.services.case_chat_payment import mark_payment_nudge_converted

                    mark_payment_nudge_converted(
                        case_id=resolved_case_id,
                        order_id=oid,
                        payment_id=str(row.get("id") or "") or None,
                    )
                except Exception:  # noqa: BLE001
                    pass
                b2c = None
                if code == "DIAG":
                    b2c = "diagnostic_paid"
                elif code == "ACCOMP":
                    b2c = "service_paid"
                elif code in ("SF_LUMP", "SF_MONTH"):
                    b2c = "success_fee_paid"
                if b2c:
                    self.client.table("cases").update({"b2c_status": b2c}).eq(
                        "id", resolved_case_id
                    ).execute()
                try:
                    from sfrfr.services.finance_automation import on_order_fully_paid

                    on_order_fully_paid(
                        self, resolved_case_id, code, actor_id=None
                    )
                except Exception:  # noqa: BLE001 — оплата уже учтена
                    pass
        payment_out = response.data[0] if response.data else row
        return {
            "payment": payment_out,
            "newly_paid": newly_paid,
            "case_id": resolved_case_id,
            "order_id": oid,
            "package_code": code,
            "provider_payment_id": provider_payment_id,
        }

    def list_succeeded_payments_for_reconcile(
        self,
        *,
        now: datetime | None = None,
        window_hours: int = 48,
        grace_minutes: int = 2,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Paid за окно без fiscal_status=registered (SFRFR-93).

        Границы окна и fiscal NULL — в PostgREST; Python-фильтр — страховка.
        now() процесса для границ (±сек); lease/TTL — только SQL (см. дизайн).
        """
        from sfrfr.services.fiscal_reconcile import (
            FISCAL_STATUS_OR,
            RECONCILE_PAYMENT_COLUMNS,
            filter_reconcile_candidates,
            reconcile_window_or_filter,
        )

        now_dt = now or datetime.now(UTC)
        window_or = reconcile_window_or_filter(
            now=now_dt, window_hours=window_hours, grace_minutes=grace_minutes
        )
        # Два .or_(): postgrest params.add → два query-param `or`, PostgREST AND.
        # nullsfirst: paid_at NULL (fallback created_at) не отсекаются limit'ом.
        rows = (
            self.client.table("payments")
            .select(RECONCILE_PAYMENT_COLUMNS)
            .eq("status", "succeeded")
            .not_.is_("provider_payment_id", "null")
            .or_(FISCAL_STATUS_OR)
            .or_(window_or)
            .order("paid_at", desc=False, nullsfirst=True)
            .order("created_at", desc=False)
            .limit(limit)
            .execute()
            .data
            or []
        )
        return filter_reconcile_candidates(
            list(rows),
            now=now_dt,
            window_hours=window_hours,
            grace_minutes=grace_minutes,
        )

    def list_payments_for_stale_fiscal_alert(
        self,
        *,
        alert_since: datetime,
        now: datetime | None = None,
        window_hours: int = 48,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Алерт «48 ч без чека» с нижней границей ALERT_SINCE (SFRFR-93)."""
        from sfrfr.services.fiscal_reconcile import (
            FISCAL_STATUS_OR,
            RECONCILE_PAYMENT_COLUMNS,
            filter_stale_alert_candidates,
            stale_alert_or_filter,
        )

        now_dt = now or datetime.now(UTC)
        age_or = stale_alert_or_filter(
            now=now_dt, alert_since=alert_since, window_hours=window_hours
        )
        rows = (
            self.client.table("payments")
            .select(RECONCILE_PAYMENT_COLUMNS)
            .eq("status", "succeeded")
            .not_.is_("provider_payment_id", "null")
            .is_("reconcile_alerted_at", "null")
            .or_(FISCAL_STATUS_OR)
            .or_(age_or)
            .order("paid_at", desc=False, nullsfirst=True)
            .order("created_at", desc=False)
            .limit(limit)
            .execute()
            .data
            or []
        )
        return filter_stale_alert_candidates(
            list(rows),
            now=now_dt,
            alert_since=alert_since,
            window_hours=window_hours,
        )

    def try_fiscal_reconcile_lease(
        self,
        payment_id: str,
        *,
        lease_secs: int = 120,
    ) -> dict[str, Any] | None:
        """Условный lease: last_reconcile_at = now() БД. 0 rows → занято."""
        from sfrfr.services.fiscal_reconcile import LEASE_SECS

        secs = lease_secs if lease_secs > 0 else LEASE_SECS
        rows = (
            self.client.rpc(
                "try_fiscal_reconcile_lease",
                {"p_payment_id": payment_id, "p_lease_secs": secs},
            )
            .execute()
            .data
            or []
        )
        return rows[0] if rows else None

    def fiscal_reconcile_ttl_alive(self, payment_id: str) -> bool:
        """TTL Idempotence-Key жив — только SQL now()."""
        raw = (
            self.client.rpc(
                "fiscal_reconcile_ttl_alive",
                {"p_payment_id": payment_id},
            )
            .execute()
            .data
        )
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, list) and raw:
            return bool(raw[0])
        return bool(raw)

    def get_payment_reconcile_payload(self, payment_id: str) -> dict[str, Any] | None:
        rows = (
            self.client.table("payments")
            .select("id, reconcile_post_payload, reconcile_attempts, reconcile_last_outcome")
            .eq("id", payment_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        return rows[0] if rows else None

    def mark_fiscal_reconcile_post_started(
        self,
        payment_id: str,
        *,
        attempts: int,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        rows = (
            self.client.rpc(
                "mark_fiscal_reconcile_post_started",
                {
                    "p_payment_id": payment_id,
                    "p_attempts": attempts,
                    "p_payload": payload,
                },
            )
            .execute()
            .data
            or []
        )
        return rows[0] if rows else None

    def update_payment_reconcile_fields(
        self,
        payment_id: str,
        fields: dict[str, Any],
    ) -> None:
        if not fields:
            return
        self.client.table("payments").update(fields).eq("id", payment_id).execute()

    def claim_fiscal_reconcile_alert(self, payment_id: str) -> dict[str, Any] | None:
        rows = (
            self.client.rpc(
                "claim_fiscal_reconcile_alert",
                {"p_payment_id": payment_id},
            )
            .execute()
            .data
            or []
        )
        return rows[0] if rows else None

    def reset_fiscal_reconcile_alert(self, payment_id: str) -> None:
        """CLI: alerted_at + attempts + streak + payload вместе."""
        self.client.table("payments").update(
            {
                "reconcile_alerted_at": None,
                "reconcile_attempts": 0,
                "reconcile_pre_error_streak": 0,
                "reconcile_post_payload": None,
            }
        ).eq("id", payment_id).execute()

    def upsert_checklist_item(
        self,
        case_id: str,
        *,
        title: str,
        item_type: str,
        owner: str,
        actor_id: str | None = None,
        due_at: str | None = None,
        note: str | None = None,
        sort_order: int = 0,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "case_id": case_id,
            "title": title,
            "item_type": item_type,
            "owner": owner,
            "sort_order": sort_order,
            "status": "open",
        }
        if due_at:
            payload["due_at"] = due_at
        if note:
            payload["note"] = note
        response = self.client.table("checklist_items").insert(payload).execute()
        self.audit(case_id, actor_id, "checklist_item_created")
        return response.data[0]

    def update_checklist_item(
        self,
        case_id: str,
        item_id: str,
        *,
        actor_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        response = (
            self.client.table("checklist_items")
            .update(updates)
            .eq("id", item_id)
            .eq("case_id", case_id)
            .execute()
        )
        if not response.data:
            raise HTTPException(status_code=404, detail="checklist item not found")
        self.audit(case_id, actor_id, "checklist_item_updated")
        return response.data[0]

    def update_next_action(
        self,
        case_id: str,
        actor_id: str | None,
        *,
        next_action: str | None = None,
        next_action_at: str | None = None,
        waiting_on: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if next_action is not None:
            payload["next_action"] = next_action.strip() or None
        if next_action_at is not None:
            payload["next_action_at"] = next_action_at or None
        if waiting_on is not None:
            payload["waiting_on"] = waiting_on
        if not payload:
            case = self._case(case_id)
            if case is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
            return case
        response = (
            self.client.table("cases").update(payload).eq("id", case_id).execute()
        )
        if not response.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
        self.audit(case_id, actor_id, "next_action_updated")
        return response.data[0]

    def update_archive_prep(
        self,
        case_id: str,
        actor_id: str | None,
        *,
        archive_prep_status: str | None = None,
        archive_tariff: str | None = None,
        archive_successor: str | None = None,
        archive_target: str | None = None,
        archive_followup_at: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if archive_prep_status is not None:
            payload["archive_prep_status"] = archive_prep_status.strip() or None
        if archive_tariff is not None:
            payload["archive_tariff"] = archive_tariff.strip() or None
        if archive_successor is not None:
            payload["archive_successor"] = archive_successor.strip() or None
        if archive_target is not None:
            payload["archive_target"] = archive_target.strip() or None
        if archive_followup_at is not None:
            payload["archive_followup_at"] = archive_followup_at or None
        if not payload:
            case = self._case(case_id)
            if case is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
            return case
        response = (
            self.client.table("cases").update(payload).eq("id", case_id).execute()
        )
        if not response.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
        self.audit(case_id, actor_id, "archive_prep_updated")
        return response.data[0]

    def close_case(
        self,
        case_id: str,
        actor_id: str,
        *,
        outcome: str,
        loss_reason: str | None = None,
    ) -> dict[str, Any]:
        """Закрыть дело: success → closed без loss; lost → closed + loss_reason."""
        from datetime import UTC, datetime

        from sfrfr.services.sales_board import LOSS_REASON_VALUES

        outcome_norm = (outcome or "").strip().lower()
        if outcome_norm not in {"success", "lost"}:
            raise HTTPException(status_code=400, detail="outcome must be success|lost")
        reason = (loss_reason or "").strip() or None
        if outcome_norm == "lost":
            if not reason or reason not in LOSS_REASON_VALUES:
                raise HTTPException(status_code=400, detail="loss_reason_required")
        else:
            reason = None
        payload = {
            "b2c_status": "closed",
            "loss_reason": reason,
            "closed_at": datetime.now(UTC).isoformat(),
            "waiting_on": "none",
            "next_action": "Закрыто" if outcome_norm == "success" else f"Отказ: {reason}",
        }
        response = (
            self.client.table("cases").update(payload).eq("id", case_id).execute()
        )
        if not response.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
        self.audit(
            case_id,
            actor_id,
            f"case_closed:{outcome_norm}" + (f":{reason}" if reason else ""),
        )
        return response.data[0]

    def update_case_flags(
        self,
        case_id: str,
        actor_id: str,
        *,
        is_test: bool,
    ) -> dict[str, Any]:
        response = (
            self.client.table("cases")
            .update({"is_test": is_test})
            .eq("id", case_id)
            .execute()
        )
        if not response.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="case not found")
        self.audit(case_id, actor_id, f"is_test:{is_test}")
        return response.data[0]

    def assign_expert(
        self, case_id: str, expert_user_id: str | None, actor_id: str
    ) -> dict[str, Any]:
        response = (
            self.client.table("cases")
            .update({"expert_user_id": expert_user_id})
            .eq("id", case_id)
            .execute()
        )
        if not response.data:
            raise HTTPException(status_code=404, detail="case not found")
        self.audit(case_id, actor_id, "expert_assigned")
        return response.data[0]

    def assign_unassigned_expert(self, expert_user_id: str, actor_id: str) -> int:
        """Проставить expert_user_id всем делам без ответственного."""
        try:
            expert_uuid = str(UUID(expert_user_id.strip()))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid expert_user_id") from exc
        response = (
            self.client.table("cases")
            .update({"expert_user_id": expert_uuid})
            .is_("expert_user_id", "null")
            .execute()
        )
        rows = response.data or []
        for row in rows:
            case_id = str(row.get("id") or "")
            if case_id:
                self.audit(case_id, actor_id, "expert_assigned")
        return len(rows)

    def confirm_result(
        self,
        case_id: str,
        *,
        actor_id: str,
        monthly_before_rub: float,
        monthly_after_rub: float,
        lump_sum_rub: float,
        result_effective_at: str | None,
    ) -> dict[str, Any]:
        from datetime import UTC, datetime

        existing = self.get_result_evidence(case_id)
        payload: dict[str, Any] = {
            "case_id": case_id,
            "monthly_before_rub": monthly_before_rub,
            "monthly_after_rub": monthly_after_rub,
            "lump_sum_rub": lump_sum_rub,
            "confirmed_by": actor_id,
            "confirmed_at": datetime.now(UTC).isoformat(),
        }
        if result_effective_at:
            payload["result_effective_at"] = result_effective_at
        if existing:
            response = (
                self.client.table("result_evidence")
                .update(payload)
                .eq("id", existing["id"])
                .execute()
            )
        else:
            response = self.client.table("result_evidence").insert(payload).execute()
        self.client.table("cases").update({"b2c_status": "result_confirmed"}).eq(
            "id", case_id
        ).execute()
        self.audit(case_id, actor_id, "result_confirmed")
        return response.data[0]

    def save_knowledge_feedback(
        self,
        case_id: str,
        *,
        actor_id: str,
        what_worked: str | None,
        documents_note: str | None,
        sfr_outcome: str | None,
        quality: str,
    ) -> dict[str, Any]:
        response = (
            self.client.table("case_knowledge_feedback")
            .insert(
                {
                    "case_id": case_id,
                    "author_user_id": actor_id,
                    "what_worked": what_worked,
                    "documents_note": documents_note,
                    "sfr_outcome": sfr_outcome,
                    "quality": quality,
                }
            )
            .execute()
        )
        self.audit(case_id, actor_id, f"knowledge_feedback:{quality}")
        return response.data[0]

    def list_staff_roles(self) -> list[dict[str, Any]]:
        return (
            self.client.table("staff_roles").select("*").order("created_at").execute().data or []
        )

    def upsert_staff_role(self, user_id: str, role: str, actor_id: str) -> dict[str, Any]:
        response = (
            self.client.table("staff_roles")
            .upsert({"user_id": user_id, "role": role})
            .execute()
        )
        self.audit(user_id, actor_id, f"staff_role_upsert:{role}")
        return response.data[0]

    def list_analytics_cases(self, principal: Principal) -> list[dict[str, Any]]:
        """Дела для аналитики без ПДн клиента (только агрегаты на сервере)."""
        # paid_at живёт в payments: embed orders.paid_at роняет PostgREST (колонки нет).
        select_full = (
            "id, pipeline_status, b2c_status, segment, region_bucket, problem_type, "
            "created_at, first_contact_at, expert_user_id, "
            "clients(preferred_channel, max_user_id, user_id), "
            "checklist_items(id), documents(id), consents(id), "
            "orders(package_code, status, amount_rub, created_at), "
            "result_evidence(monthly_before_rub, monthly_after_rub, lump_sum_rub)"
        )
        select_min = (
            "id, pipeline_status, b2c_status, segment, region_bucket, problem_type, "
            "created_at, first_contact_at, expert_user_id, "
            "clients(preferred_channel, max_user_id, user_id), "
            "orders(package_code, status, amount_rub, created_at)"
        )
        query = self.client.table("cases").select(select_full)
        if principal.role is StaffRole.EXPERT:
            query = query.eq("expert_user_id", principal.user_id)
        try:
            return query.order("created_at", desc=True).execute().data or []
        except Exception:  # noqa: BLE001 — запасной select без consents/result_evidence
            query = self.client.table("cases").select(select_min)
            if principal.role is StaffRole.EXPERT:
                query = query.eq("expert_user_id", principal.user_id)
            return query.order("created_at", desc=True).execute().data or []

    def anonymized_analytics_rows(self) -> list[dict[str, Any]]:
        """Legacy export rows (service role, все дела)."""
        from sfrfr.services.admin_analytics import case_to_analytics_row

        cases = (
            self.client.table("cases")
            .select(
                "id, pipeline_status, b2c_status, segment, region_bucket, problem_type, "
                "created_at, first_contact_at, expert_user_id, "
                "clients(preferred_channel, max_user_id, user_id), "
                "checklist_items(id), documents(id), consents(id), "
                "orders(package_code, status, amount_rub), "
                "result_evidence(monthly_before_rub, monthly_after_rub, lump_sum_rub)"
            )
            .order("created_at", desc=True)
            .execute()
            .data
            or []
        )
        return [case_to_analytics_row(case) for case in cases]

    def get_submission_report_by_idempotency(
        self, idempotency_key: str
    ) -> dict[str, Any] | None:
        return self._one_or_none(
            self.client.table("case_submission_reports")
            .select("*")
            .eq("idempotency_key", idempotency_key)
            .limit(1)
            .execute()
        )

    def list_submission_reports(self, case_id: str) -> list[dict[str, Any]]:
        return (
            self.client.table("case_submission_reports")
            .select("*")
            .eq("case_id", case_id)
            .order("created_at", desc=True)
            .execute()
            .data
            or []
        )

    def latest_submission_report(
        self, case_id: str, *, kind: str | None = None
    ) -> dict[str, Any] | None:
        q = (
            self.client.table("case_submission_reports")
            .select("*")
            .eq("case_id", case_id)
        )
        if kind:
            q = q.eq("kind", kind)
        return self._one_or_none(q.order("created_at", desc=True).limit(1).execute())

    def insert_submission_report(self, row: dict[str, Any]) -> dict[str, Any]:
        existing = self.get_submission_report_by_idempotency(
            str(row.get("idempotency_key") or "")
        )
        if existing:
            return existing
        data = (
            self.client.table("case_submission_reports")
            .insert(row)
            .execute()
            .data
            or []
        )
        if data:
            return data[0]
        found = self.get_submission_report_by_idempotency(
            str(row.get("idempotency_key") or "")
        )
        if found:
            return found
        raise RuntimeError("case_submission_reports insert returned no row")

    def get_follow_up_event_by_idempotency(
        self, idempotency_key: str
    ) -> dict[str, Any] | None:
        return self._one_or_none(
            self.client.table("case_follow_up_events")
            .select("*")
            .eq("idempotency_key", idempotency_key)
            .limit(1)
            .execute()
        )

    def list_follow_up_events(self, case_id: str) -> list[dict[str, Any]]:
        return (
            self.client.table("case_follow_up_events")
            .select("*")
            .eq("case_id", case_id)
            .order("created_at", desc=True)
            .execute()
            .data
            or []
        )

    def insert_follow_up_event(self, row: dict[str, Any]) -> dict[str, Any]:
        existing = self.get_follow_up_event_by_idempotency(
            str(row.get("idempotency_key") or "")
        )
        if existing:
            return existing
        data = (
            self.client.table("case_follow_up_events").insert(row).execute().data or []
        )
        if data:
            return data[0]
        found = self.get_follow_up_event_by_idempotency(
            str(row.get("idempotency_key") or "")
        )
        if found:
            return found
        raise RuntimeError("case_follow_up_events insert returned no row")

    def get_response_review_by_idempotency(
        self, idempotency_key: str
    ) -> dict[str, Any] | None:
        return self._one_or_none(
            self.client.table("case_response_reviews")
            .select("*")
            .eq("idempotency_key", idempotency_key)
            .limit(1)
            .execute()
        )

    def get_response_review(self, review_id: str) -> dict[str, Any] | None:
        return self._one_or_none(
            self.client.table("case_response_reviews")
            .select("*")
            .eq("id", review_id)
            .limit(1)
            .execute()
        )

    def list_response_reviews(self, case_id: str) -> list[dict[str, Any]]:
        return (
            self.client.table("case_response_reviews")
            .select("*")
            .eq("case_id", case_id)
            .order("created_at", desc=True)
            .execute()
            .data
            or []
        )

    def insert_response_review(self, row: dict[str, Any]) -> dict[str, Any]:
        existing = self.get_response_review_by_idempotency(
            str(row.get("idempotency_key") or "")
        )
        if existing:
            return existing
        data = (
            self.client.table("case_response_reviews").insert(row).execute().data or []
        )
        if data:
            return data[0]
        found = self.get_response_review_by_idempotency(
            str(row.get("idempotency_key") or "")
        )
        if found:
            return found
        raise RuntimeError("case_response_reviews insert returned no row")

    def update_response_review(
        self, review_id: str, patch: dict[str, Any]
    ) -> dict[str, Any] | None:
        data = (
            self.client.table("case_response_reviews")
            .update(patch)
            .eq("id", review_id)
            .execute()
            .data
            or []
        )
        return data[0] if data else self.get_response_review(review_id)

