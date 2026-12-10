export type ContractPdfFields = {
  contract_no?: string;
  name?: string;
  party_name?: string;
  party_tax_id?: string;
  signed_on?: string;
  gross_amount?: string;
};

export function extractContractFields(text: string): ContractPdfFields {
  const clean = text.replace(/[\u00a0\t]+/g, " ").replace(/\r/g, "\n").replace(/[：﹕]/g, ":").replace(/名\s+称/g, "名称").replace(/税\s+号/g, "税号");
  const capture = (pattern: RegExp) => clean.match(pattern)?.[1]?.trim().replace(/[，,。；;\s]+$/, "");
  const dateText = capture(/(?:签订日期|签署日期|签约日期|合同日期|签订时间)\s*[：:]?\s*((?:20)?\d{2}[年./-]\d{1,2}[月./-]\d{1,2}日?)/);
  const parsedDate = dateText?.replace(/[年月./]/g, "-").replace(/日$/, "").replace(/--+/g, "-");
  const amount = capture(/(?:合同总金额|合同金额|合同总价|合同价款|价税合计)\s*(?:[（(]?含税[）)]?)?\s*[：:]?\s*(?:人民币|RMB|CNY|¥|￥)?\s*([\d,]+(?:\.\d{1,2})?)/i);
  const taxId = capture(/(?:统一社会信用代码|纳税人识别号|税务登记号|税号)\s*[:：]?\s*([A-Za-z0-9-]{8,32})/i);
  const namedParty = capture(/^\s*(?:单位)?名称\s*[:：]?\s*([^\n]{2,128})/m);
  const parties = [
    capture(/(?:甲方|委托方|采购方|发包方)(?:名称)?\s*[:：]?\s*([^\n]{2,80})/),
    capture(/(?:乙方|受托方|供应方|承包方)(?:名称)?\s*[:：]?\s*([^\n]{2,80})/),
  ].filter(Boolean);
  const result: ContractPdfFields = {};
  const contractNo = capture(/(?:合同编号|协议编号|合同号)\s*[:：]?\s*([A-Za-z0-9_./-]{3,64})/);
  if (contractNo) result.contract_no = contractNo;
  const name = capture(/(?:合同名称|协议名称|项目名称)\s*[:：]?\s*([^\n]{2,120})/);
  if (name) result.name = name;
  if (parties[0] || namedParty) result.party_name = parties[0] || namedParty;
  if (taxId) result.party_tax_id = taxId;
  if (parsedDate && /^\d{4}-\d{1,2}-\d{1,2}$/.test(parsedDate)) {
    const [y, m, d] = parsedDate.split("-");
    result.signed_on = [y, m.padStart(2, "0"), d.padStart(2, "0")].join("-");
  }
  if (amount) result.gross_amount = amount.replace(/,/g, "");
  return result;
}
