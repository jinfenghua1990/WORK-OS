import {SplitDetailLayout} from "../../shared/components/SplitDetailLayout";
import {JournalVoucherPreviewModal} from "../treasury/JournalVoucherPreviewModal";
import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Col, Drawer, Row, Select, Space, Statistic, Table, Tabs, Tag, Typography } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";
import { downloadCsv } from "../../shared/utils/csv";

type PayrollMonthlyRow = {
  period_ym: string;
  salary_accrued: string;
  salary_paid: string;
  social_unit_accrued: string;
  social_personal_deducted: string;
  social_paid_total: string;
  union_fee_accrued: string;
  net_salary_est: string;
  total_company_cost: string;
  voucher_count: number;
};

type PayrollVoucherLine = {
  code: string;
  account_name: string;
  debit: string;
  credit: string;
  memo: string;
};

type PayrollVoucher = {
  entry_id: number;
  period_ym: string;
  entry_date: string;
  entry_no: string;
  status: string;
  description: string;
  lines: PayrollVoucherLine[];
};

type PayrollOverviewPayload = {
  entity_id: number;
  summary: {
    latest_period: string | null;
    latest_salary_accrued: string;
    latest_social_unit: string;
    latest_social_personal: string;
    latest_net_salary: string;
    balance_2211001: string;
    balance_2211002: string;
    balance_1221005: string;
    missing_open_periods: string[];
    total_months: number;
  };
  monthly: PayrollMonthlyRow[];
  vouchers: PayrollVoucher[];
};

type AssetAcquisitionRow = {
  entry_id: number;
  period_ym: string;
  entry_date: string;
  entry_no: string;
  status: string;
  account_code: string;
  account_name: string;
  amount: string;
  description: string;
};

type AssetMonthlyRow = {
  period_ym: string;
  asset_addition: string;
  depr_charge: string;
};

type FixedAssetsOverviewPayload = {
  history?: {period:string;cost:string;depreciation:string;net:string;
    lines:{id:number;n:number;period_ym:string;voucher_no:string;code:string;memo:string;debit:string;credit:string}[]} | null;
  entity_id: number;
  summary: {
    original_cost_1601: string;
    accum_depreciation_1602: string;
    net_book_value: string;
    latest_depr_period: string | null;
    latest_monthly_depr: string;
    acquisition_count: number;
    missing_open_periods: string[];
  };
  acquisitions: AssetAcquisitionRow[];
  monthly: AssetMonthlyRow[];
  vouchers: {entry_id:number;period_ym:string;entry_no:string;entry_date:string;status:string;description:string}[];
};

function useActiveEntities() {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  useEffect(() => {
    let active = true;
    l1Api
      .entities()
      .then((rows) => {
        if (!active) return;
        const activeRows = rows.filter((e) => e.is_active);
        setEntities(activeRows);
        setEntityId((prev) => prev ?? activeRows[0]?.id);
      })
      .catch(() => {
        if (active) setEntities([]);
      });
    return () => {
      active = false;
    };
  }, []);
  return { entities, entityId, setEntityId };
}

