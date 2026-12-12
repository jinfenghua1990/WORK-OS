"""Backfill missing journal entries + AP subledger for posted goods receipts.

Background: the 72 posted receipts in the local DB were bulk-inserted outside
the service layer (all created_at within ~2 seconds on 2026-12-11 20:54). They
carry status='posted' plus inventory lots/movements, but journal_entry_id and
subledger_item_id are all NULL. This script replays only the accounting half of
confirm_goods_receipt: inventory debit / AP credit + AP subledger item.

Supplier is resolved through goods_receipts.purchase_source_id ->
purchase_sources.supplier_name -> parties.name.

Usage:
    backend/.venv/Scripts/python.exe scripts/backfill_receipt_journals.py            # dry run
    backend/.venv/Scripts/python.exe scripts/backfill_receipt_journals.py --apply    # write
"""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select

from app.core.database import SessionLocal
from app.modules.coffee.models import GoodsReceipt, GoodsReceiptLine, PurchaseSource
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Entity, Party, User
from app.modules.ledger import service as ledger_service
from app.modules.ledger.models import AccountingPeriod
from app.modules.ledger.schemas import (
    JournalEntryCreateRequest,
    JournalLineIn,
    SubledgerItemCreateRequest,
)

APPLY = "--apply" in sys.argv
ACCOUNT_INVENTORY = "1405"  # 库存商品（咖啡成品）
ACCOUNT_AP = "2202"         # 应付账款


def ensure_period(db, entity_id: int, target_date, actor: CurrentUser) -> tuple[AccountingPeriod, bool]:
    ym = target_date.strftime("%Y-%m")
    period = db.execute(
        select(AccountingPeriod).where(
            AccountingPeriod.entity_id == entity_id,
            AccountingPeriod.period_ym == ym,
        )
    ).scalar_one_or_none()
    if period:
        return period, False
    period = AccountingPeriod(entity_id=entity_id, period_ym=ym, status="open", created_by=actor.id)
    db.add(period)
    db.flush()
    return period, True


