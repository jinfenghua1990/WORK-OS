/** Extract explicit meeting fields without inferring missing values. */
export function extractMeetingFields(text:string):Record<string,string> {
  const fields:Record<string,string>={};
  const lines=text.replace(/\r/g,"").split("\n").map(v=>v.trim()).filter(Boolean);
  const labels:Record<string,string>={
    "会议名称":"name","项目名称":"name","活动名称":"name",
    "客户名称":"customer_name","客户":"customer_name",
    "协会名称":"association_name","协会":"association_name",
    "城市":"city","会议城市":"city","举办城市":"city",
    "会议地点":"venue","地点":"venue","会场":"venue","会议场地":"venue","线上平台":"venue",
    "会议编号":"project_no","项目编号":"project_no","备注":"note",
  };
  const keys=Object.keys(labels).sort((a,b)=>b.length-a.length);
  for(const line of lines){
    for(const key of keys){
      const match=line.match(new RegExp("^"+key+"\\s*[：:]\\s*(.+)$"));
      if(match&&!fields[labels[key]])fields[labels[key]]=match[1].trim();
    }
    const amount=line.match(/^(?:合同金额|合同总额|含税金额)\s*[：:]\s*[¥￥]?\s*([\d,]+(?:\.\d{1,2})?)\s*元?$/);
    if(amount)fields.contract_amount=amount[1].replace(/,/g,"");
    const mode=line.match(/^(?:会议形式|项目类型)\s*[：:]\s*(.+)$/);
    if(mode){if(/线上/.test(mode[1]))fields.project_kind="meeting_online";else if(/线下/.test(mode[1]))fields.project_kind="meeting_offline";else if(/活动/.test(mode[1]))fields.project_kind="activity";}
  }
  if(!fields.name){
    const heading=lines.find(v=>v.length<=100&&!/[：:]/.test(v)&&/(会议|交流会|研讨会|座谈会|论坛|培训会)$/.test(v));
    if(heading)fields.name=heading;
  }
  const validDate=(y:string,m:string,d:string)=>{
    const date=new Date(Number(y),Number(m)-1,Number(d));
    return date.getFullYear()===Number(y)&&date.getMonth()===Number(m)-1&&date.getDate()===Number(d)
      ? y+"-"+m.padStart(2,"0")+"-"+d.padStart(2,"0"):undefined;
  };
  const datePattern=/(20\d{2})\s*[年.\/-]\s*(\d{1,2})\s*[月.\/-]\s*(\d{1,2})\s*日?/g;
  const explicitDateLine=lines.find(v=>/^(?:会议日期|会议时间|活动日期|开始日期|日期)\s*[：:]/.test(v));
  const wholeDates=[...text.matchAll(datePattern)];
  const dateLine=explicitDateLine??(wholeDates.length===1?lines.find(v=>v.includes(wholeDates[0][0])):undefined);
  if(dateLine){
    const found=[...dateLine.matchAll(datePattern)].map(m=>validDate(m[1],m[2],m[3])).filter((v):v is string=>!!v);
    if(found[0])fields.starts_on=found[0];
    if(found[1])fields.ends_on=found[1];
    const times=[...dateLine.matchAll(/(?:^|\s)([01]?\d|2[0-3])[:：]([0-5]\d)/g)];
    if(times[0])fields.start_time=times[0][1].padStart(2,"0")+":"+times[0][2];
    if(times[1])fields.end_time=times[1][1].padStart(2,"0")+":"+times[1][2];
  }
  for(const line of lines){
    const m=line.match(/^(开始日期|结束日期)\s*[：:]\s*(20\d{2})\s*[年.\/-]\s*(\d{1,2})\s*[月.\/-]\s*(\d{1,2})/);
    if(m){const date=validDate(m[2],m[3],m[4]);if(date)fields[m[1]==="开始日期"?"starts_on":"ends_on"]=date;}
    const t=line.match(/^(开始时间|结束时间)\s*[：:]\s*([01]?\d|2[0-3])[:：]([0-5]\d)/);
    if(t)fields[t[1]==="开始时间"?"start_time":"end_time"]=t[2].padStart(2,"0")+":"+t[3];
  }
  return fields;
}
