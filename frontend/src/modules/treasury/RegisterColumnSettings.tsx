import { Button, Checkbox, Popover } from "antd";
import { InvoiceColumnOrder } from "./InvoiceColumnOrder";

export function RegisterColumnSettings({columns:rawColumns,onChange:setRawColumns,options,onReset}:{
  columns:string[];
  onChange:(keys:string[])=>void;
  options:{value:string;label:string}[];
  onReset:()=>void;
}){
  const rawColLabel=(key:string)=>options.find(item=>item.value===key)?.label??key;
  return (
        <Popover trigger="click" placement="bottomRight" content={<div style={{width:"min(380px, calc(100vw - 56px))",maxHeight:"calc(100dvh - 72px)",overflowY:"auto",overscrollBehavior:"contain"}}>
          {rawColumns.length>0&&<InvoiceColumnOrder columns={rawColumns} onChange={setRawColumns} label={rawColLabel}/>}
          <div style={{fontWeight:600,marginBottom:8}}>选择要显示的原始字段</div>
          <Checkbox.Group value={rawColumns} onChange={v=>setRawColumns([...rawColumns.filter(k=>v.includes(k)),...v.filter(k=>!rawColumns.includes(k))])}
            options={options}
            style={{display:"grid",gridTemplateColumns:"repeat(auto-fit,minmax(min(155px,100%),1fr))",gap:"6px 10px"}}/>
          <Button size="small" style={{marginTop:10}} onClick={onReset}>恢复常用列</Button>
        </div>}>
          <Button>列设置</Button>
        </Popover>
  );
}
