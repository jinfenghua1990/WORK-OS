/// <reference types="vite/client" />
import { FileTextOutlined, PrinterOutlined } from "@ant-design/icons";
import { Button } from "antd";
import type { UserProfile } from "../../shared/api/l1";
import "./coffee-quotation.css";

interface CoffeeQuotationPageProps {
  currentUser?: UserProfile;
  onNotify?: (msg: string) => void;
}

// B2B 报价单样板数据（取自原始报价单截图；后续可替换为表单/接口数据）
const Q = {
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
  const print = () => window.print();

  return (
    <div className="coffee-quotation-page">
      <div className="wos-page-header coffee-quotation-noprint">
        <div className="wos-page-title-row">
          <FileTextOutlined />
          <span className="wos-page-title">B2B 报价单</span>
        </div>
        <div className="wos-page-subtitle">咖啡项目 · 报价单样板（数据取自原始报价单截图）</div>
        <div className="wos-header-actions">
          <Button icon={<PrinterOutlined />} onClick={print}>打印 / 导出 PDF</Button>
        </div>
      </div>

      <div className="quotation-sheet">
        <table className="quotation-table">
          <thead>
            {/* 标题跨两行；右上为报价日期、有效期（各占后5列） */}
            <tr>
              <th rowSpan={2} colSpan={6} className="qt-title">报价单</th>
              <th colSpan={5} className="qt-teal qt-left">报价日期：{Q.date}</th>
            </tr>
            <tr>
              <th colSpan={5} className="qt-teal qt-left">有效期限：{Q.validDays}</th>
            </tr>
            {/* 销售/客户信息标题 */}
            <tr>
              <th colSpan={6} className="qt-teal qt-left qt-strong">销售单位信息：{Q.seller.company}</th>
              <th colSpan={5} className="qt-teal qt-left qt-strong">客户单位信息：</th>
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
            {/* 列头（11列） */}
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
            {/* 合计：4 + 1 + 4 + 1 + 1 = 11列 */}
            <tr>
              <td colSpan={4} className="qt-strong qt-center">合计</td>
              <td className="qt-strong qt-center">{Q.totalQty}</td>
              <td colSpan={4} />
              <td className="qt-teal qt-right qt-strong">{fmtMoney(Q.totalAmount)}</td>
              <td />
            </tr>
            {/* 大写金额：9 + 2 = 11列 */}
            <tr>
              <td colSpan={9} />
              <td colSpan={2} className="qt-teal qt-strong">大写金额：{Q.amountCN}</td>
            </tr>
            {/* 说明：2 + 9 = 11列 */}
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
