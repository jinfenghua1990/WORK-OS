import { Alert, Button, Card, Col, DatePicker, Modal, Row, Select, Space, Statistic, Tag, Tooltip } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiFetch } from "../../shared/api/client";
import { ExhibitionWorkspace } from "./ExhibitionWorkspace";
import type { UserProfile } from "../../shared/api/l1";

type Meeting = {
  id: number;
  project_no: string;
  name: string;
  project_type: string;
  meeting_mode: string | null;
  start_time: string | null;
  end_time: string | null;
  status: string;
  starts_on: string | null;
  ends_on: string | null;
  city: string;
  venue: string;
  note: string;
  entity_id: number;
  entity_name: string | null;
  owner_name: string | null;
  contract_count: number;
  contract_income: string;
  contract_expense: string;
  budget_total: string;
  budget_line_count: number;
  actual_expense: string;
  invoice_count: number;
  task_total: number;
  task_open: number;
  member_count: number;
  members: string[];
  duration_days: number;
};

type CalendarResp = {
  from: string;
  to: string;
  items: Meeting[];
  totals: {
    meetings: number;
    contract_income: string;
    contract_expense: string;
    budget_total: string;
    actual_expense: string;
    invoice_count: number;
    task_open: number;
  };
};

type MeetingSession = { id: number; session_on: string; start_time: string | null; end_time: string | null; meeting_mode: string | null; city: string | null; venue: string | null };
type CalendarEvent = { meeting: Meeting; session: MeetingSession | null; sessionsUnavailable: boolean };
type FinanceIssue = { kind: string; record_type: string; record_id: number; reference: string; date: string; amount: string; currency: string };
type ProjectOperatingReport = { reconciliation?: { issue_details?: FinanceIssue[] } };
type CalendarTask = { id: number; project: Meeting; title: string; due_on: string | null; assignee_name: string | null; kind: "task" | "finance"; detail: string; date: string };

const formatTime = (start?: string | null, end?: string | null) => {
  if (!start && !end) return "时间待定";
  if (!start) return `结束 ${end!.slice(0, 5)}`;
  return end ? `${start.slice(0, 5)}–${end.slice(0, 5)}` : start.slice(0, 5);
};
const modeText = (mode?: string | null) => mode === "online" ? "线上会议" : mode === "offline" ? "线下会议" : "形式待定";
const placeText = (city?: string | null, venue?: string | null) => [city, venue].filter(Boolean).filter((part, index, all) => all.indexOf(part) === index).join(" · ") || "地点待定";

type Scope = { entity_id: number; entity_name: string };
const STATUS: Record<string, { label: string; color: string }> = {
  preparing: { label: "筹备", color: "blue" },
  executing: { label: "执行中", color: "green" },
  closing: { label: "结算中", color: "orange" },
  settled: { label: "已结清", color: "cyan" },
  archived: { label: "已归档", color: "default" },
  cancelled: { label: "已取消", color: "red" },
};
const TYPE: Record<string, string> = { meeting: "会议", activity: "活动", exhibition: "展会" };
const MODE: Record<string, string> = { online: "线上", offline: "线下" };
const ISSUE_LABEL: Record<string, string> = {
  unmatched_invoice: "发票待归合同 / 费用",
  void_claim: "作废发票待核验",
  inactive_contract: "失效合同关联待处理",
  unverified_payment: "收付款待财务核对",
  unmatched_payment: "收付款待归合同",
};

function spanDays(meeting: Meeting, from: Dayjs, to: Dayjs): Dayjs[] {
  if (!meeting.starts_on) return [];
  const start = dayjs(meeting.starts_on).startOf("day");
  const end = dayjs(meeting.ends_on ?? meeting.starts_on).startOf("day");
  const days: Dayjs[] = [];
  for (let cursor = start; !cursor.isAfter(end, "day"); cursor = cursor.add(1, "day")) {
    if (cursor.isBefore(from, "day") || cursor.isAfter(to, "day")) continue;
    days.push(cursor);
    if (days.length > 62) break;
  }
  return days;
}