def main(entity_id: int | None = None) -> int:
    with SessionLocal() as db:
        query = select(Entity).where(Entity.is_active.is_(True))
        if entity_id is not None:
            query = query.where(Entity.id == entity_id)
        entities = db.scalars(query.limit(2)).all()
        if len(entities) > 1:
            print("ERROR: select the intended entity with --entity-id")
            return 1
        entity = entities[0] if entities else None
        if not entity:
            print("ERROR: no active entity")
            return 1
        user = db.execute(select(User).where(User.is_active.is_(True)).order_by(User.id)).scalars().first()
        if not user:
            print("ERROR: no active user")
            return 1
        actor = CurrentUser(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            email=user.email,
            roles=frozenset({"admin"}),
            ip_address="127.0.0.1",
        )

        inv_acc = ledger_service.get_account_by_code(db, ACCOUNT_INVENTORY)
        ap_acc = ledger_service.get_account_by_code(db, ACCOUNT_AP)

        receipts = db.execute(
            select(GoodsReceipt)
            .where(GoodsReceipt.entity_id == entity.id, GoodsReceipt.status == "posted",
                   GoodsReceipt.po_id.is_(None), GoodsReceipt.journal_entry_id.is_(None),
                   GoodsReceipt.subledger_item_id.is_(None))
            .order_by(GoodsReceipt.id)
        ).scalars().all()

        print(f"entity       : {entity.name} ({entity.base_currency})")
        print(f"actor        : {user.username}")
        print(f"receipts     : {len(receipts)} posted but unposted-in-GL")
        print(f"mode         : {'APPLY' if APPLY else 'DRY-RUN'}")
        print("-" * 108)

        posted = skipped = failed = 0
        total_amount = Decimal("0")
        created_periods: list[str] = []

        for gr in receipts:
            if APPLY:
                db.refresh(gr, with_for_update=True)
                if gr.status != "posted" or gr.journal_entry_id or gr.subledger_item_id:
                    skipped += 1
                    continue
            lines = db.execute(
                select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == gr.id)
            ).scalars().all()
            amount = sum((ln.line_cost_total or Decimal("0") for ln in lines), Decimal("0"))
            if amount <= Decimal("0"):
                print(f"SKIP   {gr.receipt_no:<22} zero amount")
                skipped += 1
                continue

            party = None
            if gr.purchase_source_id:
                ps = db.get(PurchaseSource, gr.purchase_source_id)
                if ps and ps.entity_id == entity.id and ps.supplier_name:
                    matches = db.execute(
                        select(Party).where(Party.name == ps.supplier_name, Party.is_active.is_(True),
                            (Party.entity_id == entity.id) | Party.entity_id.is_(None), Party.party_roles.contains(["supplier"]))
                    ).scalars().all()
                    party = matches[0] if len(matches) == 1 else None
            if not party:
                print(f"SKIP   {gr.receipt_no:<22} no supplier party matched")
                skipped += 1
                continue

            if not APPLY:
                print(
                    f"WOULD  {gr.receipt_no:<22} {gr.receipt_date} "
                    f"{party.name[:14]:<16} {amount:>12} "
                    f"DR 1405 / CR 2202"
                )
                posted += 1
                total_amount += amount
                continue

            try:
                _period, created = ensure_period(db, entity.id, gr.receipt_date, actor)
                if created:
                    created_periods.append(_period.period_ym)

                je = ledger_service.create_journal_entry(
                    db,
                    JournalEntryCreateRequest(
                        entity_id=entity.id,
                        entry_date=gr.receipt_date,
                        entry_type="auto",
                        description=f"咖啡采购到货入库 {gr.receipt_no}（ERP导入补账）",
                        source_type="goods_receipt",
                        source_id=str(gr.id),
                        idempotency_key=f"gr:{gr.id}",
                        evidence_file_id=gr.evidence_file_id,
                        lines=[
                            JournalLineIn(
                                account_id=inv_acc.id,
                                party_id=party.id,
                                memo=f"咖啡成品入库 {gr.receipt_no}",
                                currency_code=entity.base_currency,
                                orig_debit=amount,
                                orig_credit=Decimal("0"),
                                exchange_rate=Decimal("1"),
                            ),
                            JournalLineIn(
                                account_id=ap_acc.id,
                                party_id=party.id,
                                memo=f"采购应付挂账 {gr.receipt_no}",
                                currency_code=entity.base_currency,
                                orig_debit=Decimal("0"),
                                orig_credit=amount,
                                exchange_rate=Decimal("1"),
                            ),
                        ],
                    ),
                    actor,
                    auto_post=True,
                    commit=False,
                )
                sl = ledger_service.create_subledger_item(
                    db,
                    SubledgerItemCreateRequest(
                        item_type="ap",
                        entity_id=entity.id,
                        party_id=party.id,
                        account_id=ap_acc.id,
                        doc_date=gr.receipt_date,
                        currency_code=entity.base_currency,
                        orig_amount=amount,
                        exchange_rate=Decimal("1"),
                        memo=f"采购到货应付 {gr.receipt_no}",
                        source_type="goods_receipt",
                        source_id=str(gr.id),
                        idempotency_key=f"gr_ap:{gr.id}",
                        auto_post_journal=False,
                    ),
                    actor,
                    commit=False,
                )
                gr.journal_entry_id = je.id
                gr.subledger_item_id = sl.id
                db.commit()
                posted += 1
                total_amount += amount
                print(f"POSTED {gr.receipt_no:<22} {gr.receipt_date} je={je.entry_no} ap={sl.id} {amount:>12}")
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                failed += 1
                print(f"FAIL   {gr.receipt_no:<22} {type(exc).__name__}: {exc}")

        print("-" * 108)
        print(f"done: posted={posted} skipped={skipped} failed={failed} amount={total_amount}")
        if created_periods:
            print("periods created:", ", ".join(sorted(set(created_periods))))
        return 0 if failed == 0 else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--entity-id", type=int, help="Required if multiple entities are active")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    raise SystemExit(main(args.entity_id))
