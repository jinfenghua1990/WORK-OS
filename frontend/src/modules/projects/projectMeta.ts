// Shared labels for the meeting / exhibition project domain.
export const cats = [
  ["accommodation", "酒店住宿费"],
  ["venue", "会议场地费"],
  ["catering", "餐饮及茶歇费"],
  ["booth", "会场布置费（含历史搭建）"],
  ["equipment", "音响及设备费"],
  ["materials", "会议资料及物料费"],
  ["travel", "交通及差旅费"],
  ["logistics", "运输及物流费"],
  ["personnel", "人员及劳务费"],
  ["photography", "摄影摄像费"],
  ["entrusted", "委托承办费用"],
  ["other", "其他费用"],
].map(([value, label]) => ({ value, label }));

export const statuses: Record<string, string> = {
  preparing: "筹备",
  executing: "执行中",
  closing: "结算中",
  settled: "已结清",
  archived: "已归档",
  cancelled: "取消",
};

export const projectTypeName = (value: string) =>
  ({ meeting: "会议", activity: "活动", exhibition: "历史会务" } as Record<string, string>)[value] ?? value;

export const meetingModeName = (value?: string | null) =>
  ({ online: "线上会议", offline: "线下会议" } as Record<string, string>)[value ?? ""] ?? "会议";

export const projectTypeLabel = (value: string, meetingMode?: string | null) =>
  value === "meeting" ? meetingModeName(meetingMode) : projectTypeName(value);

export const categoryName = (value: unknown) =>
  cats.find((item) => item.value === value)?.label ?? String(value ?? "—");

export const money = (value: unknown, currency?: string) => {
  if (value === null || value === undefined || value === "") return "—";
  const text = Number(value).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return (currency ? currency + " " : "") + text;
};
