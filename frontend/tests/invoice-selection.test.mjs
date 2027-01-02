import test from "node:test";
import assert from "node:assert/strict";
import {eligibleInvoiceIds,selectedRows,invoiceTotals} from "../src/modules/treasury/invoiceSelection.ts";
const row = id => ({id,is_red:false,tax_status:"pending"});
test("跨页保留可编辑发票，排除红字、作废、关联凭证和未知行",()=>{
 const page1=eligibleInvoiceIds([1,2],[],[row(1),{...row(2),is_red:true}]);
 const page2=eligibleInvoiceIds([1,2,3,4,5,6],page1,[row(3),{...row(4),tax_status:"void"},{...row(5),journal_entry_id:2}]);
 assert.deepEqual(page2,[1,3]);
 assert.deepEqual(eligibleInvoiceIds([1,3],page2,[{...row(1),journal_entry_id:42}]),[3]);
 assert.deepEqual(eligibleInvoiceIds([1],page2,[row(1)]),[1]);
 assert.deepEqual(eligibleInvoiceIds([],page2,[row(1)]),[]);
});

test("跨页金额按币种汇总，红字抵减，取消后移除，重读后更新",()=>{
 const make=(id,net,tax,total,currency_code="CNY")=>({id,amount_excl_tax:net,tax_amount:tax,total_amount:total,currency_code});
 const first=make(1,"100.11","13.01","113.12");
 const rows=selectedRows([1,2,3],[first],[make(2,"-20","-2.6","-22.6"),make(3,"12","0","12","USD")]);
 assert.deepEqual(invoiceTotals(rows),[{currency:"CNY",values:[80.11,10.41,90.52]},{currency:"USD",values:[12,0,12]}]);
 assert.deepEqual(invoiceTotals(selectedRows([1],rows,[make(1,"2","0.1","2.1")])),[{currency:"CNY",values:[2,0.1,2.1]}]);
 assert.deepEqual(selectedRows([],rows,[]),[]);
});
test("历史票可批量设置本地科目标记，保留原账和作废限制",()=>{
 const rows=[{...row(1),is_red:true,archive_readonly:true},{...row(2),journal_entry_id:1,archive_readonly:true},{...row(3),tax_status:"void",archive_readonly:true}];
 assert.deepEqual(eligibleInvoiceIds([1,2,3],[],rows),[1,2]);
});

test("invoiceTotals 精确十进制累加不产生浮点尾差",()=>{
 const rows=[
   {currency_code:"CNY",amount_excl_tax:"0.10",tax_amount:"0.01",total_amount:"0.11"},
   {currency_code:"CNY",amount_excl_tax:"0.20",tax_amount:"0.02",total_amount:"0.22"},
   {currency_code:"CNY",amount_excl_tax:"19.99",tax_amount:"2.5987",total_amount:"22.5887"},
 ];
 assert.deepEqual(invoiceTotals(rows),[{currency:"CNY",values:[20.29,2.6287,22.9187]}]);
});
