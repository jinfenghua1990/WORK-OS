import { Alert, Button, Space, Input, Modal, Select, Table, Tag, Tooltip, Upload, message } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";

type Category = {group:string;category:string;subject_code:string;local_account?:{id:number;code:string;name:string}|null;debit:string;credit:string;lines:number;vouchers:number};
type Workflow = {category:string;lines:number;vouchers:number;debit:string;credit:string;
  destination?:string;path?:string;evidence_needed?:string};
type Result = {vouchers:number;lines:number;categories:Category[];workflow_categories:Workflow[]};
type Detail = {voucher_id:number;period:string;voucher_no:string;line_no:number;memo:string;debit:string;credit:string};
type BankRow = {period_ym:string;voucher_no:string;voucher_date:string;line_no:number;account_code:string;account_name:string;memo:string;debit:string;credit:string;candidate_transaction_ids:number[];status:string;transactions:{id:number;date:string;summary:string;counterparty:string;claim_status:string}[]};
type Coverage = {invoice_id:number;number:string;direction:string;category:string;date:string;total:string;allocation:string;classification:string;businesses:string[];target_kinds:string[];voucher_subjects:{code:string;name:string}[];subject_candidates?:{code:string;name:string}[];amount_candidates?:{voucher_id:number;voucher_no:string;period:string;line_no:number;name:string;amount:string;memo:string}[];tax_status:string;has_project:boolean;has_live_journal:boolean};
type CoverageSummary = {direction:string;category:string;allocation:string;classification:string;count:number};
type Mapping = {direction:string;category:string;count:number;businesses:string[];subjects:string[];
  without_reference:number;without_project:number;pending_tax:number;unclassified:number;
  destination:string;path:string;evidence_needed:string};
type TrialRow = Record<string,string>;
type TrialPeriod = {period:string;rows:TrialRow[];source_sha256:string};
type TaxCoverage = {period:string;tax_lines:number;vouchers:number;subjects:string[];debit:string;credit:string;reconciliation_statuses:string[]};
type TaxComparison = {period:string;direction:string;invoice_count:number;red_count:number;invoice_tax:string;booked_tax:string;difference:string;status:string;tax_statuses:Record<string,number>;voucher_refs:string[]};
type MonthlyCoverage = Record<string,string|number> & {period:string};
type UncategorizedInvoice = {id:number;number:string;date:string;direction:string;total:string;tax_status:string;source_system:string};
type AuxiliaryRow = {voucher_id:number;period:string;voucher_no:string;line_no:number;subject:string;source_id:string;type_code:string;name:string;code:string;resolved:boolean;party_candidates:number[];subledger_candidates:number[]};
type AssetPayrollRow = {period:string;category:string;code:string;name:string;status:string;voucher_debit:string;voucher_credit:string;debit_difference:string;credit_difference:string;balance_difference:string;references:{voucher_no:string;line_no:number;subject_code:string}[]};
type GapRow = Workflow & {record_counts:Record<string,number>;coverage:string};
type ReconstructionRow = {voucher_id:number;period:string;voucher_no:string;workflows:string[];
  invoice_references:{invoice_id:number;number:string;category?:string;destination:string;direction:string}[];
  bank_candidates:{line_no:number;transaction_ids:number[]}[];
  needs_review:boolean;status:string};
type LineReview = {invoice_id:number;number:string;line_count:number;multiple_rates:boolean;totals_match:boolean;
  lines:{line_no:number;item_name:string;tax_rate:string;net:string;tax:string;total:string}[]};
type LineReviewResult = {summary:{invoices:number;multiple_lines:number;multiple_rates:number;totals_mismatch:number};total:number;rows:LineReview[]};
type InvoiceProposal = {invoice_id:number;number:string;date:string;category:string;businesses:string[];total:string;
  target_kind?:string;proposal_status:string;suggested_action:string;target_candidates:{id:number;name:string;code:string}[];
  coffee_links:{purchase_source_id:number;goods_receipt_id?:number;status:string;amount?:string}[];
  subject_candidates:{code:string;name:string}[]};
type InvoiceProposalResult = {total:number;summary:Record<string,number>;rows:InvoiceProposal[]};
type ReconstructionDraft = {source_key:string;voucher_id:number;period:string;voucher_no:string;category:string;
  handoff?:{destination:string;required_evidence:string[];fields:{expense_candidates:{line_no:number;account_code:string;amount:string;description:string}[]}};
  destination:string;evidence_needed:string;status:string;lines:{line_no:number;subject_code:string;subject_name:string;memo:string;debit:string;credit:string}[]};

