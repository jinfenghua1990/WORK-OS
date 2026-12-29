"""Read-only sales list projection. Keep lot, invoice and source details off the summary path."""
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select, text

from app.modules.coffee import service
from app.modules.coffee.models import SalesOrderLedger, Warehouse


# A movement without a line id belongs to the legacy item group. Repeated SKUs
# share its quantity proportionally but cannot establish a verified line cost.
_SCOPE = """
WITH orders AS (
    SELECT id, order_no, order_date, platform, shop_name, total_sales_amount,
           raw_31_json ->> '网店订单号' AS platform_order_no,
           dispatch_status = 'skipped_cancelled' AS cancelled,
           raw_31_json ->> '销售渠道' AS channel, raw_31_json ->> '发货仓库' AS warehouse,
           raw_31_json ?| ARRAY['实际出库数量','实际发货数量','出库数量','发货数量'] AS explicit_qty
    FROM sales_order_ledger WHERE entity_id=:entity_id
), pkg_by_line AS (
    SELECT pm.source_line_id AS gr_line_id, sum(pm.total_cost) AS pkg_cost
    FROM inventory_movements pm
    WHERE pm.entity_id=:entity_id AND pm.source_type='goods_receipt'
      AND pm.movement_type='packaging_use' AND pm.source_line_id IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM inventory_movements pr
          WHERE pr.idempotency_key = 'pkg_rev:' || cast(pm.id AS text)
      )
    GROUP BY pm.source_line_id
), receipt_item_pkg AS (
    SELECT cast(grl.receipt_id AS text) AS source_id, grl.item_id,
           sum(coalesce(pbl.pkg_cost, 0)) / NULLIF(sum(grl.qty_received), 0) AS pkg_unit_cost
    FROM goods_receipt_lines grl
    JOIN goods_receipts gr ON gr.id=grl.receipt_id
    LEFT JOIN pkg_by_line pbl ON pbl.gr_line_id=grl.id
    WHERE gr.entity_id=:entity_id AND gr.status='posted'
    GROUP BY grl.receipt_id, grl.item_id
), moves AS (
    SELECT o.id AS oid, m.item_id, m.source_line_id, m.id, abs(m.qty_delta) AS qty, m.total_cost,
           coalesce(fc.pkg_cost, 0) AS pkg_cost,
           (d.id IS NOT NULL AND d.entity_id=m.entity_id AND d.warehouse_id=m.warehouse_id
            AND d.dispatch_date=m.movement_date AND m.qty_delta<0) AS verified,
           (m.is_negative_stock OR m.shortage_qty>0 OR
            coalesce(fc.consumed,0)<>abs(m.qty_delta)) AS incomplete
    FROM orders o JOIN inventory_movements m ON m.source_id=cast(o.id AS text)
    LEFT JOIN sales_dispatches d ON d.sales_order_id=o.id
    LEFT JOIN (
        SELECT fc.movement_id,
               sum(fc.qty_consumed) AS consumed,
               sum(fc.qty_consumed * coalesce(rip.pkg_unit_cost, 0)) AS pkg_cost
        FROM fifo_consumptions fc
        LEFT JOIN inventory_lots lot ON lot.id=fc.lot_id AND lot.source_type='goods_receipt'
        LEFT JOIN receipt_item_pkg rip ON rip.source_id=lot.source_id AND rip.item_id=lot.item_id
        GROUP BY fc.movement_id
    ) fc ON fc.movement_id=m.id
    WHERE m.source_type='sales_order' AND m.movement_type='outbound'
      AND NOT EXISTS (
          SELECT 1 FROM inventory_movements r
          WHERE r.idempotency_key = 'sd_rev:' || cast(m.id AS text)
      )
), grouped AS (
    SELECT oid,item_id,source_line_id,sum(qty) qty,sum(total_cost) cost,sum(pkg_cost) pkg_cost,bool_or(incomplete) incomplete
    FROM moves WHERE verified GROUP BY oid,item_id,source_line_id
), lines AS (
    SELECT l.*, o.explicit_qty, o.cancelled,
           bad.oid IS NOT NULL AS unverified,
           coalesce(x.cost,g.cost,0) AS cost, coalesce(x.pkg_cost,g.pkg_cost,0) AS pkg_cost,
           coalesce(x.incomplete,g.incomplete,false) AS incomplete,
           x.oid IS NULL AND g.oid IS NOT NULL AND count(*) OVER sku>1 AS ambiguous,
           coalesce(x.qty, CASE WHEN count(*) OVER sku>1 THEN g.qty*l.qty/sum(l.qty) OVER sku ELSE g.qty END,0) AS moved
    FROM sales_order_ledger_lines l JOIN orders o ON o.id=l.sales_order_id
    LEFT JOIN (SELECT DISTINCT oid FROM moves WHERE NOT verified) bad ON bad.oid=o.id
    LEFT JOIN grouped x ON x.oid=o.id AND x.item_id=l.item_id AND x.source_line_id=l.id
    LEFT JOIN grouped g ON g.oid=o.id AND g.item_id=l.item_id AND g.source_line_id IS NULL
    WINDOW sku AS (PARTITION BY o.id,l.item_id)
), actuals AS (
    SELECT *, CASE WHEN actual_outbound_qty>0 OR explicit_qty THEN actual_outbound_qty ELSE moved END AS actual
    FROM lines
), facts AS (
    SELECT *, actual>0 AND actual<=qty AND actual=moved AND NOT
        (incomplete OR ambiguous OR unverified) AS valid_cost
    FROM actuals
), totals AS (
    SELECT sales_order_id, count(*) AS nlines, sum(qty) AS qty, sum(round(line_amount,2)) AS amount,
           round(sum(moved),4) AS moved_total,
           round(sum(actual),4) AS outbound,
           coalesce(sum(cost) FILTER (WHERE valid_cost),0) AS cost,
           coalesce(sum(pkg_cost) FILTER (WHERE valid_cost),0) AS pkg_cost,
           bool_or(unverified OR (moved>0 AND NOT valid_cost)) AS missing_cost,
           bool_and(valid_cost AND actual=qty AND NOT cancelled) AS complete,
           bool_or(ambiguous OR item_id IS NULL OR sku_code='UNKNOWN' OR actual>qty) AS bad_item,
           bool_or(strpos(lower(sku_code || ' ' || goods_name), :search)>0) AS line_match
    FROM facts GROUP BY sales_order_id
)
SELECT o.*, coalesce(t.nlines,0) AS nlines, coalesce(t.qty,0) AS qty,
       coalesce(t.outbound,0) AS outbound, coalesce(t.amount,0) AS amount,
       round(o.total_sales_amount,2) AS price, round(o.total_sales_amount-coalesce(t.amount,0),2) AS difference,
       CASE WHEN NOT t.missing_cost AND t.moved_total>0 THEN round(t.cost,2) END AS cost,
       CASE WHEN NOT t.missing_cost AND t.moved_total>0 THEN round(t.pkg_cost,2) END AS pkg_cost,
       CASE WHEN t.complete THEN round(o.total_sales_amount,2)-round(t.cost,2)-round(t.pkg_cost,2) END AS profit,
       CASE WHEN o.cancelled THEN 'skipped_cancelled'
            WHEN t.bad_item OR t.missing_cost THEN 'error'
            WHEN coalesce(t.moved_total,0)=0 THEN 'pending'
            WHEN t.outbound=t.qty AND t.qty>0 THEN 'dispatched'
            WHEN t.outbound>0 THEN 'partial' ELSE 'pending' END AS status,
       (strpos(lower(o.order_no), :search)>0
        OR strpos(lower(coalesce(o.platform_order_no, '')), :search)>0
        OR t.line_match) AS matched
FROM orders o LEFT JOIN totals t ON o.id=t.sales_order_id
"""


