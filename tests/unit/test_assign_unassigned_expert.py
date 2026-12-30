"""assign_unassigned_expert — массовое назначение ответственного."""

from __future__ import annotations

from unittest.mock import MagicMock

from sfrfr.db.case_repository import CaseRepository

_EXPERT = "550e8400-e29b-41d4-a716-446655440000"
_ACTOR = "6ba7b810-9dad-11d1-80b4-00c04fd430c8"


def test_assign_unassigned_expert_updates_and_audits() -> None:
    repo = CaseRepository.__new__(CaseRepository)
    table = MagicMock()
    update_chain = MagicMock()
    repo.client = MagicMock()
    repo.client.table.return_value = table
    table.update.return_value = update_chain
    update_chain.is_.return_value = update_chain
    update_chain.execute.return_value = MagicMock(
        data=[
            {"id": "a1111111-1111-4111-8111-111111111111"},
            {"id": "b2222222-2222-4222-8222-222222222222"},
        ],
    )
    repo.audit = MagicMock()  # type: ignore[method-assign]

    n = repo.assign_unassigned_expert(_EXPERT, _ACTOR)

    assert n == 2
    table.update.assert_called_once_with({"expert_user_id": _EXPERT})
    update_chain.is_.assert_called_once_with("expert_user_id", "null")
    assert repo.audit.call_count == 2