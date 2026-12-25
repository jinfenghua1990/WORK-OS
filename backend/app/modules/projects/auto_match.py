"""Exhibition auto-recognition for bank transactions and invoices.

Matches unclaimed/unlinked bank transactions (using original bank statement remarks
from import_staged_rows.normalized_data['bank_display_v1'][9]) and invoices (using
invoices.remark) against exhibition contracts and projects using 3 tiers:
1. exhibition_contracts.contract_no
2. exhibition_projects.project_no
3. exhibition_projects.name (full name or prefix before '——' / '—' of len >= 6)

Unrecognized records are left untouched (blank). Ambiguous records where code and
name match different projects are flagged with conflict=True for human selection.
Never creates or posts accounting vouchers.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.evidence.models import ImportStagedRow
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import BusinessLine
from app.modules.foundation.service import write_audit_log
from app.modules.treasury.models import BankTransaction, Invoice
from .models import ExhibitionContract, ExhibitionProject

_SEP_RE = re.compile(r"——|—|--")


def _extract_bank_remark(staged_row: ImportStagedRow | None, fallback: str) -> str:
    if staged_row and isinstance(staged_row.normalized_data, dict):
        display = staged_row.normalized_data.get("bank_display_v1")
        if isinstance(display, list) and len(display) > 9:
            val = display[9]
            if val is not None and str(val).strip():
                return str(val).strip()
    return (fallback or "").strip()


def _name_prefixes(name: str) -> list[str]:
    clean = (name or "").strip()
    if not clean:
        return []
    candidates = [clean]
    parts = _SEP_RE.split(clean, maxsplit=1)
    prefix = parts[0].strip()
    if len(prefix) >= 6 and prefix != clean:
        candidates.append(prefix)
    # Also check a shorter meaningful stem when prefix is long (e.g. '公立医院高质量发展实践计划' -> '公立医院高质量发展')
    for marker in ("实践计划", "交流会", "研讨会", "论坛", "培训班", "学术会议"):
        if marker in prefix:
            stem = prefix.split(marker, 1)[0].strip()
            if len(stem) >= 6 and stem not in candidates:
                candidates.append(stem)
    return candidates


def _resolve_exhibition_business_line_id(db: Session, entity_id: int, projects: list[ExhibitionProject]) -> int | None:
    for p in projects:
        if p.business_line_id is not None:
            return int(p.business_line_id)
    bl = db.execute(
        select(BusinessLine).where(
            (BusinessLine.entity_id == entity_id) | (BusinessLine.entity_id.is_(None))
        )
    ).scalars().all()
    for item in bl:
        code = (item.code or "").lower()
        name = item.name or ""
        if "exhibition" in code or "meeting" in code or "会务" in name or "会议" in name:
            return int(item.id)
    return None


def _match_text(
    text: str,
    contracts: list[tuple[str, int]],
    projects_by_id: dict[int, ExhibitionProject],
    project_prefixes: list[tuple[str, int]],
) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    low = raw.lower()

    hits_by_project: dict[int, list[dict[str, str]]] = {}

    def record(pid: int, source: str, reason: str) -> None:
        hits_by_project.setdefault(pid, []).append({"source": source, "reason": reason})

    # Tier 1: contract_no
    for cno, pid in contracts:
        if cno and len(cno) >= 3 and cno.lower() in low:
            record(pid, "contract_no", f"命中合同编号 {cno}")

    # Tier 2: project_no
    for pid, proj in projects_by_id.items():
        pno = (proj.project_no or "").strip()
        if pno and len(pno) >= 3 and pno.lower() in low:
            record(pid, "project_no", f"命中项目编号 {pno}")

    # Tier 3: project name / significant prefix (prefer longest matching token per project)
    best_name_hit: dict[int, str] = {}
    for token, pid in project_prefixes:
        if token.lower() in low:
            prev = best_name_hit.get(pid)
            if prev is None or len(token) > len(prev):
                best_name_hit[pid] = token
    for pid, token in best_name_hit.items():
        record(pid, "project_name", f"命中项目名称「{token}」")

    if not hits_by_project:
        return None

    distinct_pids = sorted(hits_by_project.keys())
    if len(distinct_pids) == 1:
        pid = distinct_pids[0]
        proj = projects_by_id[pid]
        reasons = hits_by_project[pid]
        # Highest priority source label
        priority = {"contract_no": 1, "project_no": 2, "project_name": 3}
        reasons.sort(key=lambda r: priority.get(r["source"], 9))
        return {
            "conflict": False,
            "matched_project_id": pid,
            "matched_project_no": proj.project_no,
            "matched_project_name": proj.name,
            "match_source": reasons[0]["source"],
            "match_reason": "；".join(dict.fromkeys(r["reason"] for r in reasons)),
            "candidates": [],
        }

    candidates = []
    for pid in distinct_pids:
        proj = projects_by_id[pid]
        reasons = hits_by_project[pid]
        candidates.append(
            {
                "project_id": pid,
                "project_no": proj.project_no,
                "project_name": proj.name,
                "reason": "；".join(dict.fromkeys(r["reason"] for r in reasons)),
            }
        )
    return {
        "conflict": True,
        "matched_project_id": None,
        "matched_project_no": None,
        "matched_project_name": None,
        "match_source": "conflict",
        "match_reason": "编号与名称指向不同项目，请人工确认",
        "candidates": candidates,
    }


def preview_exhibition_auto_match(db: Session, entity_id: int) -> dict[str, Any]:
    projects = db.execute(
        select(ExhibitionProject)
        .where(ExhibitionProject.entity_id == entity_id)
        .order_by(ExhibitionProject.starts_on.desc().nullslast(), ExhibitionProject.id.desc())
    ).scalars().all()
    projects_by_id = {int(p.id): p for p in projects}
    exhibition_bl_id = _resolve_exhibition_business_line_id(db, entity_id, projects)

    contracts: list[tuple[str, int]] = []
    if projects_by_id:
        contract_rows = db.execute(
            select(ExhibitionContract.contract_no, ExhibitionContract.project_id).where(
                ExhibitionContract.project_id.in_(list(projects_by_id.keys()))
            )
        ).all()
        contracts = [(str(cno or "").strip(), int(pid)) for cno, pid in contract_rows if cno]

    project_prefixes: list[tuple[str, int]] = []
    for pid, proj in projects_by_id.items():
        for token in _name_prefixes(proj.name):
            project_prefixes.append((token, pid))

    # --- Bank transactions (unlinked to project) ---
    bank_rows = db.execute(
        select(BankTransaction)
        .where(BankTransaction.entity_id == entity_id, BankTransaction.project_id.is_(None))
        .order_by(BankTransaction.tx_date.desc(), BankTransaction.id.desc())
    ).scalars().all()

    batch_ids = sorted({int(bt.import_batch_id) for bt in bank_rows if bt.import_batch_id is not None})
    staged_by_key: dict[tuple[int, str], ImportStagedRow] = {}
    if batch_ids:
        staged_rows = db.execute(
            select(ImportStagedRow).where(ImportStagedRow.batch_id.in_(batch_ids))
        ).scalars().all()
        for sr in staged_rows:
            if sr.source_key:
                staged_by_key[(int(sr.batch_id), str(sr.source_key))] = sr
            if isinstance(sr.normalized_data, dict):
                ident = sr.normalized_data.get("bank_identity_v2")
                if ident:
                    staged_by_key[(int(sr.batch_id), str(ident))] = sr

    bank_matches: list[dict[str, Any]] = []
    unmatched_bank_count = 0
    for bt in bank_rows:
        sr = None
        if bt.import_batch_id is not None:
            sr = staged_by_key.get((int(bt.import_batch_id), str(bt.source_key)))
        remark = _extract_bank_remark(sr, bt.raw_summary)
        result = _match_text(remark, contracts, projects_by_id, project_prefixes)
        if not result:
            unmatched_bank_count += 1
            continue
        bank_matches.append(
            {
                "id": int(bt.id),
                "tx_date": bt.tx_date.isoformat(),
                "period_ym": bt.period_ym,
                "direction": bt.direction,
                "amount": str(bt.amount),
                "counterparty": bt.counterparty_raw or "",
                "remark": remark,
                "claim_status": bt.claim_status,
                "business_line_id": int(bt.business_line_id) if bt.business_line_id is not None else None,
                **result,
            }
        )

    # --- Invoices (unlinked to project, with non-empty remark) ---
    inv_rows = db.execute(
        select(Invoice)
        .where(
            Invoice.entity_id == entity_id,
            Invoice.project_id.is_(None),
            Invoice.remark.is_not(None),
            Invoice.remark != "",
        )
        .order_by(Invoice.issue_date.desc(), Invoice.id.desc())
    ).scalars().all()

    invoice_matches: list[dict[str, Any]] = []
    unmatched_invoice_count = 0
    for inv in inv_rows:
        result = _match_text(inv.remark or "", contracts, projects_by_id, project_prefixes)
        if not result:
            unmatched_invoice_count += 1
            continue
        invoice_matches.append(
            {
                "id": int(inv.id),
                "invoice_no": inv.invoice_no,
                "direction": inv.direction,
                "issue_date": inv.issue_date.isoformat(),
                "period_ym": inv.period_ym,
                "counterparty": inv.counterparty_name or "",
                "total_amount": str(inv.total_amount),
                "remark": inv.remark or "",
                "business_line_id": int(inv.business_line_id) if inv.business_line_id is not None else None,
                **result,
            }
        )

    return {
        "entity_id": entity_id,
        "exhibition_business_line_id": exhibition_bl_id,
        "projects": [
            {"id": int(p.id), "project_no": p.project_no, "name": p.name, "status": p.status}
            for p in projects
        ],
        "bank_matches": bank_matches,
        "invoice_matches": invoice_matches,
        "unmatched_bank_count": unmatched_bank_count,
        "unmatched_invoice_count": unmatched_invoice_count,
    }


def apply_exhibition_auto_match(
    db: Session,
    *,
    entity_id: int,
    bank_items: list[dict[str, int]],
    invoice_items: list[dict[str, int]],
    current_user: CurrentUser,
) -> dict[str, int]:
    projects = db.execute(
        select(ExhibitionProject).where(ExhibitionProject.entity_id == entity_id)
    ).scalars().all()
    valid_project_ids = {int(p.id): p for p in projects}
    exhibition_bl_id = _resolve_exhibition_business_line_id(db, entity_id, projects)
    if exhibition_bl_id is None:
        raise AppError("BUSINESS_LINE_NOT_FOUND", "未找到会务业务线，请先在主数据配置", status_code=422)

    all_pids = {int(x["project_id"]) for x in bank_items} | {int(x["project_id"]) for x in invoice_items}
    invalid_pids = sorted(pid for pid in all_pids if pid not in valid_project_ids)
    if invalid_pids:
        raise AppError(
            "INVALID_PROJECT",
            f"项目不存在或不属于当前经营主体: {invalid_pids}",
            status_code=422,
        )

    updated_bank = 0
    updated_invoice = 0
    skipped = 0

    for item in bank_items:
        bt_id = int(item["id"])
        pid = int(item["project_id"])
        bt = db.get(BankTransaction, bt_id)
        if not bt or int(bt.entity_id) != entity_id:
            skipped += 1
            continue
        if bt.project_id is not None and int(bt.project_id) != pid:
            skipped += 1
            continue
        if bt.project_id is not None and int(bt.project_id) == pid and bt.business_line_id == exhibition_bl_id:
            skipped += 1
            continue
        before = {"business_line_id": bt.business_line_id, "project_id": bt.project_id}
        bt.business_line_id = int(valid_project_ids[pid].business_line_id or exhibition_bl_id)
        bt.project_id = pid
        updated_bank += 1
        write_audit_log(
            db,
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            action="exhibition_auto_match_bank",
            resource_type="bank_transaction",
            resource_id=str(bt.id),
            before_snapshot=before,
            after_snapshot={"business_line_id": bt.business_line_id, "project_id": bt.project_id},
            ip_address=current_user.ip_address,
        )

    for item in invoice_items:
        inv_id = int(item["id"])
        pid = int(item["project_id"])
        inv = db.get(Invoice, inv_id)
        if not inv or int(inv.entity_id) != entity_id:
            skipped += 1
            continue
        if inv.project_id is not None and int(inv.project_id) != pid:
            skipped += 1
            continue
        if inv.project_id is not None and int(inv.project_id) == pid and inv.business_line_id == exhibition_bl_id:
            skipped += 1
            continue
        before = {"business_line_id": inv.business_line_id, "project_id": inv.project_id}
        inv.business_line_id = int(valid_project_ids[pid].business_line_id or exhibition_bl_id)
        inv.project_id = pid
        updated_invoice += 1
        write_audit_log(
            db,
            actor_user_id=current_user.id,
            actor_username=current_user.username,
            action="exhibition_auto_match_invoice",
            resource_type="invoice",
            resource_id=str(inv.id),
            before_snapshot=before,
            after_snapshot={"business_line_id": inv.business_line_id, "project_id": inv.project_id},
            ip_address=current_user.ip_address,
        )

    db.commit()
    return {
        "updated_bank_count": updated_bank,
        "updated_invoice_count": updated_invoice,
        "skipped_count": skipped,
    }
