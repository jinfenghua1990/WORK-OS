import test from "node:test";
import assert from "node:assert/strict";

import { buildCsv, escapeCsvCell } from "../src/shared/utils/csv.ts";

test("escapeCsvCell guards spreadsheet formula prefixes and quotes embedded quotes", () => {
  assert.equal(escapeCsvCell("=SUM(A1:A2)"), `"'=SUM(A1:A2)"`);
  assert.equal(escapeCsvCell("+100"), `"'+100"`);
  assert.equal(escapeCsvCell("-50"), `"'-50"`);
  assert.equal(escapeCsvCell("@cmd"), `"'@cmd"`);
  assert.equal(escapeCsvCell('A "quoted" value'), `"""A ""quoted"" value"""`.replace(/^"""/, '"').replace(/"""$/, '"'));
  assert.equal(escapeCsvCell(null), `""`);
});

test("buildCsv joins headers and rows with CRLF", () => {
  const csv = buildCsv(["日期", "摘要", "金额"], [
    ["2027-01-02", "测试,含逗号", "123.45"],
    ["2027-01-03", "=MALICIOUS()", "-10.00"],
  ]);
  assert.equal(
    csv,
    `"日期","摘要","金额"\r\n"2027-01-02","测试,含逗号","123.45"\r\n"2027-01-03","'=MALICIOUS()","'-10.00"`,
  );
});
