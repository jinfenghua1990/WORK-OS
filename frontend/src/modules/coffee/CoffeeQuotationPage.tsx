/// <reference types="vite/client" />
import { FileTextOutlined, PrinterOutlined } from "@ant-design/icons";
import { Alert, Button, Input, InputNumber, Select, Space, Popconfirm } from "antd";
import { useEffect, useState } from "react";
import { l1Api, type EntityItem, type PartyItem, type UserProfile } from "../../shared/api/l1";
import { coffeeApi, type B2BQuote, type CoffeeItemDTO, type WarehouseDTO } from "../../shared/api/coffee";
import "./coffee-quotation.css";

interface CoffeeQuotationPageProps {
  currentUser?: UserProfile;
  onNotify?: (msg: string) => void;
}

// 产品图（原始报价单截图裁剪，base64 内嵌，避免运行时外链）
const PRODUCT_IMG = "data:image/png;base64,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";

// B2B 报价单样板数据（取自原始报价单截图）
const sample = {
  date: "2026年12月17日",
  validDays: "5 天",
  seller: { company: "浙江柴本网络科技有限公司", unit: "", contact: "王经理", phone: "18167169949" },
  buyer: { receiver: "唐建国", phone: "18225993731", address: "合肥市肥东县大彭路联家产业园内馋嘴侠配送中心" },
  rows: [
    {
      no: 1,
      code: "6901721498876",
      name: "麦斯威尔三合一经典原味50条(13克*50)",
      qty: 2,
      unit: "箱",
      packPerBox: 20,
      packs: 40,
      unitPrice: 40.5,
      amount: 1620.0,
      remark: "",
      image: PRODUCT_IMG,
    },
  ],
  totalQty: 2,
  totalAmount: 1620.0,
  notes: [
    "1. 本次报价有效期5天，逾期请复询；",
    "2. 价格为含税报价；",
    "3. 发货库存：本次报价库存为实时更新，请下单前复询库存信息；",
    "4. 其他疑问欢迎联系我司垂询。",
    "5. 本次报价含运费。",
  ],
};

type Row = typeof sample.rows[number] & { no: number; packs: number; amount: number };

const fmtMoney = (n: number) =>
  n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

// 数字金额转人民币中文大写（支持到分，整数到兆）
const CN_DIGITS = ["零", "壹", "贰", "叁", "肆", "伍", "陆", "柒", "捌", "玖"];
const CN_UNITS = ["", "拾", "佰", "仟"];
const CN_GROUPS = ["", "万", "亿", "兆"];

function integerToCN(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return "零";
  const groups: string[] = [];
  let gi = 0;
  let rest = Math.floor(n);
  while (rest > 0) {
    const part = rest % 10000;
    if (part > 0) {
      let s = "";
      let zero = false;
      for (let p = 3; p >= 0; p--) {
        const d = Math.floor(part / Math.pow(10, p)) % 10;
        if (d === 0) {
          if (s) zero = true;
        } else {
          if (zero) { s += "零"; zero = false; }
          s += CN_DIGITS[d] + CN_UNITS[p];
        }
      }
      groups.unshift(s + CN_GROUPS[gi]);
    } else if (groups.length > 0 && !groups[0].startsWith("零")) {
      groups.unshift("零");
    }
    rest = Math.floor(rest / 10000);
    gi++;
  }
  return groups.join("").replace(/零+$/, "").replace(/零+/g, "零");
}

function amountToCN(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "零元整";
  const fen = Math.round(value * 100);
  const yuan = Math.floor(fen / 100);
  const jiao = Math.floor((fen % 100) / 10);
  const fenPart = fen % 10;
  let out = integerToCN(yuan) + "元";
  if (jiao === 0 && fenPart === 0) {
    return out + "整";
  }
  if (jiao > 0) out += CN_DIGITS[jiao] + "角";
  else if (fenPart > 0) out += "零";
  if (fenPart > 0) out += CN_DIGITS[fenPart] + "分";
  return out;
}

