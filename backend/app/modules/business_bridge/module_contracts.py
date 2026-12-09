"""Explicit future module boundaries; pure reusable rules, never posts to storage."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
from .rules import amount

@dataclass(frozen=True)
class Module:
    patch: str
    name: str
    owner: str
    dependencies: tuple[str,...]
    status: str
    contract: str

MODULES = (
    Module("03","发票归属与项目联动","business_bridge",("treasury","foundation","ledger"),"implemented_pending_integration","business-bridge"),
    Module("04","银行流水与核销","treasury",("business_bridge","ledger"),"contract_only","treasury/bank"),
    Module("05","展会档案与合同","projects",("business_bridge",),"contract_only","projects/exhibitions"),
    Module("06","咖啡主档与采购到货","coffee",("business_bridge","ledger"),"contract_only","coffee/procurement"),
    Module("07","FIFO库存与耗材","coffee",("06","ledger"),"contract_only","coffee/inventory"),
    Module("08","销售出库与成本结转","coffee",("07","evidence","ledger"),"contract_only","coffee/sales"),
    Module("09","ALSVID财务接口","projects",("business_bridge","ledger"),"contract_only","external/alsvid"),
    Module("10","项目利润与经营总览","analytics",("04","05","06","07","08","09","ledger"),"contract_only","analytics"),
)

def bank_identity(*, account:str, occurred_at:datetime, serial:str, direction:str, currency:str, value:Decimal)->str:
    """Stable identity from original fields. Do not truncate raw keys or use a date alone."""
    if not account.strip() or not serial.strip() or occurred_at.tzinfo is None:
        raise ValueError("账号、流水号、完整带时区时间必填；缺失需人工核验")
    if direction not in {"in","out"} or len(currency)!=3 or amount(value)<=0:
        raise ValueError("银行交易方向、币种或金额无效")
    from datetime import timezone
    canonical=[account.strip(),occurred_at.astimezone(timezone.utc).isoformat(),serial.strip(),direction,currency.upper(),format(amount(value),".4f")]
    return hashlib.sha256(json.dumps(canonical,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

@dataclass(frozen=True)
class Lot:
    id: int
    arrival_date: date
    remaining: Decimal
    unit_cost: Decimal

def fifo_plan(lots:list[Lot], quantity:Decimal, *, as_of:date):
    """Return immutable consumption plan; caller must lock warehouse/SKU lots and post atomically."""
    quantity=amount(quantity)
    if quantity<=0:raise ValueError("出库数量必须大于0")
    if len({lot.id for lot in lots})!=len(lots):raise ValueError("批次重复")
    result=[]
    for lot in sorted(lots,key=lambda l:(l.arrival_date,l.id)):
        available=amount(lot.remaining)
        if available<0 or not lot.unit_cost.is_finite() or lot.unit_cost<0:raise ValueError("无效批次")
        if lot.arrival_date>as_of or available==0:continue
        used=min(quantity,available)
        result.append((lot.id,used,used*lot.unit_cost))
        quantity-=used
        if quantity==0:return result
    raise ValueError("库存不足或批次实际入库日期晚于出库日期")

def external_event_key(source:str, event_id:str, event_type:str, payload:dict)->tuple[str,str]:
    """Contract for dedup and content conflict detection, not an enabled external endpoint."""
    if source!="ALSVID-OS" or not event_id.strip() or not event_type.strip():raise ValueError("外部事件身份无效")
    encoded=json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
    identity=hashlib.sha256(json.dumps([source,event_id],separators=(",",":")).encode()).hexdigest()
    body=hashlib.sha256(event_type.encode()+b"\0"+encoded).hexdigest()
    return identity,body
