import test from "node:test";
import assert from "node:assert/strict";
import {cashFlowTotals,ledgerStatus,uniqueHistoricalAccount} from "../src/modules/treasury/simpleLedger.ts";

test("linked history prevents pending classification",()=>{
 assert.equal(ledgerStatus(null,12,"unclaimed"),"已关联凭证");
 assert.equal(ledgerStatus(3,undefined,"unclaimed"),"已关联凭证");
 assert.equal(ledgerStatus(null,undefined,"unclaimed"),"待处理");
 assert.equal(ledgerStatus(null,undefined,"claimed_direct"),"已分类");
 assert.equal(ledgerStatus(3,undefined,"pending_approval"),"待审核");
 assert.equal(ledgerStatus(null,undefined,"claimed_suspense"),"待补分类");
});

test("cash totals keep currencies separate and preserve negative net",()=>{
 const result=cashFlowTotals([
  {direction:"in",currency_code:"CNY",total_amount:"100.00"},
  {direction:"out",currency_code:"CNY",total_amount:"120.00"},
  {direction:"in",currency_code:"USD",total_amount:"7.00"},
 ]);
 assert.deepEqual(result,[
  {currency:"CNY",income:100,expense:120,net:-20},
  {currency:"USD",income:7,expense:0,net:7},
 ]);
});
test("only one non-bank historical account is offered",()=>{
 const accounts=[{id:1,code:"1002001"},{id:2,code:"5602007"},{id:3,code:"5601006"}];
 assert.equal(uniqueHistoricalAccount([{subjects:{"1002001":"银行","5602007":"差旅"}}],accounts)?.id,2);
 assert.equal(uniqueHistoricalAccount([{subjects:{"5602007":"差旅","5601006":"销售"}}],accounts),undefined);
 assert.equal(uniqueHistoricalAccount([],accounts),undefined);
});
