import { Button, Modal, Space, Tag } from "antd";
import type { InvoicePreviewDTO } from "../../shared/api/l3";
import "./invoice-preview.css";

const show = (value?: string | null) => (value && String(value).trim() ? String(value) : "—");

export function InvoicePreview({
  data,
  loading,
  error,
  close,
  project,
  actions,
}: {
  data: InvoicePreviewDTO | null;
  loading: boolean;
  error?: string;
  close: () => void;
  project: string;
  actions?: React.ReactNode;
}) {
  return (
    <Modal open onCancel={close} footer={null} width={1120} title="发票模拟预览" destroyOnClose className="invoice-preview-modal">
      {loading ? (
        <p>正在读取原始文件…</p>
      ) : error ? (
        <p style={{ color: "#cf1322" }}>{error}</p>
      ) : !data ? (
        <p>无法读取发票明细，请检查原始文件。</p>
      ) : (
        <div className="invoice-preview">
          <div className="preview-notice">
            <strong>模拟票面 · 非税务原件</strong>
            <span>{data.source ? `根据原始 Excel 数据还原，原始文件：${data.source}` : "原始文件不可读，按台账数据还原"}</span>
          </div>
          {!data.restored && <div className="preview-partial">未找到可读的原始 Excel，规格型号、单位、数量、单价等列可能为空。</div>}
          <div className="invoice-paper-scroll">
            <article className="invoice-paper" aria-label="发票模拟票面">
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
                    data.lines.map((line, index) => (
                      <tr key={index}>
                        <td>{show(line.name)}</td>
                        <td>{show(line.spec)}</td>
                        <td>{show(line.unit)}</td>
                        <td>{show(line.quantity)}</td>
                        <td>{show(line.price)}</td>
                        <td>{show(line.amount)}</td>
                        <td>{show(line.rate)}</td>
                        <td>{show(line.tax)}</td>
                      </tr>
                    ))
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
          </div>
          <div className="preview-processing">
            <Tag color={data.record.is_red ? "red" : "blue"}>{data.record.is_red ? "红字发票" : "财务加工"}</Tag>
            <span>项目归属：{project || "待归属"}</span>
            <Space style={{ marginLeft: "auto" }}>{actions}</Space>
          </div>
        </div>
      )}
    </Modal>
  );
}

export function InvoicePreviewFooter({ close }: { close: () => void }) {
  return <Button onClick={close}>关闭</Button>;
}
