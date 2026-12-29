"""Strict two-sheet tax invoice workbook parser. No accounting or database effects."""
from __future__ import annotations
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
import re
from openpyxl import load_workbook

MAX_ROWS = 100_000
MAX_BYTES = 30 * 1024 * 1024
PLACEHOLDERS = {"", "-", "--", "—", "——", "/"}

def txt(value):
    return "" if value is None else str(value).strip()

def pick(row, *keys):
    return next((txt(row.get(key)) for key in keys if txt(row.get(key))), "")

def identifier(value):
    if value is None or value == "":
        return ""
    if isinstance(value, (float, bool)) or (isinstance(value, int) and len(str(value))>15):
        raise ValueError("发票号码/代码须保持文本格式，不能使用可能丢失精度的数字")
    s=txt(value)
    # 税务导出时老式发票的“数电发票号码”会填 --，真实号码在“发票号码”列
    if s in PLACEHOLDERS:
        return ""
    if not re.fullmatch(r"[0-9A-Za-z-]{1,64}", s):
        raise ValueError("发票号码/代码格式不正确")
    return s

def identity(row):
    number=identifier(row.get("数电发票号码")) or identifier(row.get("发票号码"))
    code=identifier(row.get("发票代码"))
    if not number:
        raise ValueError("缺少发票号码")
    return code,number

def amount(value, field):
    s=txt(value).replace(",","")
    if not s: raise ValueError(f"{field}为空")
    try: n=Decimal(s)
    except Exception as exc: raise ValueError(f"{field}金额无效") from exc
    if not n.is_finite() or abs(n)>=Decimal("10000000000000000") or n!=n.quantize(Decimal(".01")):
        raise ValueError(f"{field}金额范围或分位精度异常")
    return n

def optional_decimal(value, scale="0.000001"):
    s=txt(value).replace(",","")
    if not s or s in PLACEHOLDERS: return None
    try: n=Decimal(s)
    except (InvalidOperation, ValueError, TypeError): return None
    if not n.is_finite() or abs(n)>=Decimal("10000000000000000"): return None
    return n.quantize(Decimal(scale))

def tax_rate(value, tax, net=None):
    s=txt(value)
    if s in ("免税","不征税","零税率","0%","0.00%"):
        if tax != 0: raise ValueError("免税/不征税行税额非零")
        return Decimal(0)
    if s in ("***", "＊＊＊", "*"):
        if net is None or net == 0:
            if tax != 0: raise ValueError("差额征税行未税金额为零但税额非零")
            return Decimal(0)
        eff = (abs(tax) / abs(net)).quantize(Decimal("0.000001"))
        if not eff.is_finite() or eff < 0 or eff > 1:
            raise ValueError("差额征税行推算税率超出有效范围")
        return eff
    try: n=Decimal(s[:-1])/100 if s.endswith("%") else Decimal(s)
    except Exception as exc: raise ValueError("税率缺失或无效") from exc
    if not n.is_finite() or n<0 or n>1 or n!=n.quantize(Decimal(".000001")): raise ValueError("税率超出有效范围")
    return n

def parse_date(value):
    if isinstance(value,datetime): return value.date()
    if isinstance(value,date): return value
    text=txt(value)
    try: return date.fromisoformat(text[:10].replace("/","-"))
    except ValueError as exc: raise ValueError("开票日期无效") from exc

def rows(sheet):
    it=sheet.iter_rows(values_only=True)
    headers=next(it,())
    names=[txt(v) or f"列{i+1}" for i,v in enumerate(headers)]
    if len(set(names))!=len(names): raise ValueError(f"{sheet.title}表头存在重复列")
    out=[]
    header_text=[txt(v) for v in headers]
    for idx,values in enumerate(it,2):
        if idx>MAX_ROWS: raise ValueError("单表行数超出限制，请拆分文件")
        if not any(txt(v) for v in values): continue
        # 税务系统多页导出会在每页重复打印表头，必须跳过多余表头行
        if [txt(v) for v in values]==header_text: continue
        out.append((idx,dict(zip(names,values))))
    return out

def json_row(row):
    return {k:txt(v) for k,v in row.items()}