export function MeetingCalendar({ currentUser }: { currentUser: UserProfile }) {
  const navigate = useNavigate();
  const [anchor, setAnchor] = useState<Dayjs>(dayjs().startOf("day"));
  const [followToday, setFollowToday] = useState(true);
  const [selected, setSelected] = useState<Dayjs>(dayjs());
  const [entityId] = useState<number | undefined>();
  const [projectType, setProjectType] = useState<string>("meeting");
  const [data, setData] = useState<CalendarResp | null>(null);
  const [sessions, setSessions] = useState<Record<number, MeetingSession[] | null>>({});
  const [, setScopes] = useState<Scope[]>([]);
  const [detail, setDetail] = useState<Meeting | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [version, setVersion] = useState(0);
  const [tasks, setTasks] = useState<CalendarTask[]>([]);
  const [tasksError, setTasksError] = useState("");
  const [tasksLoading, setTasksLoading] = useState(false);

  // 从选定日期所在周开始展示六周，保证月末仍能看到约一个月的后续档期。
  const from = useMemo(() => anchor.subtract((anchor.day() + 6) % 7, "day").startOf("day"), [anchor]);
  const to = useMemo(() => from.add(41, "day").endOf("day"), [from]);
  const calendarDays = useMemo(() => Array.from({ length: 42 }, (_, index) => from.add(index, "day")), [from]);

  useEffect(() => {
    const refreshDate = () => {
      const today = dayjs().startOf("day");
      if (followToday) setAnchor((current) => current.isSame(today, "day") ? current : today);
    };
    const timer = window.setInterval(refreshDate, 60000);
    document.addEventListener("visibilitychange", refreshDate);
    return () => { window.clearInterval(timer); document.removeEventListener("visibilitychange", refreshDate); };
  }, [followToday]);

  useEffect(() => {
    const controller = new AbortController();
    apiFetch<Scope[]>("/api/v1/business-bridge/project/scopes", { signal: controller.signal })
      .then((rows) => { if (!controller.signal.aborted) setScopes(rows ?? []); })
      .catch(() => { /* 主体筛选不可用时不阻塞日历 */ });
    return () => controller.abort();
  }, [currentUser.id]);

  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ from: from.format("YYYY-MM-DD"), to: to.format("YYYY-MM-DD") });
    if (entityId) query.set("entity_id", String(entityId));
    if (projectType) query.set("project_type", projectType);
    setLoading(true);
    setError("");
    apiFetch<CalendarResp>(`/api/v1/projects/exhibitions/calendar?${query.toString()}`, { signal: controller.signal })
      .then(async (resp) => {
        const result = await Promise.allSettled(resp.items.map((meeting) => apiFetch<MeetingSession[]>(`/api/v1/projects/exhibitions/projects/${meeting.id}/sessions`, { signal: controller.signal })));
        if (!controller.signal.aborted) {
          const sessionMap: Record<number, MeetingSession[] | null> = {};
          resp.items.forEach((meeting, index) => { const item = result[index]; sessionMap[meeting.id] = item.status === "fulfilled" && Array.isArray(item.value) ? item.value : null; });
          setSessions(sessionMap);
          setData(resp);
        }
      })
      .catch((err) => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : String(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [from, to, entityId, projectType, version]);

  const byDay = useMemo(() => {
    const map: Record<string, CalendarEvent[]> = {};
    for (const meeting of data?.items ?? []) {
      const meetingSessions = sessions[meeting.id];
      if (meetingSessions?.length) {
        for (const session of meetingSessions) {
          if (session.session_on >= from.format("YYYY-MM-DD") && session.session_on <= to.format("YYYY-MM-DD")) {
            (map[session.session_on] ??= []).push({ meeting, session, sessionsUnavailable: false });
          }
        }
      } else {
        for (const day of spanDays(meeting, from, to)) {
          const key = day.format("YYYY-MM-DD");
          (map[key] ??= []).push({ meeting, session: null, sessionsUnavailable: meetingSessions === null || meetingSessions === undefined });
        }
      }
    }
    return map;
  }, [data, sessions, from, to]);

  useEffect(() => {
    const controller = new AbortController();
    setTasksLoading(true);
    setTasksError("");
    apiFetch<Meeting[]>("/api/v1/projects/exhibitions/projects", { signal: controller.signal })
      .then(async (projects) => {
        const visible = projects.filter((project) => (!entityId || project.entity_id === entityId) && (!projectType || project.project_type === projectType));
        const results = await Promise.all(visible.map(async (project) => {
          const [taskResult, financeResult] = await Promise.allSettled([
            apiFetch<{id:number;title:string;status:string;due_on:string|null;assignee_name:string|null}[]>(`/api/v1/projects/exhibitions/projects/${project.id}/tasks`, { signal: controller.signal }),
            apiFetch<ProjectOperatingReport>(`/api/v1/projects/exhibitions/projects/${project.id}/operating-report`, { signal: controller.signal }),
          ]);
          const projectTasks: CalendarTask[] = taskResult.status === "fulfilled"
            ? taskResult.value.filter((task) => task.status !== "done").map((task) => ({
                id: task.id, project, title: task.title, due_on: task.due_on, assignee_name: task.assignee_name,
                kind: "task", detail: "会务任务", date: task.due_on ?? "9999-12-31",
              }))
            : [];
          const financeTasks: CalendarTask[] = financeResult.status === "fulfilled"
            ? (financeResult.value.reconciliation?.issue_details ?? []).map((issue, index) => ({
                id: issue.record_id * 100 + index, project, title: ISSUE_LABEL[issue.kind] ?? "财务事项待处理",
                due_on: null, assignee_name: null, kind: "finance",
                detail: [issue.reference, issue.date, issue.amount ? `${issue.currency} ${issue.amount}` : ""].filter(Boolean).join(" · "),
                date: issue.date || "9999-12-31",
              }))
            : [];
          const hasEnded = !!project.ends_on && dayjs(project.ends_on).isBefore(dayjs(), "day");
          const projectOpen = !["settled", "archived", "cancelled"].includes(project.status);
          if (hasEnded && projectOpen) {
            financeTasks.unshift({
              id: -project.id, project, title: "会后发票跟进", due_on: null, assignee_name: null, kind: "finance",
              detail: `已关联 ${project.invoice_count ?? 0} 张；核对领取、合同归属及票据状态`,
              date: project.ends_on!,
            });
          }
          return [...projectTasks, ...financeTasks];
        }));
        return results.flat().sort((a, b) => a.date.localeCompare(b.date));
      })
      .then((rows) => { if (!controller.signal.aborted) setTasks(rows); })
      .catch((err) => { if (!controller.signal.aborted) { setTasks([]); setTasksError(err instanceof Error ? err.message : String(err)); } })
      .finally(() => { if (!controller.signal.aborted) setTasksLoading(false); });
    return () => controller.abort();
  }, [entityId, projectType, version]);

  // 双击会议跳转到会务清单，并直接打开对应项目
  const jumpToList = (meetingId: number) => {
    navigate(`/projects/exhibitions?project=${meetingId}`);
  };

  // 按周分行：整周无会议的行压缩高度，把空间让给有会议的周
  const calendarWeeks = useMemo(() => {
    const rows: { days: Dayjs[]; hasMeeting: boolean }[] = [];
    for (let index = 0; index < calendarDays.length; index += 7) {
      const days = calendarDays.slice(index, index + 7);
      const hasMeeting = days.some((day) => (byDay[day.format("YYYY-MM-DD")]?.length ?? 0) > 0);
      rows.push({ days, hasMeeting });
    }
    return rows;
  }, [calendarDays, byDay]);

  const totals = data?.totals;

  return (
    <section>
      <Space wrap style={{ margin: "12px 0" }}>
        <Button onClick={() => { setFollowToday(false); setAnchor(from.subtract(7, "day")); }}>上一周</Button>
        <DatePicker allowClear={false} value={anchor} onChange={(value) => { if (value) { setFollowToday(false); setAnchor(value.startOf("day")); setSelected(value); } }} />
        <Button onClick={() => { setFollowToday(false); setAnchor(from.add(7, "day")); }}>下一周</Button>
        <Button onClick={() => { const today = dayjs(); setFollowToday(true); setAnchor(today.startOf("day")); setSelected(today); }}>今天</Button>
        <span className="meeting-range-label">显示 {from.format("YYYY-MM-DD")} 至 {to.format("YYYY-MM-DD")} · {followToday ? "自动跟随今天" : "手动浏览"}</span>
        <Select
          style={{ width: 120 }}
          value={projectType}
          onChange={setProjectType}
          options={[
            { value: "meeting", label: "会议" },
            { value: "activity", label: "活动" },
            { value: "exhibition", label: "展会" },
            { value: "", label: "全部类型" },
          ]}
        />
        <Button loading={loading} onClick={() => setVersion((n) => n + 1)}>刷新</Button>
      </Space>

      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}

      <Row gutter={12}>
        <Col span={8}><Card size="small"><Statistic title="显示范围内会议" value={data?.items.length ?? 0} suffix="场" /></Card></Col>
        <Col span={8}><Card size="small"><Statistic title="已关联发票" value={totals?.invoice_count ?? 0} suffix="张" /></Card></Col>
        <Col span={8}><Card size="small"><Statistic title="未完成任务" value={totals?.task_open ?? 0} suffix="项" valueStyle={{ color: (totals?.task_open ?? 0) > 0 ? "#d97706" : undefined }} /></Card></Col>
      </Row>

      <div className="meeting-calendar-layout">
        <Card size="small" className="meeting-calendar-panel" loading={loading}>
          <div className="meeting-calendar-weekdays">{["一", "二", "三", "四", "五", "六", "日"].map((day, index) => <span key={day} className={index >= 5 ? "is-weekend" : undefined}>周{day}</span>)}</div>
          <div className="meeting-calendar-grid">{calendarWeeks.map((week, weekIndex) => (
            <div key={weekIndex} className={`meeting-calendar-week ${week.hasMeeting ? "has-meeting" : "is-compact"}`}>
              {week.days.map((date) => {
                const key = date.format("YYYY-MM-DD");
                const meetings = byDay[key] ?? [];
                const today = date.isSame(dayjs(), "day");
                return <div key={key} role="button" tabIndex={0} aria-label={`${key}，${meetings.length} 场会议`}
                  className={`meeting-calendar-date month-tone-${date.month() % 2} ${date.day() === 0 || date.day() === 6 ? "is-weekend" : ""} ${meetings.length ? "has-meeting" : "is-empty"} ${date.isBefore(dayjs(), "day") && !meetings.length ? "is-past-empty" : ""} ${date.isSame(selected, "day") ? "is-selected" : ""} ${today ? "is-today" : ""}`}
                  onClick={() => setSelected(date)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setSelected(date); } }}>
                  <div className="meeting-date-label"><span>{date.date() === 1 || key === calendarDays[0].format("YYYY-MM-DD") ? date.format("M月D日") : date.date()}</span>{today && <span className="meeting-today-label">今天</span>}</div>
                  <div className="mtg-cell">{meetings.map(({ meeting, session, sessionsUnavailable }) => {
                    const start = session ? session.start_time : sessionsUnavailable ? null : meeting.start_time;
                    const end = session ? session.end_time : sessionsUnavailable ? null : meeting.end_time;
                    const mode = session ? session.meeting_mode ?? meeting.meeting_mode : sessionsUnavailable ? null : meeting.meeting_mode;
                    const location = session ? placeText(session.city, session.venue) : sessionsUnavailable ? "场次详情暂不可用" : placeText(meeting.city, meeting.venue);
                    return <Tooltip key={`${meeting.id}-${session?.id ?? "project"}`} title={`${meeting.name} · ${formatTime(start, end)} · ${modeText(mode)} · ${location}（双击打开会务清单）`}>
                      <div className={`mtg-chip mtg-chip-${meeting.status}`} onClick={(event) => { event.stopPropagation(); setSelected(date); setDetail(meeting); }} onDoubleClick={(event) => { event.stopPropagation(); jumpToList(meeting.id); }}>
                        <div className="mtg-chip-title">{meeting.name}</div>
                        <div className="mtg-chip-time">{formatTime(start, end)}</div>
                        <div className="mtg-chip-mode">{modeText(mode)}</div><div className="mtg-chip-place">{location}</div>
                      </div>
                    </Tooltip>;
                  })}</div>
                </div>;
              })}
            </div>
          ))}</div>

        </Card>

        <div className="meeting-calendar-sidebar">
          <Card size="small" className="meeting-tasks-panel" title="需要处理的事项" extra={<Tag color={tasks.length ? "orange" : "default"}>{tasks.length} 项</Tag>} loading={tasksLoading}>
            <div className="meeting-tasks-hint">自动汇总会务任务及项目发票、收付款核对异常。</div>
            {tasksError ? <Alert type="error" showIcon message="事项加载失败" description={tasksError} /> : tasks.length === 0 ? (
              <div className="meeting-tasks-empty">暂无待处理事项</div>
            ) : (
              <div className="meeting-task-list">{tasks.map((task) => {
                const overdue = task.kind === "task" && !!task.due_on && dayjs(task.due_on).isBefore(dayjs(), "day");
                return <div className="meeting-task-row" key={`${task.kind}-${task.project.id}-${task.id}`}>
                  <div className="meeting-task-main">
                    <Tag color={task.kind === "finance" ? "volcano" : overdue ? "red" : "blue"}>{task.kind === "finance" ? "财务" : overdue ? "逾期" : "任务"}</Tag>
                    <strong>{task.title}</strong>
                    <div className="meeting-task-meta">{task.project.project_no} · {task.project.name}</div>
                    {task.detail && <div className="meeting-task-meta">{task.detail}</div>}
                    {task.kind === "task" && <div className="meeting-task-meta">{task.due_on ? `截止 ${task.due_on}` : "未设置期限"} · {task.assignee_name || "未指定负责人"}</div>}
                  </div>
                  <Button size="small" onClick={() => setDetail(task.project)}>查看项目</Button>
                </div>;
              })}</div>
            )}
          </Card>
        </div>
      </div>

      <Modal
        open={detail !== null}
        onCancel={() => { setDetail(null); setVersion((n) => n + 1); }}
        footer={null}
        width="min(1480px, 96vw)"
        style={{ top: 24 }}
        destroyOnClose
        styles={{ body: { maxHeight: "82vh", overflowY: "auto", paddingTop: 8 } }}
        title={
          detail ? (
            <Space wrap size={8}>
              <span>{`${detail.project_no} · ${detail.name}`}</span>
              <Tag color={STATUS[detail.status]?.color}>{STATUS[detail.status]?.label ?? detail.status}</Tag>
              <Tag>{TYPE[detail.project_type] ?? detail.project_type}</Tag>
              {detail.meeting_mode && <Tag>{MODE[detail.meeting_mode] ?? detail.meeting_mode}</Tag>}
              <Button
                size="small"
                type="link"
                onClick={() => {
                  const id = detail.id;
                  setDetail(null);
                  jumpToList(id);
                }}
              >
                在会务工作台全屏打开 →
              </Button>
            </Space>
          ) : ""
        }
      >
        {detail && (
          <ExhibitionWorkspace
            key={detail.id}
            currentUser={currentUser}
            hideTitle
            embedded
            initialProjectId={detail.id}
            onNavigate={(path) => {
              setDetail(null);
              navigate(path);
            }}
          />
        )}
      </Modal>
    </section>
  );
}
