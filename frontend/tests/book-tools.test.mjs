import test from "node:test";
import assert from "node:assert/strict";
import { openingTrial, bookCsv } from "../src/modules/ledger/bookTools.ts";

const accounts = [1,2,3].map(id => ({id, code:String(id)}));
const trial = (debit,credit="") => openingTrial(accounts, {
  1:{debit,credit},2:{debit:"0.20",credit:""},3:{debit:"",credit:"0.30"}
});
test("期初按分平衡", () => {
  assert.equal(trial("0.10").balanced,true);
  assert.equal(trial("0.11").balanced,false);
  assert.equal(trial("0.10").debit,"0.30");
});
for (const value of ["-1","1e2","0.100","abc"," "]) {
  test("拒绝非法金额 " + value, () => assert.ok(trial(value).problem));
}
test("同一科目不得同时填借贷", () => assert.ok(trial("0.20","0.10").problem));
test("导出保留负数并转义引号及公式", () => {
  assert.equal(bookCsv([['a"b',"-2.00"," =1+1"]]), "\uFEFF\"a\"\"b\",\"-2.00\",\"' =1+1\"");
});
