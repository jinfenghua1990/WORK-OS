import { useEffect, useRef, useState } from "react";
import { Button, Modal, Space, Tag } from "antd";
import type { InvoicePreviewDTO, InvoicePreviewLineDTO } from "../../shared/api/l3";
import "./invoice-preview.css";

const show = (value?: string | null) => (value && String(value).trim() ? String(value) : "—");

const RATE_COLORS: Record<string, string> = { "13": "blue", "9": "cyan", "6": "purple", "3": "orange", "1": "gold", "0": "default" };

function rateTag(rate?: string | null) {
  const text = (rate || "").trim();
  if (!text) return "—";
  if (/免税|不征税/.test(text)) return <Tag>免税</Tag>;
  const key = text.replace("%", "").replace(/\.0+$/, "").trim();
  return <Tag color={RATE_COLORS[key] ?? "default"}>{text}</Tag>;
}

const toNumber = (value?: string | null): number | null => {
  if (value === null || value === undefined || !String(value).trim()) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
};

const formatNumber = (value: number): string => {
  const rounded = Math.round(value * 1e6) / 1e6;
  return String(rounded);
};

/**
 * 原件汇总表常常只有金额，没有数量与单价（如铁路票只有票价）。
 * 这里按金额推定 数量=1、单价=金额，并在界面上明确标注为推定值，避免看起来"缺列"。
 */
function resolveLine(line: InvoicePreviewLineDTO) {
  const quantity = toNumber(line.quantity);
  const price = toNumber(line.price);
  const amount = toNumber(line.amount);

  const derivedQuantity = quantity === null && amount !== null;
  const quantityShown = derivedQuantity ? 1 : quantity;

  const derivedPrice = price === null && amount !== null && quantityShown !== null && quantityShown !== 0;
  const priceShown = derivedPrice ? (amount as number) / (quantityShown as number) : price;

  return {
    quantityText: quantityShown === null ? "—" : formatNumber(quantityShown),
    priceText: priceShown === null ? "—" : formatNumber(priceShown),
    derivedQuantity,
    derivedPrice,
  };
}