export function PayrollOverviewPage({ onNavigate }: { onNavigate?: (path: string) => void }) {
  const { entities, entityId, setEntityId } = useActiveEntities();
  const [data, setData] = useState<PayrollOverviewPayload>();
  const [selectedPeriod, setSelectedPeriod] = useState<string>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();

  const load = useCallback(async (eid?: number) => {
    const target = eid ?? entityId;
    if (!target) return;
    setLoading(true);
    setError(undefined);
    try {
      const res = await apiFetch<PayrollOverviewPayload>(`/api/v1/ledger/payroll-overview?entity_id=${target}`);
      setData(res);
      setSelectedPeriod(prev => prev && res.monthly.some(row => row.period_ym === prev) ? prev : res.monthly[0]?.period_ym);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载薪酬与社保总账数据失败");
    } finally {
      setLoading(false);
    }
  }, [entityId]);

  useEffect(() => {
    if (entityId) void load(entityId);
  }, [entityId, load]);

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card size="small">
        <Space wrap style={{ width: "100%", justifyContent: "space-between" }}>
          <Space wrap>
            <Typography.Title level={4} style={{ margin: 0 }}>薪酬与五险一金</Typography.Title>
            <Tag color="success">已接通正式总账</Tag>
            <Select
              value={entityId}
              placeholder="选择经营主体"
              style={{ minWidth: 220 }}
              options={entities.map((e) => ({ value: e.id, label: e.name }))}
              onChange={(value) => { setSelectedPeriod(undefined); setData(undefined); setEntityId(value); }}
            />
            <Button loading={loading} onClick={() => load()}>刷新</Button>
            <Button
              disabled={!data || data.monthly.length === 0}
              onClick={() => {
                if (!data) return;
                const entName = entities.find((e) => e.id === entityId)?.name ?? "当前主体";
                downloadCsv(
                  `薪酬与五险一金-${entName}.csv`,
                  ["期间", "计提工资(5602001)", "发放工资(2211001借)", "社保单位(5602020)", "社保个人代扣(1221005)", "社保缴纳合计", "工会经费", "估算实发", "企业用工成本", "凭证数"],
                  data.monthly.map((m) => [
                    m.period_ym,
                    m.salary_accrued,
                    m.salary_paid,
                    m.social_unit_accrued,
                    m.social_personal_deducted,
                    m.social_paid_total,
                    m.union_fee_accrued,
                    m.net_salary_est,
                    m.total_company_cost,
                    m.voucher_count,
                  ]),
                );
              }}
            >
              导出 CSV ({data?.monthly.length ?? 0})
            </Button>
          </Space>
          <Space wrap>
            <Button type="primary" onClick={() => onNavigate?.("/yct/accounting?tab=monthly-bookkeep")}>
              去智能做账核对计提
            </Button>
            <Button onClick={() => onNavigate?.("/yct/accounting?tab=journals&entry=create")}>
              手工新增工资/社保凭证
            </Button>
            <Button onClick={() => onNavigate?.("/treasury/bank")}>
              核对银行社保扣款
            </Button>
          </Space>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          {data.summary.missing_open_periods.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message={`以下未结期间尚未计提工资：${data.summary.missing_open_periods.join("、")}`}
              description="每月可根据上期正式总账模板核对当月工资表和社保基数变化后，在“待处理与智能做账”或“新增凭证”中补录。"
            />
          )}

          <Row gutter={[12, 12]}>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title={`最近计提工资（${data.summary.latest_period ?? "—"}）`} value={data.summary.latest_salary_accrued} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>估算实发 ¥{data.summary.latest_net_salary}</Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title="最近社保（单位承担）" value={data.summary.latest_social_unit} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>个人代扣 ¥{data.summary.latest_social_personal}</Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title="应付职工薪酬余额 (2211001)" value={data.summary.balance_2211001} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>应付社保 (2211002)：¥{data.summary.balance_2211002}</Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title="代扣个人社保往来 (1221005)" value={data.summary.balance_1221005} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>已归档 {data.summary.total_months} 个期间</Typography.Text>
              </Card>
            </Col>
          </Row>

          <div className="payroll-split">
            <Card size="small" title={`月度薪酬社保台账（${data.monthly.length}）`} extra={<Typography.Text type="secondary">点击月份查看对应凭证</Typography.Text>}>
                  <Table<PayrollMonthlyRow>
                    size="small"
                    rowKey="period_ym"
                    loading={loading}
                    pagination={false}
                    dataSource={data.monthly}
                    onRow={(row) => ({ onClick: () => setSelectedPeriod(row.period_ym), style: { cursor: "pointer" } })}
                    rowClassName={(row) => row.period_ym === selectedPeriod ? "payroll-selected-row" : ""}
                    columns={[
                      { title: "期间", dataIndex: "period_ym", width: 96 },
                      { title: "计提工资 (5602001)", dataIndex: "salary_accrued", align: "right", render: (v: string) => `¥${v}` },
                      { title: "发放工资 (2211001借)", dataIndex: "salary_paid", align: "right", render: (v: string) => `¥${v}` },
                      { title: "社保-单位 (5602020)", dataIndex: "social_unit_accrued", align: "right", render: (v: string) => `¥${v}` },
                      { title: "社保-个人代扣 (1221005)", dataIndex: "social_personal_deducted", align: "right", render: (v: string) => `¥${v}` },
                      { title: "社保缴纳合计", dataIndex: "social_paid_total", align: "right", render: (v: string) => `¥${v}` },
                      { title: "企业用工成本", dataIndex: "total_company_cost", align: "right", render: (v: string) => <strong>¥{v}</strong> },
                      { title: "凭证数", dataIndex: "voucher_count", width: 76, align: "center" },
                    ]}
                  />
            </Card>
            <Card size="small" title={selectedPeriod ? `${selectedPeriod} 相关凭证与分录明细` : "全部相关凭证与分录明细"}
              extra={selectedPeriod && <Button size="small" onClick={() => setSelectedPeriod(undefined)}>查看全部凭证（{data.vouchers.length}）</Button>}>
                  <Table<PayrollVoucher>
                    size="small"
                    rowKey="entry_id"
                    loading={loading}
                    pagination={false}
                    dataSource={selectedPeriod ? data.vouchers.filter(v => v.period_ym === selectedPeriod) : data.vouchers}
                    columns={[
                      { title: "期间", dataIndex: "period_ym", width: 88 },
                      { title: "凭证号", dataIndex: "entry_no", width: 136 },
                      {
                        title: "状态",
                        dataIndex: "status",
                        width: 78,
                        render: (s: string) => <Tag color={s === "posted" ? "success" : "warning"}>{s === "posted" ? "已过账" : "草稿"}</Tag>,
                      },
                      { title: "摘要", dataIndex: "description", width: 250 },
                      {
                        title: "分录明细",
                        render: (_: unknown, r: PayrollVoucher) => (
                          <Space size={[4, 4]} wrap>
                            {r.lines.map((ln, idx) => (
                              <Tag key={idx}>
                                {ln.code} {ln.account_name} {Number(ln.debit) > 0 ? `借${ln.debit}` : `贷${ln.credit}`}
                              </Tag>
                            ))}
                          </Space>
                        ),
                      },
                    ]}
                  />
            </Card>
          </div>
        </>
      )}
    </Space>
  );
}

