/// <reference types="vite/client" />
import { FileTextOutlined, PrinterOutlined } from "@ant-design/icons";
import { Alert, Button, Input, InputNumber, Select, Space } from "antd";
import { useEffect, useState } from "react";
import { l1Api, type PartyItem, type UserProfile } from "../../shared/api/l1";
import { coffeeApi, type CoffeeItemDTO } from "../../shared/api/coffee";
import "./coffee-quotation.css";

interface CoffeeQuotationPageProps {
  currentUser?: UserProfile;
  onNotify?: (msg: string) => void;
}

// B2B 报价单样板数据（取自原始报价单截图；后续可替换为表单/接口数据）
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
    },
  ],
  totalQty: 2,
  totalAmount: 1620.0,
  amountCN: "壹仟陆佰贰拾元整",
  notes: [
    "1. 本次报价有效期5天，逾期请复询；",
    "2. 价格为含税报价；",
    "3. 发货库存：本次报价库存为实时更新，请下单前复询库存信息；",
    "4. 其他疑问欢迎联系我司垂询。",
    "5. 本次报价含运费。",
  ],
};

const fmtMoney = (n: number) =>
  n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function CoffeeQuotationPage(_props: CoffeeQuotationPageProps) {
  const [draft, setDraft] = useState(sample);
  const [customers, setCustomers] = useState<PartyItem[]>([]);
  const [products, setProducts] = useState<CoffeeItemDTO[]>([]);
  const [error, setError] = useState("");
  const [buyerName, setBuyerName] = useState("");
  useEffect(() => {
    let active = true;
    Promise.all([l1Api.parties(), coffeeApi.items()]).then(([parties, items]) => {
      if (!active) return;
      setCustomers(parties.filter(p => p.is_active && p.party_roles.includes("customer")));
      setProducts(items.filter(p => p.is_active && p.item_type === "finished"));
    }).catch(() => { if (active) setError("客户或货品档案读取失败，请刷新后重试。"); });
    return () => { active = false; };
  }, []);
  const rows = draft.rows.map((r, i) => ({ ...r, no: i + 1, packs: r.qty * r.packPerBox,
    amount: Math.round(r.qty * r.packPerBox * r.unitPrice * 100) / 100 }));
  const totalAmount = Math.round(rows.reduce((sum, r) => sum + r.amount, 0) * 100) / 100;
  const Q = { ...draft, rows, totalAmount, totalQty: rows.reduce((sum, r) => sum + r.qty, 0),
    amountCN: totalAmount === sample.totalAmount ? sample.amountCN : "以数字金额为准" };
  const updateRow = (index: number, changes: Partial<typeof sample.rows[number]>) =>
    setDraft(d => ({ ...d, rows: d.rows.map((r, i) => i === index ? { ...r, ...changes } : r) }));
  const print = () => window.print();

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
        </div>
      </div>
      <div className="coffee-quotation-noprint" style={{ marginBottom: 16 }}>
        {error && <Alert type="warning" message={error} />}
        <Space wrap>
          <Select showSearch optionFilterProp="label" placeholder="选择客户" style={{ width: 240 }}
            value={buyerName || undefined} options={customers.map(p => ({ value: p.name, label: p.name }))}
            onChange={name => { setBuyerName(name); setDraft(d => ({ ...d, buyer: { receiver: "", phone: "", address: "" } })); }} />
          {(["receiver", "phone", "address"] as const).map((field, i) =>
            <Input key={field} style={{ width: i === 2 ? 300 : 150 }}
              placeholder={["收货人", "联系电话", "收货地址"][i]} value={draft.buyer[field]}
              onChange={e => setDraft(d => ({ ...d, buyer: { ...d.buyer, [field]: e.target.value } }))} />)}
        </Space>
        {rows.map((r, i) => <Space wrap key={i} style={{ marginTop: 8 }}>
          <Select showSearch optionFilterProp="label" style={{ width: 320 }} placeholder="选择货品"
            value={r.code || undefined} options={products.map(p => ({ value: p.sku_code, label: p.sku_code + " · " + p.name }))}
            onChange={sku => { const p = products.find(item => item.sku_code === sku); if (p) updateRow(i, { code: p.sku_code, name: p.name, unit: p.uom_code, unitPrice: 0, packPerBox: 1 }); }}
          />
          <InputNumber min={0} value={r.qty} addonBefore="数量" onChange={v => updateRow(i, { qty: v ?? 0 })} />
          <InputNumber min={0} precision={0} value={r.packPerBox} addonBefore="箱规" onChange={v => updateRow(i, { packPerBox: v ?? 0 })} />
          <InputNumber min={0} precision={2} value={r.unitPrice} addonBefore="单价/包" onChange={v => updateRow(i, { unitPrice: v ?? 0 })} />
          <Button onClick={() => setDraft(d => ({ ...d, rows: d.rows.filter((_, n) => n !== i) }))}>移除</Button>
        </Space>)}
        <Button style={{ marginTop: 8 }} disabled={rows.length >= 5} onClick={() => setDraft(d => ({ ...d,
          rows: [...d.rows, { no: d.rows.length + 1, code: "", name: "", qty: 1, unit: "箱", packPerBox: 1, packs: 1, unitPrice: 0, amount: 0, remark: "" }] }))}>添加货品</Button>
      </div>

      <div className="quotation-sheet">
        <table className="quotation-table">
          <thead>
            <tr>
              <th rowSpan={2} colSpan={6} className="qt-title">报价单</th>
              <th colSpan={5} className="qt-teal qt-left">报价日期：{Q.date}</th>
            </tr>
            <tr>
              <th colSpan={5} className="qt-teal qt-left">有效期限：{Q.validDays}</th>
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
            {[0, 1, 2, 3, 4].map((i) => {
              const r = Q.rows[i];
              return (
                <tr key={i}>
                  <td>{r?.no ?? ""}</td>
                  <td className="qt-img" />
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
                {Q.notes.map((n) => (<div key={n}>{n}</div>))}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}