export function InvoicePreview({
  data,
  loading,
  error,
  close,
  project,
  actions,
  processing, embedded=false,
}: {
  data: InvoicePreviewDTO | null;
  loading: boolean;
  error?: string;
  close: () => void;
  project: string;
  actions?: React.ReactNode;
  processing?: React.ReactNode; embedded?:boolean;
}) {
  const [large,setLarge]=useState(false);
  const [zoom,setZoom]=useState(1);
  const [ratio,setRatio]=useState(()=>{try{return Math.max(28,Math.min(60,Number(localStorage.getItem("invoice.paper.share"))||40))}catch{return 40}});
  const paper=useRef<HTMLElement>(null);
  const [paperWidth,setPaperWidth]=useState(520);
  useEffect(()=>{
    if(!embedded||!paper.current)return;
    const observer=new ResizeObserver(([entry])=>{if(entry.contentRect.width)setPaperWidth(entry.contentRect.width)});
    observer.observe(paper.current);
    return ()=>observer.disconnect();
  },[embedded]);
  const content=<div className={processing ? "invoice-preview invoice-desk"+(embedded?" embedded-desk":large?" expanded":"") : "invoice-preview"}
      style={embedded?{gridTemplateColumns:`minmax(0,${ratio}fr) 9px minmax(0,${100-ratio}fr)`}:undefined}>
          <section ref={paper} className="desk-paper">
          {loading?<p>正在读取票面…</p>:!data||error?<p role="alert">{error||"票面暂不可用，请核对原始文件。"}</p>:<>
          <div className="preview-notice">
            <strong>模拟票面 · 非税务原件</strong>
            {embedded?<Space size={2}>
              <Button size="small" aria-label="缩小票面" disabled={zoom<=0.6} onClick={()=>setZoom(v=>Math.max(0.6,v-0.1))}>−</Button>
              <Button size="small" title="恢复自适应" onClick={()=>setZoom(1)}>{Math.round(zoom*100)}%</Button>
              <Button size="small" aria-label="放大票面" disabled={zoom>=2} onClick={()=>setZoom(v=>Math.min(2,v+0.1))}>＋</Button>
            </Space>:processing&&<Button size="small" onClick={()=>setLarge(!large)}>{large?"恢复分屏":"放大票面"}</Button>}
            <span title={data.source}>{data.restored ? `根据原始 Excel 数据还原，原始文件：${data.source}` : "根据发票台账明细还原"}</span>
          </div>
          <div className="invoice-paper-scroll">
            <article style={embedded?{zoom:Math.max(.42,Math.min(1,(paperWidth-16)/720))*zoom,minWidth:720,boxSizing:"border-box"}:undefined}
              onDoubleClick={embedded?()=>setZoom(z=>z===1?1.5:1):undefined} className="invoice-paper" aria-label="发票模拟票面">
              <div className="invoice-paper-heading">
                <div className="invoice-watermark" aria-hidden="true">模拟预览</div>
                <h2>{show(data.record.type)}</h2>
                <div className="invoice-title-rule" />
                <div className="invoice-paper-meta">
                  <div>发票号码：<b>{show(data.record.number)}</b></div>
                  <div>开票日期：<b>{show(data.record.date)}</b></div>
                  {data.record.code && <div>发票代码：<b>{show(data.record.code)}</b></div>}
                </div>
              </div>
              <div className="invoice-party-grid">
                <div className="invoice-party">
                  <div className="invoice-side-title">购买方信息</div>
                  <div className="invoice-party-content">
                    <div><span>名称：</span><b>{show(data.record.buyer)}</b></div>
                    <div><span>纳税人识别号：</span><b>{show(data.extra.buyer_tax_id)}</b></div>
                  </div>
                </div>
                <div className="invoice-party">
                  <div className="invoice-side-title">销售方信息</div>
                  <div className="invoice-party-content">
                    <div><span>名称：</span><b>{show(data.record.seller)}</b></div>
                    <div><span>纳税人识别号：</span><b>{show(data.extra.seller_tax_id)}</b></div>
                  </div>
                </div>
              </div>
              <table className="invoice-paper-table">
                <colgroup>
                  <col className="col-item" /><col className="col-spec" /><col className="col-unit" /><col className="col-qty" />
                  <col className="col-price" /><col className="col-amount" /><col className="col-rate" /><col className="col-tax" />
                </colgroup>
                <thead>
                  <tr>
                    <th>项目名称</th><th>规格型号</th><th>单位</th><th>数量</th>
                    <th>单价</th><th>金额</th><th>税率</th><th>税额</th>
                  </tr>
                </thead>
                <tbody>
                  {data.lines.length ? (
                    data.lines.map((line, index) => {
                      const resolved = resolveLine(line);
                      return (
                        <tr key={index}>
                          <td>{show(line.name)}</td>
                          <td>{show(line.spec)}</td>
                          <td>{show(line.unit)}</td>
                          <td className={resolved.derivedQuantity ? "invoice-derived" : undefined}
                              title={resolved.derivedQuantity ? "原件未提供数量，按 1 推定" : undefined}>
                            {resolved.quantityText}
                          </td>
                          <td className={resolved.derivedPrice ? "invoice-derived" : undefined}
                              title={resolved.derivedPrice ? "原件未提供单价，按 金额÷数量 推定" : undefined}>
                            {resolved.priceText}
                          </td>
                          <td>{show(line.amount)}</td>
                          <td>{rateTag(line.rate)}</td>
                          <td>{show(line.tax)}</td>
                        </tr>
                      );
                    })
                  ) : (
                    <tr><td colSpan={8} className="invoice-no-lines">原始汇总表中未找到对应明细</td></tr>
                  )}
                </tbody>
                <tfoot>
                  <tr>
                    <th colSpan={5}>合计</th>
                    <td>{show(data.record.net)}</td>
                    <td />
                    <td>{show(data.record.tax)}</td>
                  </tr>
                </tfoot>
              </table>
              <div className="invoice-grand-total">
                <span className="invoice-grand-label">价税合计</span>
                <span className="invoice-total-value">{show(data.record.total)}</span>
                <span className="invoice-status">发票状态：{show(data.record.invoice_status)}</span>
              </div>
              <div className="invoice-remarks">
                <span className="invoice-side-title">备注</span>
                <span>{show(data.extra.remark)}</span>
              </div>
              <div className="invoice-paper-bottom">开票人：{show(data.extra.issuer)}</div>
            </article>
            {data.lines.some((line) => {
              const resolved = resolveLine(line);
              return resolved.derivedQuantity || resolved.derivedPrice;
            }) && (
              <div className="invoice-derived-note">
                标注为浅色的数量 / 单价为按金额推定的参考值（原件汇总表未提供），金额、税率、税额均为原件数据。
              </div>
            )}
          </div>
          </>}
          </section>
          {embedded&&<div className="desk-divider" role="separator" aria-label="拖动调整票面宽度" aria-orientation="vertical"
            onPointerDown={e=>e.currentTarget.setPointerCapture(e.pointerId)}
            onPointerMove={e=>{
              if(!e.currentTarget.hasPointerCapture(e.pointerId))return;
              const box=e.currentTarget.parentElement!.getBoundingClientRect();
              const share=Math.min(60,Math.max(28,Math.round(100*(e.clientX-box.left)/box.width)));
              setRatio(share);
              try{localStorage.setItem("invoice.paper.share",String(share))}catch{/* optional */}
            }}/>}
          {!embedded&&<div className="preview-processing">
            {data&&<Tag color={data.record.is_red ? "red" : "blue"}>{data.record.is_red ? "红字发票" : "财务加工"}</Tag>}
            {project&&<span>项目归属：{project}</span>}
            <Space wrap style={{ marginLeft: "auto" }}>{actions}</Space>
          </div>}
          {processing && <div className="preview-processing-detail">{processing}</div>}
        </div>;
  if(embedded)return content;
  return (<Modal open centered maskClosable={false} onCancel={close} footer={null} width={processing?"min(96vw, 1560px)":1060} title={processing?"发票与财务处理":"发票模拟预览"} destroyOnClose className="invoice-preview-modal">
    {content}</Modal>
  );
}

export function InvoicePreviewFooter({ close }: { close: () => void }) {
  return <Button onClick={close}>关闭</Button>;
}