export function FixedAssetsOverviewPage({onNavigate}: {onNavigate?: (path:string)=>void}) {
  const {entities,entityId,setEntityId}=useActiveEntities();
  const [data,setData]=useState<FixedAssetsOverviewPayload>();
  const [showHistory,setShowHistory]=useState(false);
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState("");
  const [entry,setEntry]=useState<{id:number;period:string;no:string}>();
  const [period,setPeriod]=useState<string>();
  const [tab,setTab]=useState("monthly");
  const [revision,setRevision]=useState(0);
  useEffect(()=>{
    if(!entityId)return;
    let active=true;
    setLoading(true);setError("");setData(undefined);setEntry(undefined);setPeriod(undefined);
    apiFetch<FixedAssetsOverviewPayload>("/api/v1/ledger/fixed-assets-overview?entity_id="+entityId)
      .then(d=>{if(active)setData(d)}).catch(e=>{if(active)setError(e instanceof Error?e.message:"读取失败")})
      .finally(()=>{if(active)setLoading(false)});
    return ()=>{active=false};
  },[entityId,revision]);
  const pick=(id:number,p:string,no:string)=>setEntry({id,period:p,no});
  return <Space direction="vertical" size="middle" style={{display:"flex"}}>
    <Card size="small"><Space wrap style={{width:"100%",justifyContent:"space-between"}}>
      <Space wrap><Typography.Title level={4} style={{margin:0}}>固定资产与折旧</Typography.Title>
        <Tag color="blue">WORK-OS 总账</Tag>
        {data?.history && <>
          <Button onClick={()=>setShowHistory(true)}>柠檬云历史 · {data.history.period} 净值 ¥{data.history.net}</Button>
          <Drawer title="柠檬云 · 固定资产与折旧" width="min(900px, 95vw)" open={showHistory} onClose={()=>setShowHistory(false)}>
            <Typography.Paragraph>{data.history.period} 期末余额，仅供核对，不计入 WORK-OS 总账。以下为凭证分录，未包含逐项资产卡片。</Typography.Paragraph>
            <Row gutter={16}>{[["原值",data.history.cost],["累计折旧",data.history.depreciation],["净值",data.history.net]].map(([title,value])=>
              <Col span={8} key={title}><Statistic title={title} value={value} precision={2} prefix="¥"/></Col>)}</Row>
            <Table style={{marginTop:20}} size="small" dataSource={data.history.lines} rowKey={r=>r.id+"-"+r.n}
              pagination={{pageSize:15,showSizeChanger:false}} scroll={{x:720}} columns={[
                {title:"期间",dataIndex:"period_ym",width:90},{title:"凭证号",dataIndex:"voucher_no"},
                {title:"科目",dataIndex:"code"},{title:"摘要",dataIndex:"memo"},
                {title:"借方",dataIndex:"debit",align:"right"},{title:"贷方",dataIndex:"credit",align:"right"}
              ]}/>
          </Drawer>
        </>}
        <Select value={entityId} style={{minWidth:220}} options={entities.map(e=>({value:e.id,label:e.name}))} onChange={setEntityId}/>
        <Button loading={loading} onClick={()=>setRevision(n=>n+1)}>刷新</Button>
        <Button
          disabled={!data || data.monthly.length === 0}
          onClick={() => {
            if (!data) return;
            const entName = entities.find((e) => e.id === entityId)?.name ?? "当前主体";
            downloadCsv(
              `固定资产与折旧月度变动-${entName}.csv`,
              ["期间", "原值净变动(1601)", "折旧净变动(1602)"],
              data.monthly.map((m) => [m.period_ym, m.asset_addition, m.depr_charge]),
            );
          }}
        >
          导出月度 CSV ({data?.monthly.length ?? 0})
        </Button>
      </Space>
      <Space wrap><Button onClick={()=>onNavigate?.("/yct/accounting?tab=monthly-bookkeep")}>智能做账</Button>
        <Button onClick={()=>onNavigate?.("/treasury/invoices-in")}>核对设备发票</Button>
        <Button onClick={()=>onNavigate?.("/yct/accounting?tab=journals&entry=create")}>新增凭证</Button></Space>
    </Space></Card>
    {error&&<Alert type="error" showIcon message={error}/>}
    {data&&!Array.isArray(data.vouchers)&&<Alert type="warning" showIcon message="资产统计服务版本尚未更新，请更新后端后刷新。"/>}
    {data&&Array.isArray(data.vouchers)&&<>
      <Row gutter={[12,12]}>
        {[
          ["固定资产原值",data.summary.original_cost_1601,"1601 余额"],
          ["累计折旧",data.summary.accum_depreciation_1602,"1602 余额"],
          ["账面净值",data.summary.net_book_value,"原值减累计折旧"],
          ["最近折旧净变动",data.summary.latest_monthly_depr,data.summary.latest_depr_period??"暂无记录"]
        ].map(([label,value,note])=><Col key={label} xs={12} md={6}><Card size="small">
          <Statistic title={label} value={value} prefix="¥"/><Typography.Text type="secondary">{note}</Typography.Text>
        </Card></Col>)}
      </Row>
      <Alert type="info" showIcon message="本页依据已过账及冲销分录计算。资产卡片的启用日期、使用年限和残值需另行核实。"/>
      {!!data.summary.missing_open_periods.length&&<Alert type="warning" showIcon
        message={"以下未结期间未见折旧净变动，需核对："+data.summary.missing_open_periods.join("、")}
        description="是否需要计提以资产启用、处置及折旧政策为准。"/>}
      <SplitDetailLayout open alwaysFixed onClose={()=>setEntry(undefined)}
        title={entry?"凭证明细 · "+entry.no:"凭证明细"}
        detail={entry&&entityId?<JournalVoucherPreviewModal embedded entryId={entry.id} entityId={entityId} period={entry.period}/>:<Typography.Text type="secondary">选择凭证号查看分录。</Typography.Text>}>
        {({bottomHeight})=><Tabs activeKey={tab} onChange={setTab} items={[
          {key:"monthly",label:"月度变动",children:<Table size="small" rowKey="period_ym" dataSource={data.monthly} pagination={false}
            scroll={{y:Math.max(130,window.innerHeight-bottomHeight-420)}} onRow={r=>({onClick:()=>{setPeriod(r.period_ym);setTab("vouchers")},style:{cursor:"pointer"}})}
            columns={[{title:"期间",dataIndex:"period_ym"},{title:"原值净变动",dataIndex:"asset_addition",align:"right"},
              {title:"折旧净变动",dataIndex:"depr_charge",align:"right"},{title:"查看",render:(_,r)=><Button type="link" onClick={()=>{setPeriod(r.period_ym);setTab("vouchers")}}>期间凭证</Button>}]}/>},
          {key:"assets",label:"资产增加记录",children:<Table<AssetAcquisitionRow> size="small" rowKey={(_,i)=>String(i)} dataSource={data.acquisitions} pagination={{pageSize:15}}
            columns={[{title:"期间",dataIndex:"period_ym"},{title:"凭证",render:(_,r)=><Button type="link" onClick={()=>pick(r.entry_id,r.period_ym,r.entry_no)}>{r.entry_no}</Button>},
              {title:"科目",dataIndex:"account_name"},{title:"借方金额",dataIndex:"amount",align:"right"},{title:"摘要",dataIndex:"description"}]}/>},
          {key:"vouchers",label:"关联凭证",children:<><Select allowClear placeholder="全部期间" value={period} onChange={setPeriod}
            options={data.monthly.map(r=>({value:r.period_ym,label:r.period_ym}))} style={{minWidth:150,marginBottom:8}}/>
            <Table size="small" rowKey="entry_id" dataSource={data.vouchers.filter(r=>!period||r.period_ym===period)} pagination={{pageSize:15}}
              onRow={r=>({onClick:()=>pick(r.entry_id,r.period_ym,r.entry_no),style:{cursor:"pointer"}})}
              columns={[{title:"期间",dataIndex:"period_ym"},{title:"凭证号",render:(_,r)=><Button type="link" onClick={()=>pick(r.entry_id,r.period_ym,r.entry_no)}>{r.entry_no}</Button>},
                {title:"状态",render:(_,r)=>r.status==="reversed"?"已冲销":"已过账"},{title:"摘要",dataIndex:"description"}]}/></> }
        ]}/>}
      </SplitDetailLayout>
    </>}
  </Space>;
}