export function CoffeeQuotationPage(_props: CoffeeQuotationPageProps) {
  const [draft, setDraft] = useState(sample);
  const [customers, setCustomers] = useState<PartyItem[]>([]);
  const [products, setProducts] = useState<CoffeeItemDTO[]>([]);
  const [error, setError] = useState("");
  const [buyerName, setBuyerName] = useState("");
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [customerId, setCustomerId] = useState<number>();
  const [quoteDate, setQuoteDate] = useState(new Date().toLocaleDateString("sv-SE"));
  const [validDays, setValidDays] = useState(5);
  const [quotes, setQuotes] = useState<B2BQuote[]>([]);
  const [current, setCurrent] = useState<B2BQuote>();
  const [busy, setBusy] = useState(false);
  const [warehouses, setWarehouses] = useState<WarehouseDTO[]>([]);
  const [warehouseId, setWarehouseId] = useState<number>();
  const [dispatchDate, setDispatchDate] = useState(new Date().toLocaleDateString("sv-SE"));
  const [dispatchPrint, setDispatchPrint] = useState<{ dispatch_no: string; dispatch_date: string }>();
  useEffect(() => {
    if (!dispatchPrint) return;
    const done = () => setDispatchPrint(undefined);
    window.addEventListener("afterprint", done);
    window.print();
    return () => window.removeEventListener("afterprint", done);
  }, [dispatchPrint]);
  useEffect(() => {
    let active = true;
    setWarehouseId(undefined); setWarehouses([]);
    if (entityId) coffeeApi.warehouses(entityId).then(ws => {
      if (active) setWarehouses(ws.filter(w => w.is_active && w.is_sellable));
    }).catch(() => { if (active) setError("仓库档案读取失败"); });
    return () => { active = false; };
  }, [entityId]);
  const reloadQuotes = () => coffeeApi.b2bQuotes().then(r => setQuotes(r.items));
  useEffect(() => {
    let active = true;
    Promise.all([l1Api.parties(), coffeeApi.items(), l1Api.entities(), coffeeApi.b2bQuotes()]).then(([parties, items, es, qs]) => {
      if (!active) return;
      setCustomers(parties.filter(p => p.is_active && p.party_roles.includes("customer")));
      setProducts(items.filter(p => p.is_active && p.item_type === "finished"));
      setEntities(es.filter(e => e.is_active));
      setQuotes(qs.items);
    }).catch(() => { if (active) setError("客户或货品档案读取失败，请刷新后重试。"); });
    return () => { active = false; };
  }, []);

  const rows: Row[] = draft.rows.map((r, i) => ({
    ...r,
    no: i + 1,
    packs: r.qty * r.packPerBox,
    amount: Math.round(r.qty * r.packPerBox * r.unitPrice * 100) / 100,
  }));
  const totalAmount = Math.round(rows.reduce((sum, r) => sum + r.amount, 0) * 100) / 100;
  const Q = {
    ...draft,
    rows,
    totalAmount,
    totalQty: rows.reduce((sum, r) => sum + r.qty, 0),
    amountCN: amountToCN(totalAmount),
    date: quoteDate,
    validDays: validDays + " 天",
    seller: { ...draft.seller, company: entities.find(e => e.id === entityId)?.name ?? draft.seller.company },
    notes: draft.notes.map(n => n.replace(/有效期\d+天/g, "有效期" + validDays + "天")),
  };
  const updateRow = (index: number, changes: Partial<Row>) =>
    setDraft(d => ({ ...d, rows: d.rows.map((r, i) => i === index ? { ...r, ...changes } : r) }));
  const print = () => window.print();
  const loadQuote = (q: B2BQuote) => {
    setCurrent(q); setEntityId(q.entity_id); setCustomerId(q.customer_id); setBuyerName(q.customer_name);
    setQuoteDate(q.quote_date); setValidDays(q.valid_days);
    setDraft(d => ({ ...d, seller: { company: q.seller_name, unit: "", contact: q.seller_contact, phone: q.seller_phone },
      buyer: { receiver: q.receiver, phone: q.phone, address: q.address }, notes: q.notes.split("\n"),
      rows: q.lines.map((l, i) => ({ no: i + 1, code: l.sku_code, name: l.name, qty: l.boxes,
        unit: "箱", packPerBox: l.units_per_box, packs: l.boxes * l.units_per_box,
        unitPrice: Number(l.unit_price), amount: Number(l.amount), remark: l.remark, image: "" })) }));
  };
  const save = async () => {
    if (!entityId || !customerId || !quoteDate || !rows.length) { setError("请选择销售主体、客户、日期及货品。"); return; }
    const lines = rows.map(r => ({ item_id: products.find(p => p.entity_id === entityId && p.sku_code === r.code)?.id,
      boxes: r.qty, units_per_box: r.packPerBox, unit_price: String(r.unitPrice), remark: r.remark }));
    if (lines.some(l => !l.item_id || !Number.isInteger(l.boxes) || l.boxes <= 0 || l.units_per_box <= 0 || l.unit_price === "0")) {
      setError("请核对货品归属、数量、箱规和销售单价。"); return;
    }
    setBusy(true); setError("");
    try {
      const q = await coffeeApi.saveB2BQuote({ entity_id: entityId, customer_id: customerId, quote_date: quoteDate,
        valid_days: validDays, seller_contact: draft.seller.contact, seller_phone: draft.seller.phone,
        ...draft.buyer, notes: Q.notes.join("\n"), lines }, current?.id);
      loadQuote(q); await reloadQuotes(); _props.onNotify?.("报价单已保存");
    } catch (e) { setError(e instanceof Error ? e.message : "保存失败"); }
    finally { setBusy(false); }
  };
  const convert = async () => {
    if (!current) return;
    setBusy(true); setError("");
    try { const q = await coffeeApi.convertB2BQuote(current.id); loadQuote(q); await reloadQuotes(); _props.onNotify?.("已转销售订单，尚未扣减库存"); }
    catch (e) { setError(e instanceof Error ? e.message : "转单失败"); }
    finally { setBusy(false); }
  };
  const dispatch = async () => {
    if (!current || !warehouseId || !dispatchDate) return;
    setBusy(true); setError("");
    try {
      const result = await coffeeApi.dispatchB2BQuote(current.id, warehouseId, dispatchDate);
      _props.onNotify?.(result.dispatched_count ? "销售出库成功" : "订单已处理或未满足出库条件，请核对销售记录");
    } catch (e) { setError(e instanceof Error ? e.message : "出库失败"); }
    finally { setBusy(false); }
  };
  const printDispatch = async () => {
    if (!current) return;
    try {
      const dispatch = await coffeeApi.readB2BDispatch(current.id);
      loadQuote(current);
      setDispatchPrint(dispatch);
    }
    catch (e) { setError(e instanceof Error ? e.message : "尚未确认销售出库"); }
  };

  return (
    <div className="coffee-quotation-page">
      <div className="wos-page-header coffee-quotation-noprint">
        <div className="wos-page-title-row">
          <FileTextOutlined />
          <span className="wos-page-title">B2B 报价单</span>
        </div>
        <div className="wos-page-subtitle">B2B 咖啡项目 · 从现有客商及货品档案选择</div>
        <div className="wos-header-actions">
          <Button icon={<PrinterOutlined />} onClick={print}>打印 / 导出 PDF</Button>
          {current && <Button href={"/api/v1/coffee/b2b/quotations/" + current.id + "/excel"}>导出 Excel</Button>}
        </div>
      </div>
      <div className="coffee-quotation-noprint" style={{ marginBottom: 16 }}>
        {error && <Alert type="warning" message={error} />}
        <Space wrap style={{ marginBottom: 12 }}>
          <Select placeholder="销售主体" style={{ width: 220 }} value={entityId}
            options={entities.map(e => ({ value: e.id, label: e.name }))}
            onChange={id => { setEntityId(id); setDraft(d => ({ ...d, rows: [] })); }} />
          <Input type="date" value={quoteDate} onChange={e => setQuoteDate(e.target.value)} />
          <InputNumber min={1} max={365} precision={0} addonBefore="有效天数" value={validDays} onChange={v => setValidDays(v ?? 5)} />
          <Select showSearch optionFilterProp="label" placeholder="历史报价" style={{ width: 260 }}
            value={current?.id} options={quotes.map(q => ({ value: q.id, label: q.quote_no + " · " + q.customer_name }))}
            onChange={id => { const q = quotes.find(x => x.id === id); if (q) loadQuote(q); }} />
          <Button onClick={() => {
            setCurrent(undefined); setCustomerId(undefined); setBuyerName(""); setError("");
            setDraft(d => ({ ...d, buyer: { receiver: "", phone: "", address: "" }, rows: [] }));
          }}>新建报价</Button>
          <Button type="primary" loading={busy} disabled={current?.status === "converted"} onClick={() => void save()}>保存报价</Button>
          {current && <Popconfirm title="转为销售订单？保存后的报价将锁定。" onConfirm={() => void convert()}>
            <Button disabled={busy || current.status === "converted"}>转销售订单</Button>
          </Popconfirm>}
        </Space>
        {current?.status === "converted" && <Space wrap style={{ marginBottom: 12 }}>
          <Select placeholder="选择发货仓库" style={{ width: 220 }} value={warehouseId}
            options={warehouses.map(w => ({ value: w.id, label: w.name }))} onChange={setWarehouseId} />
          <Input type="date" value={dispatchDate} onChange={e => setDispatchDate(e.target.value)} />
          <Popconfirm title="确认实际发货并扣减库存？" onConfirm={() => void dispatch()}>
            <Button danger disabled={!warehouseId || busy}>确认销售出库</Button>
          </Popconfirm>
          <Button onClick={() => void printDispatch()}>打印销售出库单 / PDF</Button>
        </Space>}
        <Space wrap style={{ marginBottom: 12 }}>
          <Input placeholder="销售联系人" value={draft.seller.contact} style={{ width: 160 }}
            onChange={e => setDraft(d => ({ ...d, seller: { ...d.seller, contact: e.target.value } }))} />
          <Input placeholder="销售电话" value={draft.seller.phone} style={{ width: 160 }}
            onChange={e => setDraft(d => ({ ...d, seller: { ...d.seller, phone: e.target.value } }))} />
        </Space>
        <Space wrap>
          <Select showSearch optionFilterProp="label" placeholder="选择客户" style={{ width: 240 }}
            value={customerId || undefined}
            options={customers.map(p => ({ value: p.id, label: p.name }))}
            onChange={id => {
              const picked = customers.find(p => p.id === id);
              setCustomerId(id);
              setBuyerName(picked?.name ?? "");
              // 客户档案无收货人/电话/地址字段：仅将客户名带入收货人，不清空用户已填的电话、地址
              setDraft(d => ({ ...d, buyer: { ...d.buyer, receiver: picked?.name || d.buyer.receiver } }));
            }} />
          {(["receiver", "phone", "address"] as const).map((field, i) =>
            <Input key={field} style={{ width: i === 2 ? 300 : 150 }}
              placeholder={["收货人", "联系电话", "收货地址"][i]} value={draft.buyer[field]}
              onChange={e => setDraft(d => ({ ...d, buyer: { ...d.buyer, [field]: e.target.value } }))} />)}
        </Space>
        {rows.map((r, i) => <Space wrap key={i} style={{ marginTop: 8 }}>
          <Select showSearch optionFilterProp="label" style={{ width: 320 }} placeholder="选择货品"
            value={r.code || undefined} options={products.filter(p => p.entity_id === entityId).map(p => ({ value: p.sku_code, label: p.sku_code + " · " + p.name }))}
            onChange={sku => {
              const p = products.find(item => item.entity_id === entityId && item.sku_code === sku);
              if (p) {
                const refPrice = Number(p.latest_purchase_unit_cost);
                updateRow(i, {
                  code: p.sku_code,
                  name: p.name,
                  unit: p.uom_code || "箱",
                  // 带出最新采购成本作参考价，用户可改；0 或无成本时留 0 由用户填
                  unitPrice: Number.isFinite(refPrice) && refPrice > 0 ? refPrice : 0,
                });
              }
            }}
          />
          <InputNumber min={0} value={r.qty} addonBefore="数量" onChange={v => updateRow(i, { qty: v ?? 0 })} />
          <InputNumber min={0} precision={0} value={r.packPerBox} addonBefore="箱规" onChange={v => updateRow(i, { packPerBox: v ?? 0 })} />
          <InputNumber min={0} precision={2} value={r.unitPrice} addonBefore="单价/包" onChange={v => updateRow(i, { unitPrice: v ?? 0 })} />
          <Button onClick={() => setDraft(d => ({ ...d, rows: d.rows.filter((_, n) => n !== i) }))}>移除</Button>
        </Space>)}
        <Button style={{ marginTop: 8 }} disabled={rows.length >= 5} onClick={() => setDraft(d => ({ ...d,
          rows: [...d.rows, { no: d.rows.length + 1, code: "", name: "", qty: 1, unit: "箱", packPerBox: 1, packs: 1, unitPrice: 0, amount: 0, remark: "", image: "" }] }))}>添加货品</Button>
      </div>

      <div className="quotation-sheet">
        <table className="quotation-table">
          <thead>
            <tr>
              <th rowSpan={2} colSpan={6} className="qt-title">{dispatchPrint ? "B2B 销售出库单" : "报价单"}</th>
              <th colSpan={5} className="qt-teal qt-left">{dispatchPrint ? "出库日期：" + dispatchPrint.dispatch_date : "报价日期：" + Q.date}</th>
            </tr>
            <tr>
              <th colSpan={5} className="qt-teal qt-left">{dispatchPrint ? "出库单号：" + dispatchPrint.dispatch_no : "有效期限：" + Q.validDays}</th>
            </tr>
            <tr>
              <th colSpan={6} className="qt-teal qt-left qt-strong">销售单位信息：{Q.seller.company}</th>
              <th colSpan={5} className="qt-teal qt-left qt-strong">客户单位信息：{buyerName}</th>
            </tr>
            <tr>
              <th colSpan={6} className="qt-left">销售单位：{Q.seller.unit}</th>
              <th colSpan={5} className="qt-left">收货人：{Q.buyer.receiver}</th>
            </tr>
            <tr>
              <th colSpan={6} className="qt-left">联　系　人：{Q.seller.contact}</th>
              <th colSpan={5} className="qt-left">联系方式：{Q.buyer.phone}</th>
            </tr>
            <tr>
              <th colSpan={6} className="qt-left">手机号码：{Q.seller.phone}</th>
              <th colSpan={5} className="qt-left">收货地址：{Q.buyer.address}</th>
            </tr>
            <tr className="qt-head-row">
              <th>序号</th><th>产品图</th><th>产品编号</th><th>品名</th>
              <th>数量</th><th>单位</th><th>箱规</th><th>包数</th>
              <th>单价/包</th><th>总金额（含税）</th><th>备注</th>
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: Math.max(5, Q.rows.length) }, (_, i) => i).map((i) => {
              const r = Q.rows[i];
              return (
                <tr key={i}>
                  <td>{r?.no ?? ""}</td>
                  <td className="qt-img">{r?.image ? <img src={r.image} alt="产品图" /> : null}</td>
                  <td>{r?.code ?? ""}</td>
                  <td className="qt-left">{r?.name ?? ""}</td>
                  <td>{r?.qty ?? ""}</td>
                  <td>{r?.unit ?? ""}</td>
                  <td>{r?.packPerBox ?? ""}</td>
                  <td>{r?.packs ?? ""}</td>
                  <td className="qt-right">{r ? fmtMoney(r.unitPrice) : ""}</td>
                  <td className="qt-right">{r ? fmtMoney(r.amount) : ""}</td>
                  <td>{r?.remark ?? ""}</td>
                </tr>
              );
            })}
            <tr>
              <td colSpan={4} className="qt-strong qt-center">合计</td>
              <td className="qt-strong qt-center">{Q.totalQty}</td>
              <td colSpan={4} />
              <td className="qt-teal qt-right qt-strong">{fmtMoney(Q.totalAmount)}</td>
              <td />
            </tr>
            <tr>
              <td colSpan={9} />
              <td colSpan={2} className="qt-teal qt-strong">大写金额：{Q.amountCN}</td>
            </tr>
            <tr>
              <td colSpan={2} className="qt-strong qt-center">说明</td>
              <td colSpan={9} className="qt-left qt-notes">
                {dispatchPrint ? "收货人签字：________________    签收日期：________________" : Q.notes.map((n) => (<div key={n}>{n}</div>))}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}
