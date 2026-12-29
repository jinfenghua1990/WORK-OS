import { useEffect, useState, type ReactNode } from "react";
import { Alert, Input, Modal, Select } from "antd";
import { apiFetch } from "../api/client";
import { l2Api, type AccountItem } from "../api/l2";

const bridgeBase = "/api/v1/business-bridge";

interface TargetOption {
  id: number;
  code: string;
  name: string;
  kind: string;
  meeting_address?: string;
}

export interface InvoiceClaimEditData {
  claimId: number;
  targetId?: number;
  accountId?: number;
  payerType?: string;
  payerUserId?: number;
  reimbursementIntent?: string;
}

export interface InvoiceClaimModalProps {
  open: boolean;
  entityId?: number;
  businessLineId?: number;
  businessCode?: "coffee" | "exhibition" | "alsvid";
  direction: "input" | "output";
  initialTargetId?: number;
  editingClaim?: InvoiceClaimEditData | null;
  allocationIds?: number[];
  selectedCount: number;
  selectedNetSum: number;
  onCancel: () => void;
  onSuccess: (message: string, targetId?: number) => void;
}

const errMsg = (e: unknown) => (e instanceof Error ? e.message : "请求失败");

/**
 * 共享「领取发票到项目」弹窗组件：
 * 支持从发票池首次领取，以及在会务「项目发票」中直接修改已有领取记录的会议、会计科目、付款/报销人及报销意向。
 */