export default function HistoricalClassificationPanel({entity}:{entity?:number}) {
  const [open,setOpen]=useState(false);
  const [data,setData]=useState<Result>();
  const [selected,setSelected]=useState<Category>();
  const [workflow,setWorkflow]=useState<string>();
  const [workflowPage,setWorkflowPage]=useState(1);
  const [workflowRows,setWorkflowRows]=useState<{total:number;rows:(Detail & {subject_name:string})[]}>({total:0,rows:[]});
  const [coverage,setCoverage]=useState<{summary:CoverageSummary[];total:number;rows:Coverage[]}>({summary:[],total:0,rows:[]});
  const [coverageCategory,setCoverageCategory]=useState<string>();
  const [coveragePage,setCoveragePage]=useState(1);
  const [coverageOpen,setCoverageOpen]=useState(false);
  const [mappingOpen,setMappingOpen]=useState(false);
  const [taxOpen,setTaxOpen]=useState(false);
  const [monthlyOpen,setMonthlyOpen]=useState(false);
  const [monthly,setMonthly]=useState<MonthlyCoverage[]>([]);
  const [monthlyLoading,setMonthlyLoading]=useState(false);
  const [uncategorizedOpen,setUncategorizedOpen]=useState(false);
  const [uncategorizedPage,setUncategorizedPage]=useState(1);
  const [uncategorized,setUncategorized]=useState<{total:number;rows:UncategorizedInvoice[]}>({total:0,rows:[]});
  const [uncategorizedLoading,setUncategorizedLoading]=useState(false);
  const [auxOpen,setAuxOpen]=useState(false);
  const [auxPage,setAuxPage]=useState(1);
  const [auxData,setAuxData]=useState<{total:number;resolved:number;rows:AuxiliaryRow[]}>({total:0,resolved:0,rows:[]});
  const [auxFile,setAuxFile]=useState<File>();
  const [auxPreview,setAuxPreview]=useState<{total:number;resolved:number;sha256:string;party_proposals:{key:string;code:string;name:string;tax_id:string;role:string;lines:number;status:string}[]}>();
  const [selectedParties,setSelectedParties]=useState<string[]>([]);
  const [auxBusy,setAuxBusy]=useState(false);
  const [assetOpen,setAssetOpen]=useState(false);
  const [assetCategory,setAssetCategory]=useState("资产");
  const [assetPage,setAssetPage]=useState(1);
  const [assetData,setAssetData]=useState<{total:number;rows:AssetPayrollRow[]}>({total:0,rows:[]});
  const [assetLoading,setAssetLoading]=useState(false);
  const [gapOpen,setGapOpen]=useState(false);
  const [gapRows,setGapRows]=useState<GapRow[]>([]);
  const [gapLoading,setGapLoading]=useState(false);
  const [reviewOpen,setReviewOpen]=useState(false);
  const [reviewUnresolved,setReviewUnresolved]=useState(false);
  const [reviewPage,setReviewPage]=useState(1);
  const [reviewLoading,setReviewLoading]=useState(false);
  const [reviewData,setReviewData]=useState<{total:number;rows:ReconstructionRow[]}>({total:0,rows:[]});
  const [draftOpen,setDraftOpen]=useState(false);
  const [operationalPreview,setOperationalPreview]=useState<{total:number;stored:number;new:number;conflicts:unknown[];
    digest:string;schema_installed:boolean;categories:Record<string,number>}>();
  const [operationalBusy,setOperationalBusy]=useState(false);
  const [savedDraftOpen,setSavedDraftOpen]=useState(false);
  const [savedDraftPage,setSavedDraftPage]=useState(1);
  const [savedDraftData,setSavedDraftData]=useState<{total:number;schema_installed:boolean;review_installed?:boolean;rows:{id:number;status:string;source_hash:string;review_note?:string;draft:ReconstructionDraft}[]}>(
    {total:0,schema_installed:false,rows:[]});
  const [reviewDraft,setReviewDraft]=useState<{id:number;source_hash:string}>();
  const [reviewDecision,setReviewDecision]=useState<"confirmed"|"rejected">("confirmed");
  const [reviewNote,setReviewNote]=useState("");
  const [reviewEvidence,setReviewEvidence]=useState("");
  const [reviewBusy,setReviewBusy]=useState(false);
  const [savedRefresh,setSavedRefresh]=useState(0);
  function openDraftReview(row:{id:number;source_hash:string}){
    setReviewDraft(row);setReviewDecision("confirmed");setReviewNote("");setReviewEvidence("");
  }
  async function submitDraftReview(){
    if(!entity||!reviewDraft)return;
    const ids=reviewEvidence.split(/[,，\s]+/).filter(Boolean).map(Number);
    if(ids.some(id=>!Number.isSafeInteger(id)||id<=0)||reviewNote.trim().length<2||
       (reviewDecision==="confirmed"&&!ids.length)){setError("请填写审核说明和有效的原件编号");return}
    setReviewBusy(true);
    try{
      await apiFetch("/api/v1/ledger/historical/operational-drafts/"+reviewDraft.id+"/review",{
        method:"POST",body:JSON.stringify({entity_id:entity,source_hash:reviewDraft.source_hash,
          decision:reviewDecision,note:reviewNote,evidence_ids:ids})});
      setReviewDraft(undefined);setSavedRefresh(n=>n+1);
    }catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setReviewBusy(false)}
  }
  useEffect(()=>{
    if(!savedDraftOpen||!entity)return;
    let active=true;
    apiFetch<typeof savedDraftData>("/api/v1/ledger/historical/operational-drafts?"+new URLSearchParams({
      entity_id:String(entity),offset:String((savedDraftPage-1)*25),limit:"25"}))
      .then(r=>{if(active)setSavedDraftData(r)}).catch(e=>{if(active)setError(String(e.message||e))});
    return ()=>{active=false};
  },[savedDraftOpen,savedDraftPage,entity,savedRefresh]);
  async function previewOperational(){
    if(!entity)return;
    setOperationalBusy(true);
    try{setOperationalPreview(await apiFetch("/api/v1/ledger/historical/operational-drafts/preview?entity_id="+entity))}
    catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setOperationalBusy(false)}
  }
  function saveOperational(){
    if(!entity||!operationalPreview?.schema_installed||operationalPreview.conflicts.length)return;
    Modal.confirm({title:"保存业务反推草稿？",content:"草稿保留来源凭证及分录，待业务审核。不会生成正式单据或过账。",
      okText:"确认保存",cancelText:"取消",onOk:async()=>{
        await apiFetch("/api/v1/ledger/historical/operational-drafts/apply",{method:"POST",
          body:JSON.stringify({entity_id:entity,digest:operationalPreview.digest,confirm:true})});
        await previewOperational();
      }});
  }
  const [registerPreview,setRegisterPreview]=useState<{total:number;stored:number;new:number;conflicts:unknown[];digest:string;schema_installed:boolean;categories:Record<string,number>}>();
  const [registerBusy,setRegisterBusy]=useState(false);
  const [registerOpen,setRegisterOpen]=useState(false);
  const [registerCategory,setRegisterCategory]=useState("");
  const [registerPage,setRegisterPage]=useState(1);
  const [registerLoading,setRegisterLoading]=useState(false);
  const [registerData,setRegisterData]=useState<{total:number;schema_installed:boolean;conflicts:unknown[];categories:Record<string,number>;
    rows:{voucher_id:number;line_no:number;period:string;voucher_no:string;category:string;source_changed:boolean;
      line:{subject_code:string;subject_name:string;memo:string;debit:string;credit:string}}[]}>({total:0,schema_installed:false,conflicts:[],categories:{},rows:[]});
  useEffect(()=>{
    if(!registerOpen||!entity)return;
    let active=true;setRegisterLoading(true);
    const q=new URLSearchParams({entity_id:String(entity),offset:String((registerPage-1)*50),limit:"50"});
    if(registerCategory)q.set("category",registerCategory);
    apiFetch<typeof registerData>("/api/v1/ledger/historical/workflow-register?"+q)
      .then(r=>{if(active)setRegisterData(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setRegisterLoading(false)});
    return ()=>{active=false};
  },[registerOpen,registerCategory,registerPage,entity]);
  async function previewRegister(){
    if(!entity)return;
    setRegisterBusy(true);
    try{setRegisterPreview(await apiFetch("/api/v1/ledger/historical/workflow-register/preview?entity_id="+entity));}
    catch(e){setError(String(e instanceof Error?e.message:e))}
    finally{setRegisterBusy(false)}
  }
  function confirmRegister(){
    if(!entity||!registerPreview?.schema_installed||registerPreview.conflicts.length)return;
    Modal.confirm({title:"保存历史业务分类草稿？",content:"仅保存凭证分录的业务分类和来源引用，不生成正式业务单据或过账。",
      okText:"确认保存",cancelText:"取消",onOk:async()=>{
        await apiFetch("/api/v1/ledger/historical/workflow-register/apply",{method:"POST",
          body:JSON.stringify({entity_id:entity,digest:registerPreview.digest,confirm:true})});
        await previewRegister();
      }});
  }
  const [draftPage,setDraftPage]=useState(1);
  const [draftCategory,setDraftCategory]=useState<string>();
  const [draftData,setDraftData]=useState<{total:number;rows:ReconstructionDraft[]}>({total:0,rows:[]});
  const [draftLoading,setDraftLoading]=useState(false);
  const [draftAudit,setDraftAudit]=useState<{source_vouchers:number;source_lines:number;drafts:number;draft_lines:number;issue_count:number}>();
  const [auditLoading,setAuditLoading]=useState(false);
  async function auditDrafts(){
    if(!entity)return;
    setAuditLoading(true);
    try{setDraftAudit(await apiFetch("/api/v1/ledger/historical/reconstruction-drafts/audit?entity_id="+entity))}
    catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setAuditLoading(false)}
  }
  useEffect(()=>{
    if(!draftOpen||!entity)return;
    let active=true;setDraftLoading(true);
    const q=new URLSearchParams({entity_id:String(entity),offset:String((draftPage-1)*25),limit:"25"});
    if(draftCategory)q.set("category",draftCategory);
    apiFetch<typeof draftData>("/api/v1/ledger/historical/reconstruction-drafts?"+q)
      .then(r=>{if(active)setDraftData(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setDraftLoading(false)});
    return ()=>{active=false};
  },[draftOpen,draftPage,draftCategory,entity]);
  async function downloadDrafts(){
    if(!entity)return;
    try{
      const q=new URLSearchParams({entity_id:String(entity)});
      if(draftCategory)q.set("category",draftCategory);
      const response=await fetch("/api/v1/ledger/historical/reconstruction-drafts/export?"+q,{credentials:"include"});
      if(!response.ok)throw new Error("导出失败");
      const url=URL.createObjectURL(await response.blob());
      const a=document.createElement("a");a.href=url;a.download="historical-reconstruction-drafts.json";a.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(e){setError(e instanceof Error?e.message:String(e))}
  }
  const [linesOpen,setLinesOpen]=useState(false);
  const [linesPage,setLinesPage]=useState(1);
  const [linesData,setLinesData]=useState<LineReviewResult>();
  const [linesLoading,setLinesLoading]=useState(false);
  const [proposalsOpen,setProposalsOpen]=useState(false);
  const [orderRefsOpen,setOrderRefsOpen]=useState(false);
  const [orderRefsPage,setOrderRefsPage]=useState(1);
  const [orderRefsTotal,setOrderRefsTotal]=useState(0);
  const [orderRefs,setOrderRefs]=useState<{number:string;direction:string;reference:string;candidate_ids:number[];status:string}[]>([]);
  const [orderRefsLoading,setOrderRefsLoading]=useState(false);
  useEffect(()=>{
    if(!orderRefsOpen||!entity)return;
    let active=true;setOrderRefsLoading(true);
    apiFetch<{total:number;rows:typeof orderRefs}>("/api/v1/ledger/historical/invoice-categories/source-order-references?entity_id="+entity+"&limit=50&offset="+((orderRefsPage-1)*50))
      .then(r=>{if(active){setOrderRefs(r.rows);setOrderRefsTotal(r.total)}}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setOrderRefsLoading(false)});
    return ()=>{active=false};
  },[orderRefsOpen,orderRefsPage,entity]);
  const [proposalsPage,setProposalsPage]=useState(1);
  const [proposalsLoading,setProposalsLoading]=useState(false);
  const [proposals,setProposals]=useState<InvoiceProposalResult>({total:0,summary:{},rows:[]});
  useEffect(()=>{
    if(!proposalsOpen||!entity)return;
    let active=true;setProposalsLoading(true);
    const q=new URLSearchParams({entity_id:String(entity),offset:String((proposalsPage-1)*25),limit:"25"});
    apiFetch<InvoiceProposalResult>("/api/v1/ledger/historical/invoice-categories/reconstruction-proposals?"+q)
      .then(r=>{if(active)setProposals(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setProposalsLoading(false)});
    return ()=>{active=false};
  },[proposalsOpen,proposalsPage,entity]);
  useEffect(()=>{
    if(!linesOpen||!entity)return;
    let active=true;setLinesLoading(true);
    const q=new URLSearchParams({entity_id:String(entity),multiple_only:"true",offset:String((linesPage-1)*25),limit:"25"});
    apiFetch<LineReviewResult>("/api/v1/ledger/historical/invoice-categories/line-review?"+q)
      .then(r=>{if(active)setLinesData(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setLinesLoading(false)});
    return ()=>{active=false};
  },[linesOpen,linesPage,entity]);
  useEffect(()=>{
    if(!reviewOpen||!entity)return;
    let active=true;setReviewLoading(true);
    const q=new URLSearchParams({entity_id:String(entity),only_unresolved:String(reviewUnresolved),
      offset:String((reviewPage-1)*25),limit:"25"});
    apiFetch<typeof reviewData>("/api/v1/ledger/historical/reconstruction-review?"+q)
      .then(r=>{if(active)setReviewData(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setReviewLoading(false)});
    return ()=>{active=false};
  },[reviewOpen,reviewUnresolved,reviewPage,entity]);
  useEffect(()=>{
    if(!gapOpen||!entity)return;
    let active=true;setGapLoading(true);
    apiFetch<{rows:GapRow[]}>("/api/v1/ledger/historical/gap-matrix?entity_id="+entity)
      .then(r=>{if(active)setGapRows(r.rows)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setGapLoading(false)});
    return ()=>{active=false};
  },[gapOpen,entity]);
  useEffect(()=>{
    if(!assetOpen||!entity)return;
    let active=true;setAssetLoading(true);
    const q=new URLSearchParams({entity_id:String(entity),category:assetCategory,offset:String((assetPage-1)*50),limit:"50"});
    apiFetch<typeof assetData>("/api/v1/ledger/historical/asset-payroll-balances?"+q)
      .then(r=>{if(active)setAssetData(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setAssetLoading(false)});
    return ()=>{active=false};
  },[assetOpen,assetCategory,assetPage,entity]);
  useEffect(()=>{
    if(!auxOpen||!entity)return;
    let active=true;
    const q=new URLSearchParams({entity_id:String(entity),offset:String((auxPage-1)*50),limit:"50"});
    apiFetch<typeof auxData>("/api/v1/ledger/historical/auxiliary?"+q)
      .then(r=>{if(active)setAuxData(r)}).catch(e=>{if(active)setError(String(e.message||e))});
    return ()=>{active=false};
  },[auxOpen,auxPage,entity]);
  async function sendAux(action:"preview"|"import"){
    if(!entity||!auxFile)return;
    setAuxBusy(true);setError("");
    try{
      const body=new FormData();body.append("entity_id",String(entity));body.append("file",auxFile);
      const response=await fetch("/api/v1/ledger/historical/auxiliary/"+action,{method:"POST",credentials:"include",body});
      const result=await response.json();
      if(!response.ok)throw new Error(result.message||"处理失败");
      if(action==="preview"){setAuxPreview(result);setSelectedParties([]);}
      else {setAuxPreview(undefined);setAuxFile(undefined);setAuxOpen(false);}
    }catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setAuxBusy(false)}
  }
  function confirmHistoricalParties(){
    if(!entity||!auxFile||!auxPreview||!selectedParties.length)return;
    Modal.confirm({title:"创建所选往来档案？",content:"将按历史辅助核算资料创建所选客户或供应商。已有档案不会覆盖。",okText:"确认创建",cancelText:"取消",
      onOk:async()=>{
        const body=new FormData();body.append("entity_id",String(entity));body.append("file",auxFile);
        body.append("sha256",auxPreview.sha256);body.append("selected_keys",JSON.stringify(selectedParties));body.append("confirm","true");
        const response=await fetch("/api/v1/ledger/historical/auxiliary/parties",{method:"POST",credentials:"include",body});
        const result=await response.json();
        if(!response.ok)throw new Error(result.message||"创建失败");
        setSelectedParties([]);await sendAux("preview");
      }});
  }
  useEffect(()=>{
    if(!uncategorizedOpen||!entity)return;
    let active=true;
    setUncategorizedLoading(true);
    const q=new URLSearchParams({entity_id:String(entity),offset:String((uncategorizedPage-1)*50),limit:"50"});
    apiFetch<typeof uncategorized>("/api/v1/ledger/historical/invoice-categories/uncategorized?"+q)
      .then(r=>{if(active)setUncategorized(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setUncategorizedLoading(false)});
    return ()=>{active=false};
  },[uncategorizedOpen,uncategorizedPage,entity]);
  useEffect(()=>{
    if(!monthlyOpen||!entity)return;
    let active=true;
    setMonthlyLoading(true);
    apiFetch<MonthlyCoverage[]>("/api/v1/ledger/historical/monthly-coverage?entity_id="+entity)
      .then(r=>{if(active)setMonthly(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setMonthlyLoading(false)});
    return ()=>{active=false};
  },[monthlyOpen,entity]);
  const [taxCoverage,setTaxCoverage]=useState<TaxCoverage[]>([]);
  const [taxComparison,setTaxComparison]=useState<TaxComparison[]>([]);
  useEffect(()=>{
    if(!taxOpen||!entity)return;
    let active=true;
    apiFetch<{rows:TaxComparison[]}>("/api/v1/ledger/historical/tax-invoice-comparison?entity_id="+entity)
      .then(r=>{if(active)setTaxComparison(r.rows)}).catch(e=>{if(active)setError(String(e.message||e))});
    return ()=>{active=false};
  },[taxOpen,entity]);
  const [taxLoading,setTaxLoading]=useState(false);
  useEffect(()=>{
    if(!taxOpen||!entity)return;
    let active=true;
    setTaxLoading(true);
    apiFetch<TaxCoverage[]>("/api/v1/ledger/historical/tax-coverage?entity_id="+entity)
      .then(r=>{if(active)setTaxCoverage(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setTaxLoading(false)});
    return ()=>{active=false};
  },[taxOpen,entity]);
  const [mapping,setMapping]=useState<Mapping[]>([]);
  const [mappingLoading,setMappingLoading]=useState(false);
  useEffect(()=>{
    if(!mappingOpen||!entity)return;
    let active=true;
    setMappingLoading(true);
    apiFetch<Mapping[]>("/api/v1/ledger/historical/invoice-categories/mapping?entity_id="+entity)
      .then(r=>{if(active)setMapping(r)})
      .catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setMappingLoading(false)});
    return ()=>{active=false};
  },[mappingOpen,entity]);
  const [archiveOpen,showArchive]=useState(false);
  const [archiveMonth,chooseMonth]=useState("2026-09");
  const [archiveKind,chooseKind]=useState("balance-sheet");
  const [original,setOriginal]=useState<Record<string,string>[]|null>(null);
  useEffect(()=>{
    let active=true;
    setOriginal(null);
    if(archiveOpen && entity) apiFetch<Record<string,string>[]>("/api/v1/ledger/historical/trial-balances/statements/"+archiveMonth+"/"+archiveKind+"?entity_id="+entity)
      .then(rows=>{if(active)setOriginal(rows)})
      .catch(()=>{if(active)setOriginal([])});
    return ()=>{active=false};
  },[archiveOpen,archiveMonth,archiveKind,entity]);
  const [trialOpen,setTrialOpen]=useState(false);
  const [openingOpen,setOpeningOpen]=useState(false);
  const [attributionOpen,setAttributionOpen]=useState(false);
  const [attributionPage,setAttributionPage]=useState(1);
  const [attributionStatus,setAttributionStatus]=useState<string>();
  const [attributionData,setAttributionData]=useState<{total:number;summary:Record<string,number>;rows:{
    voucher_id:number;period:string;voucher_no:string;line_no:number;subject_code:string;memo:string;
    category:string;status:string;business_candidates:string[];direct_invoice_ids:number[]}[]}>({total:0,summary:{},rows:[]});
  const [attributionLoading,setAttributionLoading]=useState(false);
  const [attributionError,setAttributionError]=useState("");
  useEffect(()=>{
    if(!attributionOpen||!entity)return;
    const q=new URLSearchParams({entity_id:String(entity),offset:String((attributionPage-1)*50),limit:"50"});
    if(attributionStatus)q.set("status",attributionStatus);
    setAttributionLoading(true);
    setAttributionError("");
    apiFetch<typeof attributionData>("/api/v1/ledger/historical/business-attribution-review?"+q)
      .then(setAttributionData)
      .catch(e=>{
        setAttributionData({total:0,summary:{},rows:[]});
        setAttributionError(String(e?.message||e||"业务归属复核加载失败"));
      })
      .finally(()=>setAttributionLoading(false));
  },[attributionOpen,entity,attributionPage,attributionStatus]);
  const [payableResult,setPayableResult]=useState<{net:string;lines:{source_code:string;name:string;debit:string;credit:string;party_candidates:number[]}[] }>();
  const [payableLoading,setPayableLoading]=useState(false);
  useEffect(()=>{setPayableResult(undefined)},[entity,openingOpen]);
  async function previewPayable(file:File) {
    if (!entity) return false;
    setPayableLoading(true);
    setPayableResult(undefined);
    try {
      const body=new FormData();
      body.append("entity_id",String(entity));body.append("file",file);
      const response=await fetch("/api/v1/ledger/historical/trial-balances/opening-payable-preview",
        {method:"POST",credentials:"include",body});
      const result=await response.json();
      if (!response.ok) throw new Error(result.message||"供应商余额核对失败");
      setPayableResult(result);
    } catch(error) {
      void message.error(error instanceof Error?error.message:"供应商余额核对失败");
    } finally {setPayableLoading(false)}
    return false;
  }
  const [openingLoading,setOpeningLoading]=useState(false);
  const [openingPreview,setOpeningPreview]=useState<{source_period:string;debit:string;credit:string;balanced:boolean;
    lines:{code:string;name:string;debit:string;credit:string;requires_dimensions:boolean}[];
    issues:{code:string;name:string;local_name:string|null;balance:string;reason:string}[]}>();
  useEffect(()=>{
    if(!openingOpen||!entity)return;
    let active=true;setOpeningLoading(true);setOpeningPreview(undefined);
    apiFetch<typeof openingPreview>("/api/v1/ledger/historical/trial-balances/opening-preview?entity_id="+entity)
      .then(r=>{if(active)setOpeningPreview(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setOpeningLoading(false)});
    return ()=>{active=false};
  },[openingOpen,entity]);
  const [continuityOpen,setContinuityOpen]=useState(false);
  const [continuityPage,setContinuityPage]=useState(1);
  const [continuityData,setContinuityData]=useState<{total:number;summary:Record<string,number>;rollforward_issues:number;
    rows:{period:string;code:string;name:string;opening:string;previous_closing:string|null;difference:string|null;
      rollforward_difference:string;status:string}[]}>({total:0,summary:{},rollforward_issues:0,rows:[]});
  const [continuityLoading,setContinuityLoading]=useState(false);
  useEffect(()=>{
    if(!continuityOpen||!entity)return;
    let active=true;setContinuityLoading(true);
    const q=new URLSearchParams({entity_id:String(entity),offset:String((continuityPage-1)*50),limit:"50"});
    apiFetch<typeof continuityData>("/api/v1/ledger/historical/trial-balances/continuity?"+q)
      .then(r=>{if(active)setContinuityData(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setContinuityLoading(false)});
    return ()=>{active=false};
  },[continuityOpen,continuityPage,entity]);
  const [trialPeriods,setTrialPeriods]=useState<TrialPeriod[]>([]);
  const [trialPeriod,setTrialPeriod]=useState<string>();
  const [detail,setDetail]=useState<{total:number;rows:Detail[]}>({total:0,rows:[]});
  const [page,setPage]=useState(1);
  const [error,setError]=useState("");
  const [loading,setLoading]=useState(false);
  const [snapshot,setSnapshot]=useState<File>();
  const [preview,setPreview]=useState<{ready:number;duplicates:number;issues:{number:string;reason:string}[]}>();
  const [categories,setCategories]=useState<{direction:string;category:string;count:number;net:string;tax:string;total:string}[]>([]);
  const [busy,setBusy]=useState(false);
  const [bankOpen,setBankOpen]=useState(false);
  const [bankPage,setBankPage]=useState(1);
  const [bankData,setBankData]=useState<{total:number;rows:BankRow[]}>({total:0,rows:[]});
  const [bankLoading,setBankLoading]=useState(false);
  const [referenceOpen,setReferenceOpen]=useState(false);
  const [referencePage,setReferencePage]=useState(1);
  const [referenceData,setReferenceData]=useState<{total:number;rows:{period:string;voucher_no:string;line_no:number;memo:string;reference:string;status:string;documents:{kind:string;number:string}[]}[]}>({total:0,rows:[]});
  const [referenceLoading,setReferenceLoading]=useState(false);
  useEffect(()=>{
    if(!referenceOpen||!entity)return;
    let active=true;setReferenceLoading(true);
    const q=new URLSearchParams({entity_id:String(entity),offset:String((referencePage-1)*50),limit:"50"});
    apiFetch<typeof referenceData>("/api/v1/ledger/historical/operational-references?"+q)
      .then(r=>{if(active)setReferenceData(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setReferenceLoading(false)});
    return ()=>{active=false};
  },[referenceOpen,referencePage,entity]);
  useEffect(()=>{
    if(!trialOpen||!entity)return;
    let active=true;
    apiFetch<TrialPeriod[]>("/api/v1/ledger/historical/trial-balances?entity_id="+entity)
      .then(r=>{if(active){setTrialPeriods(r);setTrialPeriod(r[0]?.period)}})
      .catch(e=>{if(active)setError(String(e.message||e))});
    return ()=>{active=false};
  },[trialOpen,entity]);
  useEffect(()=>{
    if(!open||!entity)return;
    let active=true;
    const q=new URLSearchParams({entity_id:String(entity),offset:String((coveragePage-1)*50),limit:"50"});
    if(coverageCategory)q.set("category",coverageCategory);
    apiFetch<typeof coverage>("/api/v1/ledger/historical/invoice-categories/coverage?"+q)
      .then(r=>{if(active)setCoverage(r)}).catch(e=>{if(active)setError(String(e.message||e))});
    return ()=>{active=false};
  },[open,entity,coveragePage,coverageCategory]);
  useEffect(()=>{
    if(!workflow||!entity)return;
    let active=true;setWorkflowRows({total:0,rows:[]});
    const q=new URLSearchParams({entity_id:String(entity),category:workflow,offset:String((workflowPage-1)*50),limit:"50"});
    apiFetch<typeof workflowRows>("/api/v1/ledger/historical/workflow-details?"+q)
      .then(r=>{if(active)setWorkflowRows(r)}).catch(e=>{if(active)setError(String(e.message||e))});
    return ()=>{active=false};
  },[workflow,workflowPage,entity]);
  useEffect(()=>{
    if(!bankOpen||!entity)return;
    let active=true;setBankLoading(true);
    const q=new URLSearchParams({entity_id:String(entity),offset:String((bankPage-1)*50),limit:"50"});
    apiFetch<{total:number;rows:BankRow[]}>("/api/v1/ledger/historical/bank-movements?"+q)
      .then(r=>{if(active)setBankData(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setBankLoading(false)});
    return ()=>{active=false};
  },[bankOpen,bankPage,entity]);
  async function refreshCategories() {
    if(!entity)return;
    const rows=await apiFetch<typeof categories>("/api/v1/ledger/historical/invoice-categories?entity_id="+entity);
    setCategories(rows);
  }
  async function sendSnapshot(action:"preview"|"import") {
    if(!entity||!snapshot)return;
    setBusy(true);setError("");
    try {
      const body=new FormData();body.append("entity_id",String(entity));body.append("file",snapshot);
      const response=await fetch("/api/v1/ledger/historical/invoice-categories/"+action,{method:"POST",credentials:"include",body});
      const result=await response.json();
      if(!response.ok)throw new Error(result.message||"处理失败");
      if(action==="preview")setPreview(result);
      else {setPreview(undefined);setSnapshot(undefined);await refreshCategories();}
    } catch(e){setError(e instanceof Error?e.message:String(e));}
    finally{setBusy(false);}
  }
  useEffect(()=>{
    if(open&&entity)refreshCategories().catch(e=>setError(String(e.message||e)));
  },[open,entity]);
  useEffect(()=>{
    if(!open||!entity)return;
    let active=true;setLoading(true);setData(undefined);setError("");setSelected(undefined);
    apiFetch<Result>("/api/v1/ledger/historical/classification?"+new URLSearchParams({entity_id:String(entity),end:"2026-09"}))
      .then(r=>{if(active)setData(r)}).catch(e=>{if(active)setError(String(e.message||e))})
      .finally(()=>{if(active)setLoading(false)});
    return ()=>{active=false};
  },[open,entity]);
  useEffect(()=>{
    if(!selected||!entity||!open)return;
    let active=true;setDetail({total:0,rows:[]});setError("");
    const q=new URLSearchParams({entity_id:String(entity),end:"2026-09",group:selected.group,
      category:selected.category,offset:String((page-1)*50),limit:"50"});
    apiFetch<{total:number;rows:Detail[]}>("/api/v1/ledger/historical/classification/details?"+q)
      .then(r=>{if(active)setDetail(r)}).catch(e=>{if(active)setError(String(e.message||e))});
    return ()=>{active=false};
  },[selected,page,entity,open]);
  return <>
    <DocumentSubjectRegister entity={entity}/>
    <CloudVoucherLinks entity={entity}/>
    <Button disabled={!entity} onClick={()=>setOpen(true)}>历史业务分类</Button>
    <Modal open={open} title="2026 年 6 月之前 · 历史业务分类" width="min(1100px, 95vw)"
      onCancel={()=>{setOpen(false);setSelected(undefined)}} footer={null} destroyOnClose>
      <Alert type="info" showIcon message="按柠檬云历史凭证科目归类。点击类别查看分录。业务项目、发票和银行流水关联仍需原始单据核实。" style={{marginBottom:12}}/>
      {error&&<Alert type="error" message={error}/>}
      {entity===1 && <Button onClick={()=>showArchive(true)}>柠檬云原表</Button>}
      <Modal open={archiveOpen} onCancel={()=>showArchive(false)} footer={null} width="min(1280px,95vw)" title="柠檬云原表 · 只读归档">
        <Space style={{marginBottom:10}}>
          <Select value={archiveMonth} onChange={chooseMonth} style={{width:135}} options={Array.from({length:57},(_,i)=>({value:new Date(Date.UTC(2026,8-i,1)).toISOString().slice(0,7)}))}/>
          <Select value={archiveKind} onChange={chooseKind} style={{width:175}} options={[{value:"balance-sheet",label:"资产负债表"},{value:"income-sheet",label:"利润表"},{value:"cash-flow-statement",label:"现金流量表"}]}/>
          <Tag>原表金额 · 未经系统调整</Tag>
        </Space>
        <Table<Record<string,string>> size="small" pagination={false} scroll={{x:"max-content",y:"65vh"}} loading={original===null}
          locale={{emptyText:"原表读取失败，请检查归档或权限"}} rowKey={(_,i)=>String(i)} dataSource={original??[]}
          columns={Object.keys(original?.[0]??{}).map(key=>({title:key,dataIndex:key,render:(v:string)=>String(v??"").replaceAll("&nbsp;"," ")}))}/>
      </Modal>
      <Button onClick={()=>setTrialOpen(true)}>历史科目余额表</Button>
      <h3>柠檬云发票业务类型</h3>
      <Button onClick={()=>setMappingOpen(true)}>查看业财税票分类映射</Button>
      <Button onClick={()=>setTaxOpen(true)}>核对历史税费期间</Button>
      <Button onClick={()=>setMonthlyOpen(true)}>查看各模块月度覆盖</Button>
      <Button onClick={()=>{setAuxPage(1);setAuxOpen(true)}}>核对客户供应商辅助核算</Button>
      <Button onClick={()=>{setAssetPage(1);setAssetOpen(true)}}>查看资产薪酬历史余额</Button>
      <Button type="primary" onClick={()=>setGapOpen(true)}>查看功能差距总览</Button>
      <Button onClick={()=>{setReviewPage(1);setReviewOpen(true)}}>逐凭证反推核查</Button>
      <Button onClick={()=>{setDraftPage(1);setDraftCategory(undefined);setDraftOpen(true)}}>业务反推草稿</Button>
      <Button onClick={()=>{setAttributionPage(1);setAttributionStatus(undefined);setAttributionOpen(true)}}>逐行核对业务归属</Button>
      <Button onClick={()=>{setLinesPage(1);setLinesOpen(true)}}>多明细发票核查</Button>
      <Button onClick={()=>{setProposalsPage(1);setProposalsOpen(true)}}>发票业务细分草稿</Button>
      <Button onClick={()=>{setOrderRefsPage(1);setOrderRefsOpen(true)}}>核对发票订单引用</Button>
      <Button onClick={()=>{setUncategorizedPage(1);setUncategorizedOpen(true)}}>查看缺少历史分类的发票</Button>
      <p>导入后保留来源凭据和原业务类型，不自动领取或过账。</p>
      <div style={{display:"flex",gap:8,flexWrap:"wrap",marginBottom:12}}>
        <Upload accept=".json" showUploadList={false} beforeUpload={f=>{setSnapshot(f);setPreview(undefined);return false}}>
          <Button>选择分类文件</Button>
        </Upload>
        {snapshot&&<Tag>{snapshot.name}</Tag>}
        <Button disabled={!snapshot} loading={busy} onClick={()=>sendSnapshot("preview")}>核对预览</Button>
        <Button type="primary" disabled={!preview||!!preview.issues.length||!preview.ready} loading={busy}
          onClick={()=>sendSnapshot("import")}>确认保存分类</Button>
      </div>
      {preview&&<Alert type={preview.issues.length?"warning":"success"} message={`可保存 ${preview.ready} 张，重复 ${preview.duplicates} 张，差异 ${preview.issues.length} 张`}
        description={preview.issues.slice(0,10).map(x=>x.number+" "+x.reason).join("；")}/>}
      <Table size="small" rowKey={r=>r.direction+r.category} dataSource={categories} pagination={{pageSize:10}}
        columns={[{title:"方向",dataIndex:"direction",render:v=>v==="input"?"进项":"销项"},
          {title:"云端业务类型",dataIndex:"category"},{title:"张数",dataIndex:"count"},
          {title:"未税金额",dataIndex:"net",align:"right"},{title:"税额",dataIndex:"tax",align:"right"},
          {title:"价税合计",dataIndex:"total",align:"right"}]}/>
      <h3>业务关联完整性</h3>
      <p>按有效分配及细分金额核对。历史凭证摘要引用与正式过账分别检查。</p>
      <Table<CoverageSummary> size="small" rowKey={r=>r.direction+r.category+r.allocation+r.classification}
        dataSource={coverage.summary} pagination={{pageSize:12}} columns={[
          {title:"方向",dataIndex:"direction",render:v=>v==="input"?"进项":"销项"},
          {title:"业务类型",dataIndex:"category"},{title:"分配",dataIndex:"allocation"},
          {title:"细分",dataIndex:"classification",render:v=><Tag color={v==="完整"?"green":"orange"}>{v}</Tag>},
          {title:"张数",dataIndex:"count"},{title:"操作",render:(_,r)=><Button type="link" onClick={()=>{
            setCoverageCategory(r.category);setCoveragePage(1);setCoverageOpen(true);}}>查看发票</Button>}]}/>
      <h3>历史凭证科目分类</h3>
      <h3>业财处理分类</h3>
      <p>按凭证科目与摘要识别处理环节。关联入口供核对来源单据，期末结转单列。</p>
      <Table<Workflow> size="small" rowKey="category" dataSource={data?.workflow_categories??[]} pagination={false}
        columns={[{title:"处理环节",dataIndex:"category"},{title:"凭证数",dataIndex:"vouchers"},
          {title:"对应模块",render:(_,r)=>r.path?<a href={r.path}>{r.destination}</a>:r.destination},
          {title:"待核对来源",dataIndex:"evidence_needed"},
          {title:"分录数",dataIndex:"lines"},{title:"借方",dataIndex:"debit",align:"right"},
          {title:"贷方",dataIndex:"credit",align:"right"},{title:"操作",render:(_,r)=><Button type="link"
            onClick={()=>{setWorkflowPage(1);setWorkflow(r.category)}}>明细</Button>}]}/>
      <Button onClick={()=>{setBankPage(1);setBankOpen(true)}}>查看凭证中的银行发生额</Button>
      <Button onClick={()=>{setReferencePage(1);setReferenceOpen(true)}}>核对采购销售单号引用</Button>
      {data&&<p><Tag color="blue">{data.vouchers} 张凭证</Tag><Tag>{data.lines} 条分录</Tag><Tag>{data.categories.length} 个类别</Tag></p>}
      <Table<Category> size="small" loading={loading} dataSource={data?.categories??[]} rowKey={r=>r.group+r.category}
        pagination={{pageSize:20}} columns={[
          {title:"业务类别",dataIndex:"group",width:100},
          {title:"来源科目",dataIndex:"category"},
          {title:"本地科目核对",width:180,render:(_,r)=>r.local_account?<Tag color="green">{r.local_account.code} 已匹配</Tag>:<Tag color="orange">待核对</Tag>},
          {title:"凭证数",dataIndex:"vouchers",width:90},
          {title:"分录数",dataIndex:"lines",width:90},
          {title:"借方",dataIndex:"debit",width:130,align:"right"},
          {title:"贷方",dataIndex:"credit",width:130,align:"right"},
          {title:"操作",width:80,render:(_,r)=><Button type="link" onClick={()=>{setPage(1);setSelected(r)}}>明细</Button>}
        ]}/>
    </Modal>
    <Modal open={trialOpen} title="柠檬云历史科目余额表" width="min(1200px, 95vw)" footer={null} onCancel={()=>setTrialOpen(false)}>
      <p>来源余额参考，保留期初、发生额和期末数据。尚未生成正式期初凭证。</p>
      <Button onClick={()=>{setContinuityPage(1);setContinuityOpen(true)}}>核对跨期余额</Button>
      <Button onClick={()=>setOpeningOpen(true)}>查看10月期初试算</Button>
      <select value={trialPeriod||""} onChange={e=>setTrialPeriod(e.target.value)} style={{padding:6,marginBottom:12}}>
        {trialPeriods.map(p=><option key={p.period} value={p.period}>{p.period}</option>)}
      </select>
      <Table<TrialRow> size="small" rowKey="科目编码" dataSource={trialPeriods.find(p=>p.period===trialPeriod)?.rows??[]}
        scroll={{x:1000}} pagination={{pageSize:25}} columns={["科目编码","科目名称","期初余额-借方","期初余额-贷方",
          "本期发生-借方","本期发生-贷方","期末余额-借方","期末余额-贷方"].map(k=>({title:k,dataIndex:k}))}/>
    </Modal>
    <Modal open={attributionOpen} title="历史分录业务归属核对" width="min(1200px, 95vw)" footer={null} onCancel={()=>setAttributionOpen(false)}>
      <Alert type="info" showIcon message="按分录摘要完整票号核对已有发票分配。仅凭证内其他分录引用的发票不会自动归属。"/>
      {attributionError&&<Alert type="error" showIcon message={attributionError} style={{marginTop:8}}/>}
      <div style={{margin:"12px 0"}}>
        <Button onClick={()=>{setAttributionStatus(undefined);setAttributionPage(1)}}>全部</Button>
        {Object.entries(attributionData.summary).map(([status,count])=><Button key={status}
          type={attributionStatus===status?"primary":"default"} onClick={()=>{setAttributionStatus(status);setAttributionPage(1)}}>{status} {count}</Button>)}
      </div>
      <Table size="small" loading={attributionLoading} dataSource={attributionData.rows}
        rowKey={r=>r.voucher_id+"-"+r.line_no} scroll={{x:950}}
        pagination={{current:attributionPage,pageSize:50,total:attributionData.total,onChange:setAttributionPage}}
        columns={[{title:"期间",dataIndex:"period"},{title:"凭证",render:(_,r)=>r.voucher_no+"/"+r.line_no},
          {title:"科目",dataIndex:"subject_code"},{title:"摘要",dataIndex:"memo"},{title:"环节",dataIndex:"category"},
          {title:"业务候选",render:(_,r)=>r.business_candidates.join("、")||"—"},{title:"状态",dataIndex:"status"}]}/>
    </Modal>
    <Modal open={openingOpen} title="2026年10月期初试算" width="min(1100px, 95vw)" footer={null} onCancel={()=>setOpeningOpen(false)}>
      <Alert type="info" showIcon message="依据9月末余额拆除上级汇总，核对科目名称与辅助核算要求。试算不会生成正式凭证。"/>
      {openingPreview&&<>
        <p>可映射借方 {openingPreview.debit} · 贷方 {openingPreview.credit} · {openingPreview.balanced?"金额平衡":"金额未平衡"} · 待核 {openingPreview.issues.length} 项</p>
        <h3>待核科目</h3>
        <Table size="small" rowKey="code" dataSource={openingPreview.issues} pagination={{pageSize:20}}
          columns={[{title:"编码",dataIndex:"code"},{title:"来源名称",dataIndex:"name"},
            {title:"本地名称",dataIndex:"local_name",render:v=>v||"—"},
            {title:"期末净额",dataIndex:"balance"},{title:"原因",dataIndex:"reason"}]}/>
        <h3>已匹配科目</h3>
        <Table size="small" rowKey="code" dataSource={openingPreview.lines} pagination={{pageSize:20}}
          columns={[{title:"编码",dataIndex:"code"},{title:"名称",dataIndex:"name"},{title:"借方",dataIndex:"debit"},
            {title:"贷方",dataIndex:"credit"},{title:"辅助核算",render:(_,r)=>r.requires_dimensions?"待核":"无要求"}]}/>
        <h3>应付账款供应商明细核对</h3>
        <Upload accept=".json" showUploadList={false} beforeUpload={previewPayable}>
          <Button loading={payableLoading}>上传柠檬云辅助余额快照核对</Button>
        </Upload>
        {payableResult&&<>
          <p>借方减贷方 {payableResult.net} · 与科目余额一致 · 仅供核对</p>
          <Table size="small" rowKey="source_code" dataSource={payableResult.lines} pagination={false}
            columns={[{title:"供应商编码",dataIndex:"source_code"},{title:"供应商",dataIndex:"name"},
              {title:"借方",dataIndex:"debit"},{title:"贷方",dataIndex:"credit"},
              {title:"本地匹配",render:(_,r)=>r.party_candidates.length===1?"已匹配":r.party_candidates.length?"存在多个候选":"待建立或核对"}]}/>
          <Alert type="warning" message="应付借方余额需核实是否属于预付款，核对结果不会自动过账。"/>
        </>}
      </>}
      {openingLoading&&<p>正在试算…</p>}
    </Modal>
    <Modal open={continuityOpen} title="历史科目跨期余额核对" width="min(1100px, 95vw)" footer={null} onCancel={()=>setContinuityOpen(false)}>
      <Alert type="info" showIcon message={Object.entries(continuityData.summary).map(([k,v])=>k+" "+v+" 组").join(" · ")}
        description={`本期余额公式差异 ${continuityData.rollforward_issues} 组。缺少上期科目时保留待核状态。`}/>
      <Table size="small" loading={continuityLoading} dataSource={continuityData.rows} rowKey={r=>r.period+r.code}
        pagination={{current:continuityPage,pageSize:50,total:continuityData.total,onChange:setContinuityPage}}
        columns={[{title:"期间",dataIndex:"period"},{title:"科目",dataIndex:"code"},{title:"名称",dataIndex:"name"},
          {title:"上期末",dataIndex:"previous_closing",render:v=>v??"—"},{title:"本期初",dataIndex:"opening"},
          {title:"跨期差额",dataIndex:"difference",render:v=>v??"—"},{title:"余额公式差额",dataIndex:"rollforward_difference"},
          {title:"状态",dataIndex:"status"}]}/>
    </Modal>
    <Modal open={orderRefsOpen} title="历史发票订单引用" width="min(1000px, 95vw)" footer={null} onCancel={()=>setOrderRefsOpen(false)}>
      <Alert type="info" showIcon message="按发票保存的来源单号精确匹配本地主体的采购与销售单。未找到时需要核对来源编号体系。"/>
      <Table size="small" loading={orderRefsLoading} dataSource={orderRefs} rowKey={r=>r.number+"-"+r.reference}
        pagination={{current:orderRefsPage,pageSize:50,total:orderRefsTotal,onChange:setOrderRefsPage}}
        columns={[{title:"发票号码",dataIndex:"number"},{title:"方向",dataIndex:"direction",render:v=>v==="input"?"进项":"销项"},
          {title:"来源单号",dataIndex:"reference"},{title:"候选ID",render:(_,r)=>r.candidate_ids.join("、")||"—"},
          {title:"状态",dataIndex:"status"}]}/>
    </Modal>
    <Modal open={proposalsOpen} title="历史发票业务细分草稿" width="min(1150px, 95vw)" footer={null} onCancel={()=>setProposalsOpen(false)}>
      <Alert type="info" showIcon message="按现有业务归属、历史类型及凭证科目匹配同范围细分目标。候选需要确认，未自动领取或过账。"
        description={Object.entries(proposals.summary).map(([k,v])=>k+" "+v+" 张").join(" · ")}/>
      <Table<InvoiceProposal> size="small" rowKey="invoice_id" loading={proposalsLoading} dataSource={proposals.rows}
        pagination={{current:proposalsPage,pageSize:25,total:proposals.total,onChange:setProposalsPage}}
        columns={[{title:"发票号码",dataIndex:"number"},{title:"日期",dataIndex:"date"},
          {title:"历史类型",dataIndex:"category",render:v=>v||"缺少"},
          {title:"业务归属",dataIndex:"businesses",render:(v:string[])=>v.join("、")||"待核"},
          {title:"科目候选",dataIndex:"subject_candidates",render:(v:InvoiceProposal["subject_candidates"])=>v.map(x=>x.name).join("、")||"待核"},
          {title:"细分目标",dataIndex:"target_candidates",render:(v:InvoiceProposal["target_candidates"])=>v.map(x=>x.name).join("、")||"无"},
          {title:"采购关联",dataIndex:"coffee_links",render:(v:InvoiceProposal["coffee_links"])=>v.map(x=>`采购来源 ${x.purchase_source_id} · ${x.status}`).join("、")||"—"},
          {title:"状态",dataIndex:"proposal_status"},{title:"处理方式",dataIndex:"suggested_action"},{title:"价税合计",dataIndex:"total"}]}/>
    </Modal>
    <Modal open={draftOpen} title="历史业务反推草稿" width="min(1200px, 95vw)" footer={null} onCancel={()=>setDraftOpen(false)}>
      <Alert type="info" showIcon message="按历史凭证分录生成业务环节草稿，金额保留原始方向。业务来源和项目待确认，草稿不能过账。"/>
      <div style={{display:"flex",gap:8,margin:"12px 0"}}>
        <Button loading={operationalBusy} onClick={()=>void previewOperational()}>预览业务草稿保存</Button>
        <Button type="primary" disabled={!operationalPreview?.schema_installed||!!operationalPreview.conflicts.length||!operationalPreview.new}
          onClick={saveOperational}>保存业务草稿</Button>
        <Button onClick={()=>{setSavedDraftPage(1);setSavedDraftOpen(true)}}>查看已保存业务草稿</Button>
      </div>
      {operationalPreview&&<Alert type={operationalPreview.schema_installed&&!operationalPreview.conflicts.length?"info":"warning"}
        message={`共 ${operationalPreview.total} 条，已保存 ${operationalPreview.stored} 条，待保存 ${operationalPreview.new} 条，冲突 ${operationalPreview.conflicts.length} 条`}
        description={!operationalPreview.schema_installed?"业务草稿表尚未迁移。":undefined}/>}
      <div style={{display:"flex",gap:8,margin:"12px 0"}}>
        <Button loading={registerBusy} onClick={()=>void previewRegister()}>预览分类保存</Button>
        <Button type="primary" disabled={!registerPreview?.schema_installed||!!registerPreview?.conflicts.length||!registerPreview?.new}
          onClick={confirmRegister}>保存分类草稿</Button>
        <Button onClick={()=>{setRegisterCategory("");setRegisterPage(1);setRegisterOpen(true)}}>查看已保存分类</Button>
      </div>
      {registerPreview&&<Alert type={registerPreview.schema_installed&&!registerPreview.conflicts.length?"info":"warning"}
        message={`共 ${registerPreview.total} 行，已保存 ${registerPreview.stored} 行，待保存 ${registerPreview.new} 行，冲突 ${registerPreview.conflicts.length} 行`}
        description={!registerPreview.schema_installed?"历史分类表尚未迁移，当前仅可预览。":undefined}/>}
      <div style={{display:"flex",gap:8,margin:"12px 0",flexWrap:"wrap"}}>
        <Button type="primary" onClick={()=>void downloadDrafts()}>导出当前范围草稿</Button>
        <Button loading={auditLoading} onClick={()=>void auditDrafts()}>核对全部来源分录</Button>
        <Button onClick={()=>{setDraftCategory(undefined);setDraftPage(1)}}>全部环节</Button>
      </div>
      {draftAudit&&<Alert type={draftAudit.issue_count?"warning":"success"} showIcon
        message={`来源 ${draftAudit.source_vouchers} 张凭证、${draftAudit.source_lines} 行，草稿 ${draftAudit.drafts} 条、${draftAudit.draft_lines} 行，差异 ${draftAudit.issue_count} 项`}/>}
      <Table<ReconstructionDraft> size="small" rowKey={r=>r.source_key+r.category} loading={draftLoading} dataSource={draftData.rows}
        pagination={{current:draftPage,pageSize:25,total:draftData.total,onChange:setDraftPage}}
        expandable={{expandedRowRender:r=><Table size="small" rowKey="line_no" pagination={false} dataSource={r.lines}
          columns={[{title:"行号",dataIndex:"line_no"},{title:"科目",render:(_,l)=>l.subject_code+" "+l.subject_name},
            {title:"摘要",dataIndex:"memo"},{title:"借方",dataIndex:"debit"},{title:"贷方",dataIndex:"credit"}]}/>}}
        columns={[{title:"期间",dataIndex:"period"},{title:"凭证",dataIndex:"voucher_no"},
          {title:"环节",dataIndex:"category",filters:["收入核算","存货核算","销售成本结转","成本核算","费用核算","资金收付","往来核算","税费核算","职工薪酬","资产折旧","资产核算","期末损益结转","权益核算","待人工分类"].map(v=>({text:v,value:v})),
            filteredValue:draftCategory?[draftCategory]:null,onFilter:()=>true},
          {title:"建议入口",dataIndex:"destination"},{title:"待核资料",dataIndex:"evidence_needed"},{title:"状态",dataIndex:"status"}]}
        onChange={(_,filters)=>{setDraftCategory(filters.category?.[0] as string|undefined);setDraftPage(1)}}/>
    </Modal>
    <Modal open={savedDraftOpen} title="已保存业务反推草稿" width="min(1150px, 95vw)" footer={null} onCancel={()=>setSavedDraftOpen(false)}>
      {!savedDraftData.schema_installed&&<Alert type="warning" message="业务草稿表尚未迁移。"/>}
      <Table size="small" rowKey="id" dataSource={savedDraftData.rows}
        pagination={{current:savedDraftPage,pageSize:25,total:savedDraftData.total,onChange:setSavedDraftPage}}
        expandable={{expandedRowRender:r=><><p>待核资料：{r.draft.handoff?.required_evidence.join("、")||"—"}</p>
          {r.draft.handoff?.fields.expense_candidates?.map(l=><p key={l.line_no}>费用候选 {l.account_code} · {l.amount} · {l.description}</p>)}
          <Table size="small" rowKey="line_no" pagination={false} dataSource={r.draft.lines}
          columns={[{title:"行号",dataIndex:"line_no"},{title:"科目",dataIndex:"subject_code"},{title:"摘要",dataIndex:"memo"},
            {title:"借方",dataIndex:"debit"},{title:"贷方",dataIndex:"credit"}]}/></>}}
        columns={[{title:"期间",render:(_,r)=>r.draft.period},{title:"凭证",render:(_,r)=>r.draft.voucher_no},
          {title:"环节",render:(_,r)=>r.draft.category},{title:"处理位置",render:(_,r)=>r.draft.destination},
          {title:"状态",render:(_,r)=>r.status==="confirmed"?"已确认":r.status==="rejected"?"已驳回":"待核实"},
          {title:"审核",render:(_,r)=>r.status==="pending"&&savedDraftData.review_installed?
            <Button size="small" onClick={()=>openDraftReview(r)}>记录审核</Button>:r.review_note||"—"}]}/>
    </Modal>
    <Modal open={!!reviewDraft} title="记录业务草稿审核" onCancel={()=>setReviewDraft(undefined)}
      onOk={()=>void submitDraftReview()} confirmLoading={reviewBusy} okText="保存审核">
      <p>确认前请核对业务原单。审核记录不会触发过账。</p>
      <Select style={{width:"100%",marginBottom:12}} value={reviewDecision} onChange={setReviewDecision}
        options={[{label:"确认",value:"confirmed"},{label:"驳回",value:"rejected"}]}/>
      <Input placeholder="原件编号，多个用逗号分隔" value={reviewEvidence} onChange={e=>setReviewEvidence(e.target.value)}/>
      <Input.TextArea style={{marginTop:12}} placeholder="审核说明" value={reviewNote} onChange={e=>setReviewNote(e.target.value)}/>
    </Modal>
    <Modal open={registerOpen} title="历史业务分类登记" width="min(1150px, 95vw)" footer={null} onCancel={()=>setRegisterOpen(false)}>
      <Alert type={registerData.schema_installed&&!registerData.conflicts.length?"info":"warning"} showIcon
        message={registerData.schema_installed?`已登记分类，来源冲突 ${registerData.conflicts.length} 行`:"历史分类表尚未迁移，暂无已保存记录。"}/>
      <select value={registerCategory} onChange={e=>{setRegisterCategory(e.target.value);setRegisterPage(1)}}
        style={{padding:8,margin:"12px 0"}}>
        <option value="">全部类别</option>
        {Object.keys(registerData.categories).map(k=><option key={k} value={k}>{k}</option>)}
      </select>
      <Table size="small" loading={registerLoading} dataSource={registerData.rows} rowKey={r=>r.voucher_id+"-"+r.line_no}
        pagination={{current:registerPage,pageSize:50,total:registerData.total,onChange:setRegisterPage}}
        scroll={{x:1000}} columns={[{title:"期间",dataIndex:"period"},{title:"凭证",dataIndex:"voucher_no"},
          {title:"分录",dataIndex:"line_no"},{title:"类别",dataIndex:"category"},
          {title:"科目",render:(_,r)=>r.line.subject_code+" "+r.line.subject_name},
          {title:"摘要",render:(_,r)=>r.line.memo},{title:"借方",render:(_,r)=>r.line.debit},
          {title:"贷方",render:(_,r)=>r.line.credit},{title:"来源状态",render:(_,r)=>r.source_changed?<Tag color="orange">已变化</Tag>:"一致"}]}/>
    </Modal>
    <Modal open={linesOpen} title="历史发票多明细核查" width="min(1100px, 95vw)" footer={null} onCancel={()=>setLinesOpen(false)}>
      <Alert type="info" showIcon message={linesData?`共 ${linesData.summary.invoices} 张，多明细 ${linesData.summary.multiple_lines} 张，混合税率 ${linesData.summary.multiple_rates} 张，金额不符 ${linesData.summary.totals_mismatch} 张`:"正在核查"}/>
      <Table<LineReview> size="small" rowKey="invoice_id" loading={linesLoading} dataSource={linesData?.rows||[]}
        pagination={{current:linesPage,pageSize:25,total:linesData?.total||0,onChange:setLinesPage}}
        expandable={{expandedRowRender:r=><Table size="small" rowKey="line_no" pagination={false} dataSource={r.lines}
          columns={[{title:"行号",dataIndex:"line_no"},{title:"货物或服务",dataIndex:"item_name"},{title:"税率",dataIndex:"tax_rate"},
            {title:"未税金额",dataIndex:"net"},{title:"税额",dataIndex:"tax"},{title:"价税合计",dataIndex:"total"}]}/>}}
        columns={[{title:"发票号码",dataIndex:"number"},{title:"明细行数",dataIndex:"line_count"},
          {title:"混合税率",dataIndex:"multiple_rates",render:v=>v?"是":"否"},
          {title:"金额核对",dataIndex:"totals_match",render:v=><Tag color={v?"green":"orange"}>{v?"一致":"待核"}</Tag>}]}/>
    </Modal>
    <Modal open={reviewOpen} title="历史凭证与业务来源核查" width="min(1250px, 95vw)" footer={null} onCancel={()=>setReviewOpen(false)}>
      <Alert type="info" showIcon message="根据凭证摘要中的完整发票号码查找来源。未发现发票引用的凭证可能来自银行、薪酬、资产或结转，需核对原始单据。"/>
      <Button style={{margin:"12px 0"}} type={reviewUnresolved?"primary":"default"} onClick={()=>{setReviewUnresolved(!reviewUnresolved);setReviewPage(1)}}>{reviewUnresolved?"显示全部凭证":"仅看未找到分类引用"}</Button>
      <Table<ReconstructionRow> size="small" rowKey="voucher_id" loading={reviewLoading} dataSource={reviewData.rows}
        pagination={{current:reviewPage,pageSize:25,total:reviewData.total,onChange:setReviewPage}}
        columns={[{title:"期间",dataIndex:"period"},{title:"凭证",dataIndex:"voucher_no"},
          {title:"核算环节",render:(_,r)=>r.workflows.join("、")},
          {title:"引用发票及业务类型",render:(_,r)=>r.invoice_references.map(i=><div key={i.invoice_id}>{i.number} · {i.category||"待分类"} · {i.destination}</div>)},
          {title:"银行流水候选",render:(_,r)=>r.bank_candidates.map(b=><div key={b.line_no}>第 {b.line_no} 行 · {b.transaction_ids.length?b.transaction_ids.join("、"):"无候选"}</div>)},
          {title:"核查状态",dataIndex:"status"}]}/>
    </Modal>
    <Modal open={gapOpen} title="2026 年 6 月之前功能差距总览" width="min(1250px, 95vw)" footer={null} onCancel={()=>setGapOpen(false)}>
      <Alert type="info" showIcon message="按历史凭证识别处理环节，并统计相关现行单据。数量仅表示记录存在，逐笔关联和功能验收仍需核对。"/>
      <Table<GapRow> size="small" rowKey="category" loading={gapLoading} dataSource={gapRows} pagination={false} scroll={{x:950}}
        columns={[{title:"历史环节",dataIndex:"category"},{title:"涉及凭证",dataIndex:"vouchers"},
          {title:"处理入口",render:(_,r)=>r.path?<a href={r.path}>{r.destination}</a>:r.destination},
          {title:"相关记录",render:(_,r)=>Object.entries(r.record_counts).map(([k,v])=>`${k} ${v}`).join("、")||"专项资料待核"},
          {title:"覆盖情况",dataIndex:"coverage",render:v=><Tag color={v==="有记录，关联待核"?"blue":"orange"}>{v}</Tag>},
          {title:"待核对来源",dataIndex:"evidence_needed"}]}/>
    </Modal>
    <Modal open={assetOpen} title="资产与薪酬历史余额" width="min(1200px, 95vw)" footer={null} onCancel={()=>setAssetOpen(false)}>
      <Alert type="info" showIcon message="按科目核对柠檬云余额表与历史凭证发生额。上级科目包含下级发生额，不能重复汇总。资产卡片、工资明细需要独立原始资料。"/>
      <div style={{margin:"12px 0",display:"flex",gap:8}}>
        {["资产","职工薪酬"].map(k=><Button key={k} type={assetCategory===k?"primary":"default"}
          onClick={()=>{setAssetCategory(k);setAssetPage(1)}}>{k}</Button>)}
      </div>
      <Table<AssetPayrollRow> size="small" rowKey={r=>r.period+"-"+r.code} loading={assetLoading} dataSource={assetData.rows}
        pagination={{current:assetPage,pageSize:50,total:assetData.total,onChange:setAssetPage}} scroll={{x:1250}}
        expandable={{expandedRowRender:r=><div>{r.references.map((v,i)=><Tag key={i}>{v.voucher_no} · 第{v.line_no}行 · {v.subject_code}</Tag>)}</div>}}
        columns={[{title:"期间",dataIndex:"period"},{title:"科目编码",dataIndex:"code"},{title:"科目名称",dataIndex:"name"},
          {title:"核对状态",dataIndex:"status",render:v=><Tag color={v==="一致"?"green":"orange"}>{v}</Tag>},
          {title:"借方差额",dataIndex:"debit_difference"},{title:"贷方差额",dataIndex:"credit_difference"},
          {title:"余额差额",dataIndex:"balance_difference"},
          ...["期初余额-借方","期初余额-贷方","本期发生-借方","本期发生-贷方","期末余额-借方","期末余额-贷方"]
            .map(k=>({title:k,dataIndex:k,align:"right" as const}))]}/>
    </Modal>
    <Modal open={auxOpen} title="历史辅助核算" width="min(1050px, 95vw)" footer={null} onCancel={()=>setAuxOpen(false)}>
      <Alert type="info" showIcon message={`已有辅助分录 ${auxData.total} 条，已解析 ${auxData.resolved} 条。导入仅保存核对资料。`}/>
      <div style={{margin:"12px 0",display:"flex",gap:8,flexWrap:"wrap"}}>
        <Upload accept=".json" showUploadList={false} beforeUpload={f=>{setAuxFile(f);setAuxPreview(undefined);return false}}>
          <Button>选择辅助核算快照</Button>
        </Upload>
        {auxFile&&<Tag>{auxFile.name}</Tag>}
        <Button disabled={!auxFile} loading={auxBusy} onClick={()=>void sendAux("preview")}>核对预览</Button>
        <Button type="primary" disabled={!auxPreview} loading={auxBusy} onClick={()=>void sendAux("import")}>确认保存快照</Button>
      </div>
      {auxPreview&&<Alert type="info" message={`预览 ${auxPreview.total} 条，解析 ${auxPreview.resolved} 条`}/>}
      {auxPreview&&<>
        <h3>往来档案建议</h3>
        <Button type="primary" disabled={!selectedParties.length} onClick={confirmHistoricalParties}>创建所选档案</Button>
        <Table size="small" rowKey="key" dataSource={auxPreview.party_proposals} pagination={{pageSize:10}}
          rowSelection={{selectedRowKeys:selectedParties,onChange:keys=>setSelectedParties(keys.map(String)),
            getCheckboxProps:r=>({disabled:r.status!=="可创建"})}}
          columns={[{title:"编码",dataIndex:"code"},{title:"名称",dataIndex:"name"},{title:"税号",dataIndex:"tax_id"},
            {title:"角色",dataIndex:"role",render:v=>v==="customer"?"客户":"供应商"},
            {title:"分录数",dataIndex:"lines"},{title:"状态",dataIndex:"status"}]}/>
      </>}
      <Table<AuxiliaryRow> size="small" rowKey={r=>r.voucher_id+"-"+r.line_no} dataSource={auxData.rows}
        pagination={{current:auxPage,pageSize:50,total:auxData.total,onChange:setAuxPage}}
        columns={[{title:"期间",dataIndex:"period"},{title:"凭证",dataIndex:"voucher_no"},
          {title:"科目",dataIndex:"subject"},{title:"辅助项",dataIndex:"name"},
          {title:"编码",dataIndex:"code"},{title:"状态",render:(_,r)=>r.resolved?"已解析":"待解析"},
          {title:"往来单位候选",render:(_,r)=>r.party_candidates?.join("、")||"无"},
          {title:"往来账候选",render:(_,r)=>r.subledger_candidates?.join("、")||"无"}]}/>
    </Modal>
    <Modal open={uncategorizedOpen} title="缺少历史分类的发票" width="min(950px, 95vw)" footer={null} onCancel={()=>setUncategorizedOpen(false)}>
      <Alert type="info" showIcon message="此处列出本地登记但缺少柠檬云历史业务类型的发票。请结合原始发票和凭证核对来源。"/>
      <Table<UncategorizedInvoice> size="small" rowKey="id" loading={uncategorizedLoading} dataSource={uncategorized.rows}
        pagination={{current:uncategorizedPage,pageSize:50,total:uncategorized.total,onChange:setUncategorizedPage}}
        columns={[{title:"发票号码",dataIndex:"number"},{title:"日期",dataIndex:"date"},
          {title:"方向",dataIndex:"direction",render:v=>v==="input"?"进项":"销项"},
          {title:"价税合计",dataIndex:"total"},{title:"来源",dataIndex:"source_system",render:v=>v==="invoice_register"?"发票登记":v},
          {title:"税务状态",dataIndex:"tax_status"}]}/>
    </Modal>
    <Modal open={monthlyOpen} title="历史业财税票月度覆盖" width="min(1200px, 95vw)" footer={null} onCancel={()=>setMonthlyOpen(false)}>
      <Alert type="info" showIcon message="按主体和期间统计现有记录。数量为零表示当前模块没有记录，数量大于零仍需核对单据关联。"/>
      <Table<MonthlyCoverage> size="small" rowKey="period" loading={monthlyLoading} dataSource={monthly}
        pagination={{pageSize:25}} scroll={{x:850}} columns={["period","历史凭证","进项发票","销项发票","银行流水","采购入库","销售单","税务对账"]
          .map(k=>({title:k==="period"?"期间":k,dataIndex:k}))}/>
    </Modal>
    <Modal open={taxOpen} title="历史税费期间核对" width="min(1100px, 95vw)" footer={null} onCancel={()=>setTaxOpen(false)}>
      <Alert type="info" showIcon message="比较历史税费科目发生额与现行税务对账记录的期间覆盖。税费分录不能证明申报或抵扣状态。"/>
      <h3>发票税额与凭证税额对照</h3>
      <Alert type="info" message="按开票月份汇总全部人民币发票税额，与进项、销项税科目净发生额比较。差额需结合认证、抵扣、转出及未开票收入核实。"/>
      <Table<TaxComparison> size="small" rowKey={r=>r.period+r.direction} dataSource={taxComparison}
        pagination={{pageSize:25}} expandable={{expandedRowRender:r=><div>
          发票状态 {Object.entries(r.tax_statuses).map(([k,v])=>k+" "+v).join("、")} · 凭证 {r.voucher_refs.join("、")||"无"}
        </div>}} columns={[{title:"期间",dataIndex:"period"},{title:"方向",dataIndex:"direction",render:v=>v==="input"?"进项":"销项"},
          {title:"张数",dataIndex:"invoice_count"},{title:"红字",dataIndex:"red_count"},
          {title:"发票税额",dataIndex:"invoice_tax"},{title:"凭证税额",dataIndex:"booked_tax"},
          {title:"差额",dataIndex:"difference"},{title:"状态",dataIndex:"status"}]}/>
      <h3>税费科目期间</h3>
      <Table<TaxCoverage> size="small" rowKey="period" loading={taxLoading} dataSource={taxCoverage}
        pagination={{pageSize:25}} columns={[
          {title:"期间",dataIndex:"period"},{title:"凭证数",dataIndex:"vouchers"},
          {title:"税费分录",dataIndex:"tax_lines"},{title:"科目",dataIndex:"subjects",render:(v:string[])=>v.join("、")},
          {title:"借方",dataIndex:"debit"},{title:"贷方",dataIndex:"credit"},
          {title:"税务对账",dataIndex:"reconciliation_statuses",render:(v:string[])=>
            v.length?v.map((s,i)=><Tag key={i}>{s==="confirmed"?"已确认":"草稿"}</Tag>):<Tag color="orange">无记录</Tag>}
        ]}/>
    </Modal>
    <Modal open={mappingOpen} title="历史业财税票分类映射" width="min(1200px, 95vw)" footer={null}
      onCancel={()=>setMappingOpen(false)}>
      <Alert type="info" showIcon message="依据柠檬云业务类型及凭证摘要中的完整票号汇总。具体项目和税务状态需独立核验。"/>
      <Table<Mapping> size="small" rowKey={r=>r.direction+r.category} loading={mappingLoading} dataSource={mapping}
        scroll={{x:1000}} columns={[
          {title:"方向",dataIndex:"direction",render:v=>v==="input"?"进项":"销项"},
          {title:"业务类型",dataIndex:"category"},{title:"张数",dataIndex:"count"},
          {title:"处理入口",render:(_,r)=><a href={r.path}>{r.destination}</a>},
          {title:"待补单据",dataIndex:"evidence_needed"},
          {title:"业务归属",dataIndex:"businesses",render:(v:string[])=>v.join("、")||"无"},
          {title:"凭证引用科目",dataIndex:"subjects",render:(v:string[])=>v.join("、")||"无完整票号引用"},
          {title:"无引用",dataIndex:"without_reference"},{title:"无项目",dataIndex:"without_project"},
          {title:"待细分",dataIndex:"unclassified"},{title:"待税核验",dataIndex:"pending_tax"}
        ]}/>
    </Modal>
    <Modal open={coverageOpen} title={"业务关联明细 · "+(coverageCategory||"全部")} width="min(1100px, 95vw)" footer={null}
      onCancel={()=>setCoverageOpen(false)}>
      <Table<Coverage> size="small" rowKey="invoice_id" dataSource={coverage.rows} scroll={{x:900}}
        pagination={{current:coveragePage,pageSize:50,total:coverage.total,onChange:setCoveragePage}} columns={[
          {title:"发票号码",dataIndex:"number"},{title:"日期",dataIndex:"date"},{title:"价税合计",dataIndex:"total"},
          {title:"业务归属",dataIndex:"businesses",render:(v:string[])=>v.join("、")||"无"},
          {title:"分配",dataIndex:"allocation"},{title:"细分",dataIndex:"classification"},
          {title:"细分类别",dataIndex:"target_kinds",render:(v:string[])=>v.join("、")||"无"},
          {title:"凭证摘要引用科目",dataIndex:"voucher_subjects",render:(v:Coverage["voucher_subjects"])=>v.map(x=>x.name).join("、")||"无完整票号引用"},
          {title:"科目核对候选",dataIndex:"subject_candidates",render:(v:Coverage["subject_candidates"])=>
            v?.map(x=>x.name).join("、")||"待核对"},
          {title:"同月金额候选",dataIndex:"amount_candidates",render:(v:Coverage["amount_candidates"])=>
            v?.length?<Tooltip title={<div>{v.map(x=><div key={x.voucher_id+"-"+x.line_no}>
              {x.period} {x.voucher_no} 第{x.line_no}行 · {x.name} · {x.amount} · {x.memo}
            </div>)}</div>}><Tag color="orange">{v.length} 条待复核</Tag></Tooltip>:"—"},
          {title:"税务状态",dataIndex:"tax_status",render:v=>({pending:"待核验",verified_deductible:"可抵扣",non_deductible:"不可抵扣",void:"作废"}[v as string]||v)},
          {title:"正式凭证",dataIndex:"has_live_journal",render:v=>v?"已关联":"未关联"}]}/>
    </Modal>
    <Modal open={!!workflow} title={workflow} width="min(1000px, 95vw)" footer={null} onCancel={()=>setWorkflow(undefined)}>
      <Table size="small" rowKey={r=>r.voucher_id+"-"+r.line_no} dataSource={workflowRows.rows}
        pagination={{current:workflowPage,pageSize:50,total:workflowRows.total,onChange:setWorkflowPage}}
        columns={[{title:"期间",dataIndex:"period"},{title:"凭证",dataIndex:"voucher_no"},
          {title:"科目",dataIndex:"subject_name"},{title:"摘要",dataIndex:"memo"},
          {title:"借方",dataIndex:"debit",align:"right"},{title:"贷方",dataIndex:"credit",align:"right"}]}/>
    </Modal>
    <Modal open={!!selected} title={selected?.category} width="min(900px, 95vw)" footer={null} onCancel={()=>setSelected(undefined)}>
      <Table<Detail> size="small" rowKey={r=>r.voucher_id+"-"+r.line_no} dataSource={detail.rows}
        pagination={{current:page,pageSize:50,total:detail.total,onChange:setPage}} columns={[
          {title:"期间",dataIndex:"period"},{title:"凭证",dataIndex:"voucher_no"},
          {title:"摘要",dataIndex:"memo"},{title:"借方",dataIndex:"debit",align:"right"},
          {title:"贷方",dataIndex:"credit",align:"right"}
        ]}/>
    </Modal>
    <Modal open={referenceOpen} title="历史凭证业务单号引用" width="min(1100px, 95vw)" footer={null} onCancel={()=>setReferenceOpen(false)}>
      <Alert type="info" showIcon message="核对凭证摘要中完整出现的采购来源、入库单及销售单号。未找到引用时需核对原始单据，金额相同不足以确认关联。"/>
      <Table size="small" loading={referenceLoading} dataSource={referenceData.rows} rowKey={r=>r.period+r.voucher_no+r.line_no+r.reference}
        pagination={{current:referencePage,pageSize:50,total:referenceData.total,onChange:setReferencePage}}
        columns={[{title:"期间",dataIndex:"period"},{title:"凭证",dataIndex:"voucher_no"},{title:"分录",dataIndex:"line_no"},
          {title:"摘要",dataIndex:"memo"},{title:"单号",dataIndex:"reference"},{title:"业务单据",render:(_,r)=>r.documents.map(d=>d.kind+" "+d.number).join("、")},
          {title:"状态",dataIndex:"status"}]}/>
    </Modal>
    <Modal open={bankOpen} title="历史凭证银行分录" width="min(1100px, 95vw)" footer={null} onCancel={()=>setBankOpen(false)}>
      <Alert type="info" showIcon message="来源为柠檬云凭证中的银行科目。按主体、科目、月份、方向及金额双向核对。候选仍需核对原始流水。"/>
      <Table<BankRow> size="small" rowKey={r=>r.period_ym+"-"+r.voucher_no+"-"+r.line_no}
        loading={bankLoading} dataSource={bankData.rows} scroll={{x:850}}
        pagination={{current:bankPage,pageSize:50,total:bankData.total,onChange:setBankPage}}
        columns={[{title:"日期",dataIndex:"voucher_date"},{title:"凭证",dataIndex:"voucher_no"},
          {title:"银行科目",dataIndex:"account_name"},{title:"摘要",dataIndex:"memo"},
          {title:"核对状态",width:145,render:(_,r)=><Tag color={r.status==="双向唯一候选"?"blue":r.status==="无候选"?"default":"orange"}>{r.status}</Tag>},
          {title:"流水候选",width:220,render:(_,r)=>r.transactions.map(t=><div key={t.id}><Tooltip title={t.summary+" · "+t.counterparty+" · "+t.claim_status}>{t.date} · 流水 {t.id}</Tooltip></div>)},
          {title:"借方",dataIndex:"debit",align:"right"},{title:"贷方",dataIndex:"credit",align:"right"}]}/>
    </Modal>
  </>;
}

type SubjectRegisterRow={kind:string;id:number;number:string;date:string;direction:string;total:string;
  subjects:string[];status:string;category?:string|null;tax_status?:string|null;tax_amount?:string|null;businesses:string[];project_id?:number|null;references:unknown[];amount_party_candidates?:{voucher_id:number;voucher_no:string;period:string;line_no:number;subject_code:string;subject_name:string;memo:string}[];account_checks:{code:string;name:string|null;status:string}[]};
function DocumentSubjectRegister({entity}:{entity?:number}) {
  const [open,setOpen]=useState(false);
  const [page,setPage]=useState(1);
  const [data,setData]=useState<{total:number;rows:SubjectRegisterRow[];summary:Record<string,number>}>();
  const [error,setError]=useState("");
  const [loading,setLoading]=useState(false);
  useEffect(()=>{
    if(!open||!entity)return;
    let active=true;setLoading(true);setError("");setData(undefined);
    apiFetch<NonNullable<typeof data>>(`/api/v1/ledger/historical/document-subject-register?entity_id=${entity}&offset=${(page-1)*50}&limit=50`)
      .then(r=>{if(active)setData(r)}).catch(e=>{if(active)setError(String(e))})
      .finally(()=>{if(active)setLoading(false)});
    return ()=>{active=false};
  },[open,entity,page]);
  const [exporting,setExporting]=useState(false);
  async function downloadRegister(){
    if(!entity)return;
    setExporting(true);setError("");
    try {
      const result=await apiFetch<unknown>("/api/v1/ledger/historical/document-subject-register/export?entity_id="+entity);
      const url=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:"application/json"}));
      const a=document.createElement("a");a.href=url;a.download="逐单历史科目台账.json";a.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(e){setError(String(e))}finally{setExporting(false)}
  }
  return <>
    <Button disabled={!entity} onClick={()=>{setPage(1);setOpen(true)}}>逐单历史科目台账</Button>
    <Modal width={1100} open={open} title="逐单历史科目台账" footer={null} onCancel={()=>setOpen(false)}>
      <Button loading={exporting} onClick={()=>void downloadRegister()}>下载完整台账</Button>
      <p>按柠檬云凭证摘要和银行账户、期间、方向、金额匹配。候选科目需核实，历史账目保持不变。</p>
      {error&&<Alert type="error" message={error}/>}
      {data&&<Space wrap>{Object.entries(data.summary).map(([k,v])=><Tag key={k}>{k} {v}</Tag>)}</Space>}
      <Table size="small" loading={loading} rowKey={r=>r.kind+":"+r.id} dataSource={data?.rows??[]}
        pagination={{current:page,pageSize:50,total:data?.total??0,showSizeChanger:false,onChange:setPage}}
        columns={[{title:"类型",render:(_,r)=>r.kind==="invoice"?"发票":"银行流水"},
          {title:"单号",dataIndex:"number"},{title:"日期",dataIndex:"date"},{title:"金额",dataIndex:"total"},
          {title:"业务类型",dataIndex:"category",render:v=>v||"待分类"},
          {title:"业务归属",render:(_,r)=>r.businesses.join("、")||(r.project_id?"项目 #"+r.project_id:"待确认")},
          {title:"税务状态",render:(_,r)=>r.tax_status?[r.tax_status,r.tax_amount].join(" / "):"—"},
          {title:"科目核对",render:(_,r)=>r.account_checks.length?r.account_checks.map(a=>
            <Tag key={a.code} color={a.status==="编码名称一致"?"green":"orange"}>{a.code} {a.name} · {a.status}</Tag>):"待核实"},{title:"状态",dataIndex:"status"}]}
        expandable={{expandedRowRender:r=><>
          {!!r.amount_party_candidates?.length&&<Table size="small" pagination={false}
            rowKey={x=>x.voucher_id+":"+x.line_no} dataSource={r.amount_party_candidates}
            columns={[{title:"候选期间",dataIndex:"period"},{title:"凭证号",dataIndex:"voucher_no"},
              {title:"科目",render:(_,x)=>x.subject_code+" "+x.subject_name},{title:"摘要",dataIndex:"memo"}]}/>}
          <pre style={{whiteSpace:"pre-wrap"}}>{JSON.stringify(r.references,null,2)}</pre></>}}/>
    </Modal>
  </>;
}

type CloudLinkRow={number:string;direction:string;status:string;cloud_voucher_id:string;
  attribution:{status:string;attributed_lines:{subject_code:string;subject_name:string}[]};
  subject_candidates:{subject_code:string;subject_name:string}[];
  invoice_lines:{name:string;tax_rate:string;amount:string;tax:string;tax_category:string;category:string}[];
  vouchers:{id:number;voucher_no:string;period:string;lines:{subject_code:string;subject_name:string;debit:string;credit:string;memo:string}[]}[]};
function CloudVoucherLinks({entity}:{entity?:number}) {
  const [period,setPeriod]=useState("2026-09");
  const [open,setOpen]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [rows,setRows]=useState<CloudLinkRow[]>([]);
  async function load(){
    if(!entity)return;
    setBusy(true);setError("");setRows([]);
    try{
      const result=await apiFetch<{rows:CloudLinkRow[]}>(`/api/v1/ledger/historical/cloud-invoice-voucher-links?entity_id=${entity}&period=${period}`);
      setRows(result.rows);
    }catch(e){setError(String(e))}finally{setBusy(false)}
  }
  return <><Button disabled={!entity} onClick={()=>setOpen(true)}>柠檬云发票凭证关联</Button>
    <Modal width={1000} title="柠檬云发票凭证关联" open={open} footer={null} onCancel={()=>setOpen(false)}>
      <Space><Input type="month" value={period} onChange={e=>setPeriod(e.target.value)}/>
        <Button loading={busy} disabled={!period} onClick={()=>void load()}>只读核对</Button></Space>
      <p>按云端凭证 ID 关联。合并凭证的单票分录仍需核实。</p>
      {error&&<Alert type="error" message={error}/>}
      <Table size="small" rowKey={r=>r.direction+":"+r.number} dataSource={rows}
        columns={[{title:"发票号码",dataIndex:"number"},{title:"方向",dataIndex:"direction"},
          {title:"分录核对",render:(_,r)=><Tag color={r.attribution?.attributed_lines.length?"green":"orange"}>{r.attribution?.status||r.status}</Tag>},
          {title:"单票科目",render:(_,r)=>r.attribution?.attributed_lines.map(l=>l.subject_code+" "+l.subject_name).join("、")||
            (r.subject_candidates?.length?<Tag color="orange">候选 · {r.subject_candidates.map(l=>l.subject_code+" "+l.subject_name).join("、")}</Tag>:"待核实")},
          {title:"凭证号",render:(_,r)=>r.vouchers.map(v=>v.voucher_no).join("、")}]}
        expandable={{expandedRowRender:r=><><Table size="small" pagination={false} rowKey={(_,i)=>String(i)}
          dataSource={r.invoice_lines??[]} columns={[{title:"云端品名",dataIndex:"name"},{title:"税率",dataIndex:"tax_rate"},
            {title:"税务类别",dataIndex:"tax_category"},{title:"金额",dataIndex:"amount"},{title:"税额",dataIndex:"tax"}]}/>
          {r.vouchers.map(v=><Table key={v.id} size="small" pagination={false}
          rowKey={(_,i)=>String(i)} dataSource={v.lines} columns={[{title:"科目",render:(_,l)=>l.subject_code+" "+l.subject_name},
            {title:"摘要",dataIndex:"memo"},{title:"借方",dataIndex:"debit"},{title:"贷方",dataIndex:"credit"}]}/>)}</>}}/>
    </Modal></>;
}
