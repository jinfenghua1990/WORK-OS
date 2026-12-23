import {Button,Modal,Select,Tag,Tooltip} from "antd";
import {useState} from "react";
import {apiFetch} from "../../shared/api/client";

type Props={kind:"bank"|"invoice";ids:number[];options:{value:number;label:string}[];
 notify:(s:string)=>void;refresh:()=>void;batch?:boolean;value?:number|null;hint?:string;excluded?:number;locked?:boolean};
export function AccountChoice({kind,ids,options,notify,refresh,batch,value,hint,locked,excluded=0}:Props){
 const [open,setOpen]=useState(false);
 const [selected,setSelected]=useState<number>();
 const [busy,setBusy]=useState(false);
 async function save(id?:number){
   setBusy(true);
   try{
     await apiFetch("/api/v1/treasury/account-selection",{method:"PATCH",body:JSON.stringify({kind,ids,account_id:id??null})});
     setOpen(false);setSelected(undefined);refresh();notify("已更新 "+ids.length+" 条科目选择，未生成凭证");
   }catch(e){notify(e instanceof Error?e.message:"科目保存失败")}finally{setBusy(false)}
 }
 const label=options.find(o=>o.value===value)?.label;
 if(locked)return <Tooltip title={hint||label}><span>{hint||label||"待核对"}</span></Tooltip>;
 if(batch)return <><Button disabled={!ids.length} onClick={()=>{setSelected(undefined);setOpen(true)}}>批量设置科目</Button>{excluded>0&&<span>已排除 {excluded} 张只读票</span>}
 <Modal open={open} title={"批量调整科目 · 已选 "+ids.length+" 条"} onCancel={()=>{if(!busy){setSelected(undefined);setOpen(false)}}}
   confirmLoading={busy} okButtonProps={{disabled:selected===undefined||!ids.length}} onOk={()=>void save(selected||undefined)}>
   {excluded>0&&<p>本次不修改 {excluded} 张红字或其他只读发票。</p>}
   <p>仅修改科目选择，已关联凭证的单据请先在凭证中核对。</p>
   <Select style={{width:"100%"}} showSearch optionFilterProp="label" placeholder="输入科目编码或名称"
     options={[{value:0,label:"清除指定科目，恢复规则判断"},...options]} value={selected} onChange={setSelected}/>
 </Modal></>;
 return <div onDoubleClick={e=>e.stopPropagation()} style={{display:"flex",alignItems:"center"}}>
 {value?<Tag color="blue">指定</Tag>:null}
 <Select style={{flex:1,minWidth:0}} size="small" allowClear showSearch optionFilterProp="label" popupMatchSelectWidth={340}
   placeholder={<span style={{color:hint?.startsWith("自动")?"#237804":"#ad6800"}}>{hint||"待确认"}</span>}
   title={label||hint} loading={busy} disabled={busy} value={value??undefined} options={options} onChange={v=>void save(v)}/>
 </div>
}