def parse_workbook(data:bytes,direction:str,entity_name:str,entity_tax_id:str|None=None):
    if direction not in {"input","output"}: raise ValueError("发票方向无效")
    if len(data)>MAX_BYTES: raise ValueError("文件超过30MB")
    wb=load_workbook(BytesIO(data),read_only=True,data_only=True)
    try:
        if not {"发票基础信息","信息汇总表"}.issubset(wb.sheetnames):
            raise ValueError("需要税务导出的双表 Excel：发票基础信息、信息汇总表")
        base=rows(wb["发票基础信息"]); detail=rows(wb["信息汇总表"])
    finally: wb.close()
    errors=[]; grouped=defaultdict(list); invoices=[]; seen=set()
    raw=[{"sheet":"发票基础信息","source_row":i,"fields":json_row(r)} for i,r in base]+[
         {"sheet":"信息汇总表","source_row":i,"fields":json_row(r)} for i,r in detail]
    for i,r in base + detail:
        if txt(pick(r, "币种", "货币代码", "currency")).upper() not in ("", "人民币", "CNY"):
            errors.append(f"第{i}行非人民币，无法登记")
    for i,r in detail:
        try: grouped[identity(r)].append((i,r))
        except ValueError as exc: errors.append(f"信息汇总表第{i}行：{exc}")
    for i,r in base:
        try:
            # 税务导出的最后一行是“合计行”，不是发票，必须跳过
            seq=txt(r.get("序号"))
            if seq in {"合计行","合计","总计","小计"}:
                continue
            code,no=identity(r); key=(code,no)
            if key in seen: raise ValueError("基础信息表重复发票，禁止自动合并")
            seen.add(key)
            seller=pick(r,"销方名称","销售方名称")
            buyer=pick(r,"购买方名称","购方名称","买方名称")
            own,other=(buyer,seller) if direction=="input" else (seller,buyer)
            own_tax=pick(r,*("购方识别号","购买方识别号","购方纳税人识别号") if direction=="input" else ("销方识别号","销售方识别号","销方纳税人识别号"))
            if own!=entity_name.strip() or not other: raise ValueError("本方名称与经营主体不一致或缺少对方名称")
            if entity_tax_id and own_tax and own_tax.upper()!=entity_tax_id.strip().upper(): raise ValueError("本方税号与经营主体不一致")
            if pick(r,"币种") not in ("","CNY","人民币"): raise ValueError("当前仅支持人民币税务发票导出表")
            inv_status_raw=pick(r,"发票状态")
            if inv_status_raw not in ("","正常","正常发票","有效","全额红冲","部分红冲","已红冲","已红冲-全额","已红冲-部分","已作废","作废"):
                raise ValueError("发票状态需人工核验")
            is_void=inv_status_raw in ("已作废","作废")
            net=amount(r.get("金额"),"未税金额"); tax=amount(r.get("税额"),"税额"); gross=amount(r.get("价税合计"),"价税合计")
            if net+tax!=gross or gross==0: raise ValueError("价税合计不平或为零")
            red=gross<0
            flag=pick(r,"是否正数发票")
            if flag and flag not in ("是","否"): raise ValueError("正数发票标识无效")
            if flag and (flag=="否")!=red: raise ValueError("红蓝字与金额符号不一致")
            raw_lines=[]
            for j,d in grouped.get(key,[]):
                n=amount(d.get("金额"),f"明细{j}未税"); t=amount(d.get("税额"),f"明细{j}税额")
                name=pick(d,"货物或应税劳务名称","货物或应税劳务、服务名称","项目名称","商品名称")
                if not name: raise ValueError(f"明细{j}缺少货物或服务名称")
                if pick(d,"价税合计") and n+t!=amount(d.get("价税合计"),f"明细{j}价税合计"): raise ValueError(f"明细{j}价税不平")
                rate=tax_rate(d.get("税率"), t, n)
                raw_lines.append({"item_name":name[:255],"tax_rate":str(rate),"amount_excl_tax":str(n),"tax_amount":str(t),
                                  "spec":(pick(d,"规格型号") or None) if pick(d,"规格型号") not in PLACEHOLDERS else None,
                                  "unit":(pick(d,"单位") or None) if pick(d,"单位") not in PLACEHOLDERS else None,
                                  "quantity":optional_decimal(d.get("数量")),"unit_price":optional_decimal(d.get("单价"))})
            def _sum(rows,field): return sum(Decimal(x[field]) for x in rows)
            if raw_lines and _sum(raw_lines,"amount_excl_tax")==net and _sum(raw_lines,"tax_amount")==tax:
                lines=raw_lines
            else:
                # 航空行程单的“代收民航发展基金”是 0% 代收项，票面金额不含它；
                # 只有剔除代收项后恰好对平才接受，否则仍判为不一致。
                kept=[x for x in raw_lines if not (Decimal(x["tax_amount"])==0 and "代收" in x["item_name"])]
                if not kept or _sum(kept,"amount_excl_tax")!=net or _sum(kept,"tax_amount")!=tax:
                    raise ValueError("整票与明细未税或税额不一致")
                lines=kept
            remark=pick(r,"备注")
            original=pick(r,"原蓝字发票号码","被红冲蓝字发票号码","被红冲蓝字数电发票号码")
            if not original and red:
                m=re.search(r"(?:被红冲蓝字(?:数电)?发?票号码|对应正数发票[^号码]*号码)[：:\s]*([0-9A-Za-z-]+)",remark)
                original=m.group(1) if m else ""
            if original: original=identifier(original)
            invoices.append({"row":i,"invoice_no":no,"invoice_code":code,"invoice_type":pick(r,"发票票种","票种","发票类型") or "数电发票",
                "issue_date":parse_date(r.get("开票日期")).isoformat(),"counterparty_name":other,
                "is_red":red,"is_void":is_void,"original_invoice_no":original or None,"net":str(net),"tax":str(tax),"gross":str(gross),
                "remark":remark,"lines":lines})
        except (ValueError, ArithmeticError) as exc: errors.append(f"发票基础信息第{i}行：{exc}")
    if not base: errors.append("没有发票基础信息")
    for code,no in grouped.keys()-seen: errors.append(f"明细发票 {code}/{no} 无对应基础记录")
    # Current V2 DB unique key omits the invoice code; don't collapse distinct numbers.
    numbers=[r["invoice_no"] for r in invoices]
    if len(numbers)!=len(set(numbers)): errors.append("不同发票代码出现相同号码，现有数据库唯一键无法安全区分")
    return {"invoices":invoices,"errors":errors,"raw_rows":raw}
