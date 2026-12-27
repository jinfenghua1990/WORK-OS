"""Lightweight in-process finance evidence hook registry.

Allows L3/bridge write paths (bank transactions, input invoices, coffee invoice
allocations, personal advances, operating expenses) to notify L4 reconciliation
listeners without introducing L3 -> L4 reverse imports.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

EvidenceListener = Callable[[Session, int, str, list[dict[str, Any]], int], None]

_LISTENERS: list[EvidenceListener] = []


def register_finance_evidence_listener(fn: EvidenceListener) -> None:
    if fn not in _LISTENERS:
        _LISTENERS.append(fn)


def emit_finance_evidence(
    db: Session,
    *,
    entity_id: int,
    kind: str,
    records: list[dict[str, Any]],
    actor_id: int,
) -> None:
    if not records:
        return
    for listener in list(_LISTENERS):
        listener(db, entity_id, kind, records, actor_id)
