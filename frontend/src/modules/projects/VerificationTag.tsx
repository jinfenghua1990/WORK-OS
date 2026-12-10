import { Tag } from "antd";
export function VerificationTag({value}:{value:unknown}){
  const v=value as {state?:string;reason?:string}|undefined;
  const labels:Record<string,string>={matched:"票款一致",partial:"部分收付",pending:"待核对",review:"需复核",inactive:"未生效"};
  return <Tag title={v?.reason} color={v?.state==="matched"?"green":v?.state==="review"?"red":v?.state==="partial"?"blue":"default"}>{labels[v?.state??""]??"待校验"}</Tag>;
}
