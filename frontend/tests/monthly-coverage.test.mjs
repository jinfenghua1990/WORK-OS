import test from "node:test";
import assert from "node:assert/strict";
import { coverageFor } from "../src/modules/evidence/monthlyCoverage.ts";

function file(a,b,entity=1,storage="r2",month="2026-12",category="sales_ledger") {
  return { period_code:month, period_start:month+"-"+String(a).padStart(2,"0"), period_end:month+"-"+String(b).padStart(2,"0"), file_category:category, entity_id:entity, storage_backend:storage };
}
const cases=[
  ["empty",[],0,false,1],["full month",[file(1,31)],31,true,1],
  ["missing start",[file(11,31)],21,false,1],
  ["missing middle",[file(1,10),file(16,31)],26,false,1],
  ["missing end",[file(1,21)],21,false,1],
  ["overlapping supplements",[file(1,20),file(15,31)],31,true,1],
  ["different entities",[file(1,15,1),file(16,31,2)],15,false,1],
  ["legacy local archive",[file(1,31,1,"local")],0,false,1],
  ["no selected entity",[file(1,15,1),file(16,31,2)],0,false,undefined],
  ["different category",[file(1,31,1,"r2","2026-12","bank_statement")],0,false,1],
  ["previous month",[file(1,30,1,"r2","2026-11")],0,false,1],
  ["cross month",[{...file(1,31),period_end:"2027-01-01"}],0,false,1],
  ["invalid reversed dates",[file(20,10)],0,false,1],
];
for(const [name,files,days,complete,entity] of cases) test(name,()=>{
  const result=coverageFor(files,"sales_ledger","2026-12",entity);
  assert.equal(result.coveredDays,days);assert.equal(result.complete,complete);assert.equal(result.totalDays,31);
});
test("leap February",()=>{const r=coverageFor([file(1,29,1,"r2","2028-02")],"sales_ledger","2028-02",1);assert.equal(r.coveredDays,29);assert.equal(r.complete,true);});
test("invalid calendar dates", () => {
  assert.equal(coverageFor([file(1,30,1,"r2","2026-02")],"sales_ledger","2026-02",1).coveredDays,0);
});