def sales_page(db, entity_id, dispatch_status, search, date_from, date_to, platform, shop,
               sort_by, offset, limit, selection):
    params = dict(entity_id=entity_id, search=search.strip().lower(), status=dispatch_status,
                  limit=limit, offset=offset)
    ordering = {"amount_desc":"price DESC, order_date DESC, id DESC",
                "date_asc":"order_date ASC, id DESC"}.get(sort_by, "order_date DESC, id DESC")
    if not (selection or platform or shop or date_from or date_to):
        # Fetch one aggregate record and the visible keys, regardless of order count.
        query = "WITH scope AS (" + _SCOPE + """), filtered AS (
            SELECT * FROM scope WHERE (:status='' OR status=:status) AND matched
        )
        SELECT count(*) AS total, count(*) FILTER (WHERE status='pending') AS pending,
            coalesce(sum(nlines),0) AS lines, coalesce(sum(qty),0) AS qty,
            coalesce(sum(outbound),0) AS outbound, coalesce(sum(amount),0) AS amount,
            coalesce(sum(price),0) AS price, coalesce(sum(difference),0) AS difference,
            CASE WHEN count(cost)=count(*) THEN coalesce(sum(cost),0) END AS cost,
            CASE WHEN count(pkg_cost)=count(*) THEN coalesce(sum(pkg_cost),0) END AS pkg_cost,
            CASE WHEN count(profit)=count(*) THEN coalesce(sum(profit),0) END AS profit,
            (SELECT json_agg(ch) FROM (SELECT DISTINCT platform,shop_name,channel FROM scope
                 WHERE :status='' OR status=:status) ch) AS channels,
            ARRAY(SELECT id FROM filtered ORDER BY """ + ordering + """ LIMIT :limit OFFSET :offset) AS ids
        FROM filtered"""
        agg = db.execute(text(query), params).one()
        platforms, shops = set(), set()
        for ch in agg.channels or []:
            store = ch["shop_name"] or (ch["channel"] or "").strip()
            market = service._infer_platform(ch["platform"], store)
            if market:
                platforms.add(market)
            if store:
                shops.add(store)
        summary = {key: (None if value is None else format(value, ".2f"))
                   for key, value in dict(lineAmount=agg.amount, orderAmount=agg.price,
                                          difference=agg.difference, cost=agg.cost,
                                          packagingCost=agg.pkg_cost, profit=agg.profit).items()}
        summary.update(qty=format(agg.qty, ".4f"), outbound=format(agg.outbound, ".4f"))
        return dict(total=agg.total, pendingCount=agg.pending, lineCount=int(agg.lines), summary=summary,
                    platforms=sorted(platforms), shops=sorted(shops), items=_details(db, entity_id, agg.ids))

    # Sales and associated margins follow the order date, independent of fulfilment.
    rows = db.execute(text(_SCOPE + " ORDER BY o.order_date DESC, o.id DESC"), params)
    platforms, shops, matches = set(), set(), []
    for row in rows:
        if dispatch_status and row.status != dispatch_status:
            continue
        store = row.shop_name or (row.channel or "").strip()
        market = service._infer_platform(row.platform, store)
        if market:
            platforms.add(market)
        if store:
            shops.add(store)
        if not row.matched or (platform and market != platform) or (shop and shop != store):
            continue
        sold = row.order_date
        if (date_from and sold < date_from) or (date_to and sold > date_to):
            continue
        matches.append(row)
    if sort_by == "date_asc":
        matches.sort(key=lambda row: row.order_date)
    elif sort_by == "amount_desc":
        matches.sort(key=lambda row: row.price, reverse=True)

    pending = [r for r in matches if r.status == "pending"]
    if selection:
        warehouses = db.scalars(select(Warehouse).where(Warehouse.entity_id == entity_id)).all()
        return {"pending": [
            dict(id=r.id, entity_id=entity_id, order_no=r.order_no, total_qty=str(r.qty),
                 dispatch_status=r.status, dispatch_warehouse_id=service.resolve_sales_warehouse(
                     SimpleNamespace(entity_id=entity_id, raw_31_json={"发货仓库": r.warehouse}), warehouses))
            for r in pending
        ]}

    def total(key, places=2, default=None):
        values = [getattr(r, key, default) for r in matches]
        if None in values:
            return None
        return format(sum(values, Decimal(0)), f".{places}f")

    ids = [r.id for r in matches[offset:offset+limit]]
    return dict(total=len(matches), pendingCount=len(pending), platforms=sorted(platforms), shops=sorted(shops),
                lineCount=sum(r.nlines for r in matches),
                summary=dict(qty=total("qty", 4), outbound=total("outbound", 4),
                             lineAmount=total("amount"), orderAmount=total("price"),
                             difference=total("difference"), cost=total("cost"),
                             packagingCost=total("pkg_cost", default=Decimal(0)), profit=total("profit")),
                items=_details(db, entity_id, ids))


def _details(db, entity_id, ids):
    by_id = {o.id: o for o in db.scalars(select(SalesOrderLedger).where(
        SalesOrderLedger.entity_id == entity_id, SalesOrderLedger.id.in_(ids)))} if ids else {}
    return service.serialize_sales_orders(db, [by_id[i] for i in ids if i in by_id])
