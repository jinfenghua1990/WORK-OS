"""Generate a local read-only historical comparison report. Never posts entries."""
import argparse
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from datetime import date
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.modules.foundation.models import Entity
from app.modules.treasury.models import Invoice
from app.modules.ledger.historical import HistoricalVoucher
from app.modules.ledger.historical_classification import summarize, historical_bank_movements, workflow_summary
from app.modules.ledger.models import Account
from app.modules.ledger.historical_invoice_categories import HistoricalInvoiceCategory, coverage_rows
from app.modules.ledger.historical_trial import HistoricalTrialBalance


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--cloud", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--voucher-check", help="历史凭证逐月核对 JSON")
    p.add_argument("--live-check-dir", help="实时复核结果目录")
    args = p.parse_args()
    cloud = json.loads(Path(args.cloud).read_text(encoding="utf8"), parse_float=Decimal)
    results = []
    with SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        entity = db.scalar(select(Entity).where(Entity.name == cloud["account"]))
        if not entity:
            raise ValueError("主体不匹配")
        vouchers = db.scalars(select(HistoricalVoucher).where(HistoricalVoucher.entity_id == entity.id,
            HistoricalVoucher.period_ym < "2026-06")).all()
        accounts = {a.code: a for a in db.scalars(select(Account))}
        voucher_summary = summarize(vouchers, accounts)
        workflow = workflow_summary(vouchers)
        bank_rows = []
        offset = 0
        while True:
            batch = historical_bank_movements(entity.id, None, offset, 200, None, db)
            bank_rows.extend(batch["rows"])
            offset += len(batch["rows"])
            if offset >= batch["total"] or not batch["rows"]:
                break
        saved_categories = {r.invoice_id: r.category for r in db.scalars(
            select(HistoricalInvoiceCategory).join(Invoice, Invoice.id == HistoricalInvoiceCategory.invoice_id)
            .where(Invoice.entity_id == entity.id))}
        coverage = coverage_rows(db, entity.id)
        trial_refs = db.scalars(select(HistoricalTrialBalance).where(HistoricalTrialBalance.entity_id == entity.id,
            HistoricalTrialBalance.period_ym < '2026-06')).all()
        voucher_refs = defaultdict(set)
        for invoice_id, voucher in db.execute(text("""
            SELECT DISTINCT i.id, h.period_ym || ' / ' || h.voucher_no
            FROM historical_vouchers h CROSS JOIN LATERAL jsonb_array_elements(h.lines) l
            CROSS JOIN LATERAL regexp_matches(coalesce(l->>'memo',''), '[0-9]{8,32}', 'g') AS n(parts)
            JOIN invoices i ON i.entity_id=h.entity_id AND i.invoice_no=n.parts[1]
            WHERE h.entity_id=:eid AND h.period_ym<'2026-06'
        """), {"eid": entity.id}):
            voucher_refs[invoice_id].add(voucher)
        local = {(i.direction, i.invoice_no): i for i in db.scalars(select(Invoice).where(
            Invoice.entity_id == entity.id, Invoice.issue_date >= date(2022,1,1),
            Invoice.issue_date < date(2026,6,1)))}
        cloud_keys = {(direction, str(row["发票号码"])) for direction, records
                      in cloud["directions"].items() for row in records}
        local_only = [i for key, i in local.items() if key not in cloud_keys]
        allocated = defaultdict(set)
        for invoice_id, name in db.execute(text("""select distinct a.invoice_id, b.name from biz_invoice_allocations a
            join invoices i on i.id=a.invoice_id join business_lines b on b.id=a.business_line_id
            where a.active and i.entity_id=:eid"""), {"eid": entity.id}):
            allocated[invoice_id].add(name)
        classified = set(db.execute(text("""select distinct a.invoice_id from biz_invoice_allocations a
            join biz_invoice_classifications c on c.allocation_id=a.id
            join invoices i on i.id=a.invoice_id where a.active and c.active and i.entity_id=:eid"""),
            {"eid": entity.id}).scalars())
        for direction, records in cloud["directions"].items():
            for row in records:
                number = str(row["发票号码"])
                inv = local.get((direction, number))
                if inv is None:
                    state = "缺发票"
                elif Decimal(str(inv.total_amount)) != Decimal(str(row["价税合计"])) or str(inv.issue_date) != str(row["开票日期"])[:10]:
                    state = "金额或日期差异"
                elif saved_categories.get(inv.id) == row.get("业务类型"):
                    state = "历史类型已保存"
                elif inv.id in classified:
                    state = "已分类"
                elif inv.id in allocated:
                    state = "已分配：" + "、".join(sorted(allocated[inv.id]))
                else:
                    state = "待分配"
                results.append([direction, row["开票日期"], number, row.get("业务类型") or "未提供",
                                row["价税合计"], state, row.get("关联凭证") or "",
                                "、".join(sorted(allocated.get(inv.id, ()))) if inv else "",
                                "、".join(sorted(voucher_refs.get(inv.id, ()))) if inv else ""])
    counts = Counter((r[0], r[3], r[5]) for r in results)
    def table(headers, rows):
        return "<table><thead><tr>" + "".join("<th>"+escape(str(v))+"</th>" for v in headers) + "</tr></thead><tbody>" + "".join(
            "<tr>"+"".join("<td>"+escape(str(v))+"</td>" for v in row)+"</tr>" for row in rows)+"</tbody></table>"
    html = """<!doctype html><meta charset=utf-8><title>历史业财税票核对</title>
    <style>body{font:15px/1.6 system-ui;margin:3%;color:#17324d}table{border-collapse:collapse;width:100%}
    td,th{padding:6px 10px;border-bottom:1px solid #ddd;text-align:left}th{background:#e8f1f8;position:sticky;top:0}</style>
    <h1>2022 年至 2026 年 5 月发票对照</h1><p>柠檬云财务与 WORK-OS 业务库只读核对。按方向、号码、日期、价税合计核对。已分类指存在有效分类记录，具体金额及业务归属仍需复核。</p>"""
    html += "<h2>分类及功能缺口</h2>" + table(["方向","柠檬云业务类型","状态","张数"],
        [("进项" if d=="input" else "销项",c,s,n) for (d,c,s),n in sorted(counts.items())])
    html += ("<p>已归档至 WORK-OS 的历史科目余额参考共 " + str(len(trial_refs)) + " 期、" +
             str(sum(len(r.rows) for r in trial_refs)) + " 行，包含来源期初、发生额与期末。正式总账期初尚未过账。</p>")
    html += "<h2>历史科目余额明细</h2>"
    balance_fields = ["科目编码","科目名称","期初余额-借方","期初余额-贷方","本期发生-借方","本期发生-贷方","期末余额-借方","期末余额-贷方"]
    for ref in sorted(trial_refs, key=lambda r:r.period_ym, reverse=True):
        html += "<details><summary>" + escape(ref.period_ym) + "</summary>" + table(balance_fields,
            [[row.get(k, "") for k in balance_fields] for row in ref.rows]) + "</details>"
    if args.voucher_check:
        check = json.loads(Path(args.voucher_check).read_text(encoding="utf8"))
        html += ("<h2>凭证原始导出与本地逐月核对</h2>" + table(["核查项","数量"], [
            ("原始导出凭证",check["raw_vouchers"]),("本地凭证",check["local_vouchers"]),
            ("原始导出差异",len(check["raw_issues"])),("缺失 / 多余凭证",f'{len(check["missing"])} / {len(check["extra"])}'),
            ("内容哈希差异",len(check["changed_hash"])),("逐月科目组合",check["monthly_subject_pairs"]),
            ("逐月科目借贷差异",len(check["monthly_subject_differences"])),
            ("借贷不平衡",len(check["local_unbalanced"]))]))
    if args.live_check_dir:
        folder = Path(args.live_check_dir)
        live_v = json.loads((folder / "柠檬云实时凭证复核.json").read_text(encoding="utf8"))
        live_i = json.loads((folder / "柠檬云实时发票复核.json").read_text(encoding="utf8"))
        live_b = json.loads((folder / "柠檬云逐月科目余额复核.json").read_text(encoding="utf8"))
        html += ("<h2>柠檬云实时复核</h2>" + table(["核查项","结果"], [
            ("凭证期间共同字段一致",f'{sum(r.get("content_equal",False) and r.get("complete",False) for r in live_v)} / {len(live_v)}'),
            ("实时进项 / 销项",f'{live_i["input"]["live"]} / {live_i["output"]["live"]}'),
            ("发票增减或字段差异",sum(len(r["added"])+len(r["missing_or_changed"]) for r in live_i.values())),
            ("暂不入账进项",live_i["uncredited"]["live"]),
            ("科目余额表期间",len(live_b)),("科目余额表行数",sum(r.get("rows",0) for r in live_b)),
            ("发生额及期末计算差异",sum(len(r.get("differences",[])) for r in live_b)),
            ("余额表查询异常",sum("error" in r for r in live_b))]) +
            "<p>凭证实时接口省略的旧版辅助字段未验证。期末计算使用柠檬云期初与本地凭证发生额，尚未验证独立本地期初余额。</p>")
    ownership_counts = Counter((r[0], r[3], r[7] or "未分配") for r in results)
    html += ("<h2>业务类型与现有业务归属</h2><p>业务类型来自柠檬云，业务归属来自 WORK-OS。"
             "两者含义不同，需结合采购单、项目及费用用途确认，未自动改派。</p>" +
             table(["方向","柠檬云业务类型","现有业务归属","张数"],
                   [("进项" if d == "input" else "销项", c, owner, n)
                    for (d,c,owner),n in sorted(ownership_counts.items())]))
    html += ("<p>有完整票号摘要引用 " + str(sum(bool(r[8]) for r in results)) +
             " 张，缺少完整票号引用 " + str(sum(not r[8] for r in results)) +
             " 张。摘要引用仅供核验。</p>")
    html += ("<h2>业务细分完整性</h2><p>核对有效分配及细分的未税金额和税额。"
             "细分缺失需要业务单据与人工确认；税务待核验不代表发票无效。</p>" +
             table(["业务类型","方向","分配","细分","张数"],
                   [(c,"进项" if d=="input" else "销项",a,k,n) for (d,c,a,k),n in sorted(
                       Counter((r["direction"],r["category"],r["allocation"],r["classification"]) for r in coverage).items())]) +
             "<h3>逐票业务关联</h3>" + table(["发票号码","类型","业务归属","分配","细分","税务状态","正式凭证","凭证摘要引用科目"],
                   [(r["number"],r["category"],"、".join(r["businesses"]),r["allocation"],r["classification"],
                     r["tax_status"],"已关联" if r["has_live_journal"] else "未关联",
                     "、".join(s["name"] for s in r["voucher_subjects"])) for r in coverage]))
    html += ("<h2>历史凭证科目分类</h2><p>共 " + str(voucher_summary["vouchers"]) +
             " 张凭证、" + str(voucher_summary["lines"]) +
             " 条分录。借贷发生额包含结转，不能直接当作经营收入或费用。</p>")
    html += ("<h2>业财处理分类</h2><p>按科目及摘要识别处理环节，结转单列。"
             "此分类不直接确定咖啡、会务等项目归属。</p>" +
             table(["处理环节","凭证数","分录数","借方发生额","贷方发生额"],
                   [(r["category"],r["vouchers"],r["lines"],r["debit"],r["credit"]) for r in workflow]))
    html += table(["类别","来源科目","本地匹配","凭证数","分录数","借方发生额","贷方发生额"],
        [(r["group"], r["category"], (r["local_account"] or {}).get("code", "待核对"), r["vouchers"], r["lines"], r["debit"], r["credit"])
         for r in voucher_summary["categories"]])
    html += ("<h2>仍需核实</h2><ul><li>历史类型已保存，业务项目和采购单关联需独立核验。</li>"
             "<li>现有业务分配需要核验真实项目、采购单和费用用途。</li>"
             "<li>银行流水与凭证的逐笔对应、期初余额及库存成本仍需原始单据核对。</li></ul>")
    bank_counts = Counter("无候选" if not r["candidate_transaction_ids"] else
                          "单一候选" if len(r["candidate_transaction_ids"]) == 1 else "多个候选" for r in bank_rows)
    reverse_counts = Counter(i for r in bank_rows for i in r["candidate_transaction_ids"])
    one_to_one = sum(len(r["candidate_transaction_ids"]) == 1 and
                     reverse_counts[r["candidate_transaction_ids"][0]] == 1 for r in bank_rows)
    html += ("<h2>银行凭证分录与流水候选</h2><p>按主体、科目上级、月份、方向和金额匹配。"
             "候选尚未建立核销关系，需核对原始流水。双向唯一候选 " + str(one_to_one) + " 条。</p>" +
             table(["候选状态","分录数"], sorted(bank_counts.items())) +
             table(["日期","凭证","科目","摘要","借方","贷方","流水候选 ID"], [
                 (r["voucher_date"],r["voucher_no"],r["account_name"],r["memo"],r["debit"],r["credit"],
                  "、".join(map(str,r["candidate_transaction_ids"])) or "无") for r in bank_rows]))
    html += "<h2>逐票对照</h2><p>摘要引用按完整发票号码匹配，仍需核对凭证金额及用途。</p>" + table(["方向","开票日期","发票号码","柠檬云业务类型","价税合计","WORK-OS 状态","云端关联凭证","当前业务归属","凭证摘要引用"],
        [("进项" if r[0]=="input" else "销项", *r[1:]) for r in results])
    html += ("<h2>本地独有发票</h2><p>本次柠檬云清单未出现，需核对来源与期间。</p>" +
        table(["方向","日期","号码","价税合计"], [
            ("进项" if i.direction=="input" else "销项", i.issue_date, i.invoice_no, i.total_amount)
            for i in sorted(local_only, key=lambda i: (i.issue_date, i.invoice_no))]))
    Path(args.output).write_text(html, encoding="utf8")
    print("核对",len(results),"张",dict(Counter(r[5] for r in results)))
    print("分类",dict(Counter((r[0],r[3]) for r in results)))


if __name__ == "__main__":
    main()