export function InvoiceClaimModal({
  open,
  entityId,
  businessLineId,
  businessCode = "exhibition",
  direction,
  initialTargetId,
  editingClaim = null,
  allocationIds = [],
  selectedCount,
  selectedNetSum,
  onCancel,
  onSuccess,
}: InvoiceClaimModalProps) {
  const [targets, setTargets] = useState<TargetOption[]>([]);
  const [targetsLoading, setTargetsLoading] = useState(false);
  const [targetId, setTargetId] = useState<number>();
  const [accounts, setAccounts] = useState<AccountItem[]>([]);
  const [accountId, setAccountId] = useState<number>();
  const [accountsLoading, setAccountsLoading] = useState(false);
  const [accountsError, setAccountsError] = useState("");
  const [payerType, setPayerType] = useState<"company" | "employee">("company");
  const [payerUserId, setPayerUserId] = useState<number>();
  const [reimbursementIntent, setReimbursementIntent] = useState<"pending" | "self_paid">("pending");
  const [payers, setPayers] = useState<{ id: number; name: string }[]>([]);
  const [payersLoading, setPayersLoading] = useState(false);
  const [payersError, setPayersError] = useState("");
  const [claimReason, setClaimReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");

  useEffect(() => {
    if (!open) return;
    setFailure("");
    setClaimReason("");
    if (editingClaim) {
      setTargetId(editingClaim.targetId ?? initialTargetId);
      setAccountId(editingClaim.accountId);
      setPayerType(editingClaim.payerType === "employee" ? "employee" : "company");
      setPayerUserId(editingClaim.payerUserId);
      setReimbursementIntent(editingClaim.reimbursementIntent === "self_paid" ? "self_paid" : "pending");
    } else {
      setTargetId(initialTargetId);
      setAccountId(undefined);
      setPayerType("company");
      setPayerUserId(undefined);
      setReimbursementIntent("pending");
    }
  }, [open, editingClaim, initialTargetId]);

  useEffect(() => {
    if (!open || !entityId || !businessLineId) {
      setTargets([]);
      return;
    }
    let active = true;
    setTargetsLoading(true);
    apiFetch<TargetOption[]>(
      `${bridgeBase}/project/targets?entity_id=${entityId}&business_line_id=${businessLineId}`,
    )
      .then((rows) => {
        if (active) setTargets(rows);
      })
      .catch((e) => {
        if (active) setFailure(errMsg(e));
      })
      .finally(() => {
        if (active) setTargetsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, entityId, businessLineId]);

  useEffect(() => {
    if (!open || businessCode !== "exhibition") {
      setAccounts([]);
      setAccountsError("");
      return;
    }
    let active = true;
    setAccountsLoading(true);
    setAccountsError("");
    l2Api
      .accounts()
      .then((rows) => {
        if (active) {
          setAccounts(rows);
          if (editingClaim?.accountId) setAccountId(editingClaim.accountId);
        }
      })
      .catch((e) => {
        if (active) setAccountsError(errMsg(e));
      })
      .finally(() => {
        if (active) setAccountsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, businessCode, editingClaim]);

  useEffect(() => {
    setPayers([]);
    setPayersError("");
    if (!open || businessCode !== "exhibition" || direction !== "input" || !targetId || !entityId || !businessLineId) {
      setPayersLoading(false);
      return;
    }
    let active = true;
    setPayersLoading(true);
    apiFetch<{ id: number; name: string }[]>(
      `${bridgeBase}/project/targets/${targetId}/expense-payers?entity_id=${entityId}&business_line_id=${businessLineId}`,
    )
      .then((rows) => {
        if (active) setPayers(rows);
      })
      .catch((e) => {
        if (active) setPayersError(errMsg(e));
      })
      .finally(() => {
        if (active) setPayersLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, businessCode, direction, targetId, entityId, businessLineId]);

  useEffect(() => {
    if (!open || payerType !== "employee" || payerUserId || payersLoading || payers.length === 0) return;
    if (payers.length === 1) setPayerUserId(payers[0].id);
  }, [open, payerType, payerUserId, payers, payersLoading]);

  const meetings = targets.filter((t) => (businessCode === "exhibition" ? t.kind === "meeting" : t.kind !== "contract"));
  const meetingLabel = (t: TargetOption) =>
    [t.code, t.name, t.meeting_address ? `地点：${t.meeting_address}` : ""].filter(Boolean).join(" · ");
  const renderMeetingOption = (option: { value?: unknown; label?: ReactNode }) => {
    const target = meetings.find((t) => t.id === Number(option.value));
    if (!target) return option.label;
    return (
      <div style={{ lineHeight: 1.5, padding: "2px 0" }}>
        <div>
          {target.code} · {target.name}
        </div>
        <div style={{ fontSize: 12, color: "#718096", whiteSpace: "normal" }}>
          地点：{target.meeting_address || "暂无地点"}
        </div>
      </div>
    );
  };

  const accountOptions = accounts
    .filter(
      (a) =>
        a.is_active &&
        (direction === "input" ? ["cost", "expense"].includes(a.category) : a.category === "revenue") &&
        !accounts.some((child) => child.parent_code === a.code),
    )
    .map((a) => ({ value: a.id, label: `${a.code} · ${a.name}` }));

  const payerChoice = payerType === "employee" && payerUserId ? `employee:${payerUserId}` : "company";
  const payerOptions = [
    { value: "company", label: "公司付款（无需个人报销）" },
    ...payers.map((p) => ({ value: `employee:${p.id}`, label: p.name })),
  ];

  async function submit() {
    if (!targetId) {
      setFailure("请先选择要领取到的会议");
      return;
    }
    if (!editingClaim && !allocationIds.length) {
      setFailure("请先勾选待领取发票");
      return;
    }
    if (businessCode !== "exhibition" && !claimReason.trim()) {
      setFailure("请填写领取原因");
      return;
    }
    if (businessCode === "exhibition" && !accountId) {
      setFailure("请选择标准会计科目");
      return;
    }
    if (businessCode === "exhibition" && direction === "input" && payerType === "employee" && !payerUserId) {
      setFailure("请选择报销人");
      return;
    }
    setBusy(true);
    setFailure("");
    try {
      if (editingClaim?.claimId) {
        await apiFetch(`${bridgeBase}/project/claims/${editingClaim.claimId}/target`, {
          method: "POST",
          body: JSON.stringify({
            target_id: targetId,
            account_id: accountId,
            payer_type: direction === "input" ? payerType : "company",
            payer_user_id: direction === "input" && payerType === "employee" ? payerUserId : null,
            reimbursement_intent: direction === "input" && payerType === "employee" ? reimbursementIntent : "none",
            reason: "从领取窗口保存修改",
          }),
        });
        onSuccess("已保存发票领取信息修改。", targetId);
        return;
      }
      const result = await apiFetch<{ claimed: number; skipped: number; claimed_net: string; claimed_tax: string }>(
        `${bridgeBase}${businessCode === "exhibition" ? "/project/contract-claims" : "/project/claims"}`,
        {
          method: "POST",
          body: JSON.stringify({
            entity_id: entityId,
            business_line_id: businessLineId,
            target_id: targetId,
            allocation_ids: allocationIds,
            ...(businessCode === "exhibition"
              ? {
                  account_id: accountId,
                  ...(direction === "input"
                    ? {
                        payer_type: payerType,
                        payer_user_id: payerType === "employee" ? payerUserId : null,
                        reimbursement_intent: payerType === "employee" ? reimbursementIntent : "none",
                      }
                    : {}),
                }
              : { reason: claimReason.trim() }),
          }),
        },
      );
      const target = meetings.find((t) => t.id === targetId);
      const msg =
        `已领取 ${result.claimed} 张到 ${target?.code ?? ""} ${target?.name ?? ""}，未税 ${result.claimed_net} / 税额 ${result.claimed_tax}` +
        (result.skipped ? `，${result.skipped} 张此前已在本会议` : "");
      onSuccess(msg, targetId);
    } catch (e) {
      setFailure(errMsg(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      title={editingClaim ? "修改领取发票到项目" : "领取发票到项目"}
      onCancel={() => {
        if (!busy) onCancel();
      }}
      onOk={() => void submit()}
      okText={editingClaim ? "确认保存" : "确认领取"}
      cancelText="取消"
      confirmLoading={busy}
      okButtonProps={{
        disabled:
          !targetId ||
          (businessCode === "exhibition"
            ? !accountId || (direction === "input" && payerType === "employee" && !payerUserId)
            : !claimReason.trim()),
      }}
      destroyOnClose
    >
      {failure && <Alert type="error" showIcon message={failure} style={{ marginBottom: 10 }} />}
      <Select
        showSearch
        optionFilterProp="label"
        optionRender={renderMeetingOption}
        loading={targetsLoading}
        style={{ width: "100%", marginBottom: 10 }}
        placeholder="选择会议 / 项目"
        value={targetId}
        onChange={(v) => {
          setTargetId(v);
          if (payerType === "employee") setPayerUserId(undefined);
        }}
        options={meetings.map((t) => ({ value: t.id, label: meetingLabel(t) }))}
        notFoundContent={
          targetsLoading ? (
            "加载中..."
          ) : businessCode === "exhibition" && meetings.length === 0 ? (
            <span>
              暂无会议项目，请先前往会务项目新建 <a href="/projects/exhibitions">去新建会议</a>
            </span>
          ) : (
            "暂无匹配的会议 / 项目"
          )
        }
      />
      {businessCode === "exhibition" && (
        <>
          <Select
            showSearch
            optionFilterProp="label"
            style={{ width: "100%", marginBottom: 10 }}
            placeholder={direction === "input" ? "选择项目成本或费用科目" : "选择收入科目"}
            value={accountId}
            onChange={setAccountId}
            loading={accountsLoading}
            disabled={!targetId || accountsLoading}
            options={accountOptions}
            notFoundContent={accountsError ? "科目加载失败" : "该类别暂无可记账末级科目"}
          />
          {direction === "input" && (
            <>
              <Select
                showSearch
                optionFilterProp="label"
                style={{ width: "100%", marginBottom: 10 }}
                value={payerChoice}
                onChange={(v) => {
                  if (v === "company") {
                    setPayerType("company");
                    setPayerUserId(undefined);
                  } else {
                    setPayerType("employee");
                    setPayerUserId(Number(v.split(":")[1]));
                  }
                }}
                loading={payersLoading}
                disabled={!targetId || payersLoading}
                options={payerOptions}
                placeholder="付款 / 报销人"
                notFoundContent={payersLoading ? "人员加载中" : payersError ? "人员加载失败" : "没有可选具名账号"}
              />
              {payersError && (
                <Alert type="error" showIcon message="付款 / 报销人加载失败" description={payersError} style={{ marginBottom: 10 }} />
              )}
              {payerType === "employee" && (
                <Select
                  style={{ width: "100%", marginBottom: 10 }}
                  value={reimbursementIntent}
                  onChange={setReimbursementIntent}
                  options={[
                    { value: "pending", label: "待报销" },
                    { value: "self_paid", label: "个人承担，不申请报销" },
                  ]}
                />
              )}
            </>
          )}
          {accountsError && (
            <Alert type="error" showIcon message="标准会计科目加载失败" description={accountsError} style={{ marginBottom: 10 }} />
          )}
        </>
      )}
      <div style={{ marginBottom: 10 }}>
        已选 <b>{selectedCount}</b> 张，未税合计 <b>{selectedNetSum.toFixed(2)}</b>
      </div>
      {businessCode !== "exhibition" && (
        <Input.TextArea placeholder="领取原因" value={claimReason} onChange={(e) => setClaimReason(e.target.value)} />
      )}
    </Modal>
  );
}
