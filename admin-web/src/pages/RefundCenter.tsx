// 退款中心（第两百一十三批：709 行 → 红线内，纯结构拆分，零行为变更）
//
// 本页只保留"资金动作与状态"：三个台账取数/分页/失败态、徽标计数、审核与执行两个写路径。
// 表格在 `refund/{Refunds,Withdrawals,Transfers}Tab.tsx`，三个弹窗在
// `refund/{Review,LinkSettle,Execute}Modal.tsx`，状态文案在 `refund/meta.ts`。
// 退款中心（WM10：订单/押金退款 + 退会 + 转让，超管逐单审核）
import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { App as AntdApp, Card, Input, Modal, Typography } from "antd";
import PageTabs from "../components/PageTabs";

import {
  apiListRefunds,
  apiListTransfers,
  apiListWithdrawals,
  apiRefundCenterCounts,
  type RefundCenterCounts,
  apiReviewRefund,
  apiReviewTransfer,
  apiReviewWithdrawal,
  apiAbandonRefund,
  apiExecuteRefund,
  apiQueryRefundGateway,
  apiSettlePreview,
  type SettlePreview,
  type RefundRequestItem,
  type TransferItem,
  type WithdrawalItem,
} from "../api/refunds";
import { hasPermission, useAuth } from "../auth";
import { isCurrentSeqAndTarget } from "../utils/requestRace";
import PaintEmpty from "../components/PaintEmpty";
import PageHead from "../components/PageHead";
import { usePaintPagination } from "../hooks/usePaintPagination";
import { TODO_REFRESH_EVENT } from "../hooks/useTodoCounts";
import { ExecuteModal, type ExecTarget } from "./refund/ExecuteModal";
import { LinkSettleModal } from "./refund/LinkSettleModal";
import { KIND_LABEL, type ReviewRequest } from "./refund/meta";
import { RefundsTab } from "./refund/RefundsTab";
import { ReviewModal } from "./refund/ReviewModal";
import { TransfersTab } from "./refund/TransfersTab";
import { WithdrawalsTab } from "./refund/WithdrawalsTab";

export default function RefundCenter() {
  const { message, modal } = AntdApp.useApp();
  // R3（#5）403 风暴根治：退款中心=资金审核域（audit.view 超管专属）——
  // 无权限直接渲染提示页且不发任何请求（从源头杜绝直输 URL 的 6 连 toast）
  const { permissions } = useAuth();
  const isSuper = hasPermission(permissions, "audit.view");
  // WM13 跳转最后一公里（只读解析）：?tab=refunds|withdrawals|transfers（pending 兼容映射 refunds）
  // + ?highlight={id} 行高亮 3 秒——从通知跳过来直接看到那一单
  const [searchParams] = useSearchParams();
  const urlTab = searchParams.get("tab");
  const [activeTab, setActiveTab] = useState<string>(
    urlTab === "withdrawals" ? "withdrawals" : urlTab === "transfers" ? "transfers" : "refunds",
  );
  const [highlightId, setHighlightId] = useState<number | null>(
    searchParams.get("highlight") ? Number(searchParams.get("highlight")) : null,
  );

  const [refunds, setRefunds] = useState<RefundRequestItem[]>([]);
  const [withdrawals, setWithdrawals] = useState<WithdrawalItem[]>([]);
  const [transfers, setTransfers] = useState<TransferItem[]>([]);
  // P2-44：三个台账的后端硬上限（200）——已达上限时列表底部提示"可能还有更多"，
  // 否则 200 条看起来就是全部，**待审单会被漏看**（资金域，最高危）。
  const [refundLimit, setRefundLimit] = useState<number | null>(null);
  const [withdrawalLimit, setWithdrawalLimit] = useState<number | null>(null);
  const [transferLimit, setTransferLimit] = useState<number | null>(null);
  // P1-7：服务端分页——总数来自 `X-Total-Count`（当前筛选下的**全部**行数，
  // 不再是"本页行数"）；徽标来自后端 counts 端点（分页后不能再用本页行数算，那是"假 0"）。
  const [refundTotal, setRefundTotal] = useState<number | null>(null);
  const [withdrawalTotal, setWithdrawalTotal] = useState<number | null>(null);
  const [transferTotal, setTransferTotal] = useState<number | null>(null);
  const [counts, setCounts] = useState<RefundCenterCounts | null>(null);
  // P2-57（第八轮）：**列表取数失败不许渲染成空表**——徽标说"待审 N"、表格却空着，
  // 运营会以为"没单可审"（假 0 变体）。三个台账各自记失败原因，表格区如实提示 + 重试。
  const [listErrors, setListErrors] = useState<{ refund: string; withdrawal: string; transfer: string }>({
    refund: "",
    withdrawal: "",
    transfer: "",
  });
  // B8（2026-10-28）：三张资金台账补 loading——原先加载中会先闪一帧"空表"，
  // 与"确实没有待审"混淆（emptyText 失败态已修，但加载态仍缺）。
  const [loading, setLoading] = useState(false);
  // R5（#3）时序加固：3 秒清除窗口从列表数据到达起算——原实现挂载即起算，
  // 接口返回前窗口已烧掉，行渲染时 highlightId 已被清（高亮不出现真凶嫌疑）
  const [hlArmed, setHlArmed] = useState(false);
  useEffect(() => {
    if (!hlArmed && (refunds.length || withdrawals.length || transfers.length)) setHlArmed(true);
  }, [refunds, withdrawals, transfers, hlArmed]);
  useEffect(() => {
    if (highlightId === null || !hlArmed) return;
    const t = setTimeout(() => setHighlightId(null), 3000);
    return () => clearTimeout(t);
  }, [highlightId, hlArmed]);
  const [remark, setRemark] = useState("");
  const [remarkTarget, setRemarkTarget] = useState<ReviewRequest | null>(null);
  const settleSeqRef = useRef(0);
  // 批 290A（P0-08 / S604）：联动退会详情独立序号 + 当前目标引用，A 的迟到响应不得落到 B
  const linkSettleSeqRef = useRef(0);
  const linkTargetRef = useRef<WithdrawalItem | null>(null);
  const [settlePreview, setSettlePreview] = useState<SettlePreview | null>(null);
  const [settlePreviewError, setSettlePreviewError] = useState(false);
  // R4（#2）：联动退会单超管"查看详情"——settle-preview 只读复用（X2 数据源）
  const [linkTarget, setLinkTarget] = useState<WithdrawalItem | null>(null);
  const [linkSettle, setLinkSettle] = useState<SettlePreview | null>(null);
  const [linkSettleErr, setLinkSettleErr] = useState(false);
  const [execTarget, setExecTarget] = useState<ExecTarget | null>(null);
  const [queryingId, setQueryingId] = useState<number | null>(null);
  const [execSuccess, setExecSuccess] = useState(true);
  const [execRemark, setExecRemark] = useState("");
  const [execManualOverride, setExecManualOverride] = useState(false);
  // X-04（2026-12-10）：废弃执行失败的押金退款单——失败单原先只有"重试"一条路
  const [abandonTarget, setAbandonTarget] = useState<RefundRequestItem | null>(null);
  const [abandonReason, setAbandonReason] = useState("");
  const [abandonBusy, setAbandonBusy] = useState(false);
  const refundPg = usePaintPagination();
  const withdrawalPg = usePaintPagination();
  const transferPg = usePaintPagination();

  const load = useCallback(() => {
    // P1-7：三个台账都走**服务端分页**（页码/页大小来自各自的 PaintPagination 状态），
    // 总数取响应头 X-Total-Count；P2-44 的上限元信息（X-List-Limit）一并存下来给提示条。
    setLoading(true);
    const p1 = apiListRefunds(undefined, refundPg.page, refundPg.pageSize)
      .then((r) => {
        setRefunds(r.items);
        setRefundLimit(r.limit);
        setRefundTotal(r.total);
        setListErrors((s) => ({ ...s, refund: "" }));
      })
      .catch((e: Error) => {
        message.error(e.message);
        setRefunds([]);
        setListErrors((s) => ({ ...s, refund: e.message }));
      });
    // F-H4/T26：资金域列表 fetch 失败必须报错——静默置空=管理员误判无待审（最高危）
    const p2 = apiListWithdrawals(undefined, withdrawalPg.page, withdrawalPg.pageSize)
      .then((r) => {
        setWithdrawals(r.items);
        setWithdrawalLimit(r.limit);
        setWithdrawalTotal(r.total);
        setListErrors((s) => ({ ...s, withdrawal: "" }));
      })
      .catch((e: Error) => {
        message.error(e.message);
        setWithdrawals([]);
        setListErrors((s) => ({ ...s, withdrawal: e.message }));
      });
    const p3 = apiListTransfers(undefined, transferPg.page, transferPg.pageSize)
      .then((r) => {
        setTransfers(r.items);
        setTransferLimit(r.limit);
        setTransferTotal(r.total);
        setListErrors((s) => ({ ...s, transfer: "" }));
      })
      .catch((e: Error) => {
        message.error(e.message);
        setTransfers([]);
        setListErrors((s) => ({ ...s, transfer: e.message }));
      });
    Promise.allSettled([p1, p2, p3]).finally(() => setLoading(false));
    // P1-7：徽标计数来自后端（分页后本页行数算不出"待审 N"，那会变成"假 0"）
    apiRefundCenterCounts()
      .then(setCounts)
      // counts=null = 未知（界面显示「—」），不是假 0；失败留一条 warn 便于排查
      .catch((e) => {
        console.warn("退款中心计数加载失败", e);
        setCounts(null);
      });
  }, [
    message,
    refundPg.page,
    refundPg.pageSize,
    withdrawalPg.page,
    withdrawalPg.pageSize,
    transferPg.page,
    transferPg.pageSize,
  ]);

  useEffect(() => {
    if (!isSuper) return; // R3：无权限不发请求
    load();
  }, [load, isSuper]);

  const askReview = (kind: "refund" | "withdrawal" | "transfer", id: number, approve: boolean, title: string, content: string) => {
    setRemark("");
    setRemarkTarget({ kind, id, approve, title, content });
    // P1-06（2026-12-09 专家审计）：预览请求必须绑定**本次目标**。A/B 逆序返回时，
    // 旧响应会把 A 的结算金额显示在 B 的审核弹窗里（看 A 的金额批 B 的退会）。
    const seq = ++settleSeqRef.current;
    // X2：退会审核明批——弹窗打开即拉预估结算（失败降级不阻断审核）
    if (kind === "withdrawal") {
      setSettlePreview(null);
      setSettlePreviewError(false);
      apiSettlePreview(id)
        .then((data) => {
          if (seq === settleSeqRef.current) setSettlePreview(data);
        })
        .catch(() => {
          if (seq === settleSeqRef.current) setSettlePreviewError(true);
        });
    }
  };

  const doReview = async () => {
    if (!remarkTarget) return;
    const { kind, id, approve } = remarkTarget;
    if (!approve && !remark.trim()) {
      message.warning("拒绝必须填写原因（家长可见）");
      return;
    }
    try {
      if (kind === "refund") await apiReviewRefund(id, approve, remark);
      if (kind === "withdrawal") await apiReviewWithdrawal(id, approve, remark);
      if (kind === "transfer") await apiReviewTransfer(id, approve, remark);
      message.success("已处理");
      // WM13 L3：审核完成主动刷新待办徽标/待办卡
      window.dispatchEvent(new Event(TODO_REFRESH_EVENT));
      setRemarkTarget(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  // P1-7：**徽标全部来自后端计数**（服务端分页后只数本页 = "侧边栏说有待审、页面显示 0"）。
  // 后端不可用时退回本页统计（如实标"本页"），不假装是全量。
  const refundCounts = counts?.refund ?? null;
  const pendingRefunds = {
    length: refundCounts ? (refundCounts.pending ?? 0) : refunds.filter((r) => r.status === "pending").length,
  };
  const pendingWithdrawals = {
    length: counts?.withdrawal
      ? (counts.withdrawal.applying ?? 0)
      : withdrawals.filter((w) => w.status === "applying").length,
  };
  const pendingTransfers = {
    length: counts?.transfer ? (counts.transfer.pending ?? 0) : transfers.filter((t) => t.status === "pending").length,
  };
  // W1 tab 标签双计数：表格显示全量记录（含 approved 待执行等），单数 pending 会
  // 造成「待审 0 却有活干」观感矛盾——待执行/退款中单列（M>0 红字）
  const refundExecutable = refundCounts
    ? (refundCounts.approved ?? 0) + (refundCounts.failed ?? 0)
    : refunds.filter((r) => r.status === "approved" || r.status === "failed").length;
  const withdrawalRefunding = counts?.withdrawal
    ? (counts.withdrawal.refunding ?? 0)
    : withdrawals.filter((w) => w.status === "refunding").length;

  const askExecute = (r: RefundRequestItem) => {
    setExecSuccess(true);
    setExecRemark("");
    setExecManualOverride(false);
    setExecTarget({
      id: r.id,
      childName: r.child_name,
      amount: r.amount,
      kind: r.kind,
      retry: r.status === "failed",
      refundChannel: r.refund_channel,
      unknown: !!r.gateway_unknown_at,
      requiresManualOverride:
        r.kind === "deposit" ||
        (r.kind === "order" && (r.order_type === "observation_fee" || r.order_type === "formal_fee")),
    });
  };

  // WM12-C（审查 P0-1）：退款查单——未知态（网关超时）下唯一合法的下一步。
  // 不查单就重试会被服务端拒绝（换新商户退款单号可能二次出款）。
  const doQueryGateway = async (id: number) => {
    setQueryingId(id);
    try {
      const res = await apiQueryRefundGateway(id);
      message.success(res.note || "查单完成");
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setQueryingId(null);
    }
  };

  const doExecute = async () => {
    if (!execTarget) return;
    if (!execSuccess && !execRemark.trim()) {
      message.warning("执行失败必须填写原因（留痕）");
      return;
    }
    const target = execTarget;
    const manualOverride = execManualOverride && target.requiresManualOverride;
    const submit = async () => {
      try {
        await apiExecuteRefund(target.id, execSuccess, execRemark, manualOverride);
        // X3：反馈带金额+类型，执行者不用回头查列
        const amountTxt = `￥${Number(target.amount).toLocaleString()}（${KIND_LABEL[target.kind] ?? target.kind}）`;
        message.success(execSuccess ? `已登记退款完成：${amountTxt}` : `已登记退款失败：${amountTxt}`);
        // WM13 L3：执行完成主动刷新待办徽标/待办卡
        window.dispatchEvent(new Event(TODO_REFRESH_EVENT));
        setExecTarget(null);
        setExecManualOverride(false);
        load();
      } catch (e) {
        message.error((e as Error).message);
      }
    };
    if (manualOverride) {
      modal.confirm({
        title: "二次确认：人工放行退款执行",
        content:
          "此操作将跳过退款执行前六项复核（未还书/逾期/未结清赔偿/进行中转让等），仅限超级管理员，并写入审计。确认继续？",
        okText: "确认人工放行",
        cancelText: "取消",
        okButtonProps: { danger: true },
        onOk: submit,
      });
      return;
    }
    await submit();
  };

  // X-04（2026-12-10）：废弃「执行失败且钱没出去」的押金退款单——原因必填（进审计）。
  const doAbandon = async () => {
    if (!abandonTarget) return;
    const reason = abandonReason.trim();
    if (reason.length < 2) {
      message.warning("请填写废弃原因（至少 2 个字，进审计）");
      return;
    }
    setAbandonBusy(true);
    try {
      const res = await apiAbandonRefund(abandonTarget.id, reason);
      message.success(`已废弃退款单（${res.status}），押金已按余额复位`);
      window.dispatchEvent(new Event(TODO_REFRESH_EVENT));
      setAbandonTarget(null);
      setAbandonReason("");
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setAbandonBusy(false);
    }
  };

  const openLinkSettle = (r: WithdrawalItem) => {
    const seq = ++linkSettleSeqRef.current;
    linkTargetRef.current = r;
    setLinkTarget(r);
    setLinkSettle(null);
    setLinkSettleErr(false);
    apiSettlePreview(r.id)
      .then((v) => {
        // 批 290A（P0-08 / S604）：只接受仍属当前目标的最新响应
        if (isCurrentSeqAndTarget(seq, linkSettleSeqRef.current, r.id, linkTargetRef.current?.id)) {
          setLinkSettle(v);
        }
      })
      .catch(() => {
        if (isCurrentSeqAndTarget(seq, linkSettleSeqRef.current, r.id, linkTargetRef.current?.id)) {
          setLinkSettleErr(true);
        }
      });
  };

  const closeLinkSettle = () => {
    linkSettleSeqRef.current += 1;
    linkTargetRef.current = null;
    setLinkTarget(null);
    setLinkSettle(null);
    setLinkSettleErr(false);
  };

  if (!isSuper) {
    return (
      <Card>
        <PaintEmpty message="仅超级管理员可访问退款中心（资金审核域）" />
      </Card>
    );
  }

  return (
    <div>
      <PageHead
        title="退款中心"
        desc="资金安全关口：仅超级管理员可审；拒绝必填原因（家长端可见）；押金退款随退会 / 转让通过自动发起。"
      />
      {/* P1-7：后端计数不可用时如实降级——徽标数字将只反映**本页**，不能假装是全量 */}
      {counts === null && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 12 }}>
          后端计数暂不可用：下方徽标数字为本页统计（非全量），请以侧边栏待办徽标为准。
        </Typography.Text>
      )}

      <PageTabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: "refunds",
            label: (
              <>
                退款（待审{" "}
                {pendingRefunds.length > 0 ? (
                  <span
                    style={{
                      background: "var(--color-danger)",
                      color: "var(--color-text-inverse)",
                      borderRadius: 10,
                      padding: "0 6px",
                    }}
                  >
                    {pendingRefunds.length}
                  </span>
                ) : (
                  pendingRefunds.length
                )}
                {refundExecutable > 0 && (
                  <span style={{ color: "var(--color-danger)", fontWeight: 600 }}>
                    {" · 待执行 "}
                    {refundExecutable}
                  </span>
                )}
                ）
              </>
            ),
            children: (
              <RefundsTab
                items={refunds}
                loading={loading}
                error={listErrors.refund}
                highlightId={highlightId}
                pager={{
                  current: refundPg.page,
                  pageSize: refundPg.pageSize,
                  total: refundTotal,
                  limit: refundLimit,
                  onChange: refundPg.onChange,
                }}
                queryingId={queryingId}
                onRetry={load}
                onAskReview={askReview}
                onAskExecute={askExecute}
                onAskAbandon={(r) => {
                  setAbandonReason("");
                  setAbandonTarget(r);
                }}
                onQueryGateway={(id) => void doQueryGateway(id)}
              />
            ),
          },
          {
            key: "withdrawals",
            label: (
              <>
                退会（待审 {pendingWithdrawals.length}
                {withdrawalRefunding > 0 && (
                  <span style={{ color: "var(--color-danger)", fontWeight: 600 }}>
                    {" · 退款中 "}
                    {withdrawalRefunding}
                  </span>
                )}
                ）
              </>
            ),
            children: (
              <WithdrawalsTab
                items={withdrawals}
                loading={loading}
                error={listErrors.withdrawal}
                highlightId={highlightId}
                pager={{
                  current: withdrawalPg.page,
                  pageSize: withdrawalPg.pageSize,
                  total: withdrawalTotal,
                  limit: withdrawalLimit,
                  onChange: withdrawalPg.onChange,
                }}
                onRetry={load}
                onAskReview={askReview}
                onOpenLink={openLinkSettle}
              />
            ),
          },
          {
            key: "transfers",
            label: (
              <>
                转让（待审{" "}
                {pendingTransfers.length > 0 ? (
                  <span
                    style={{
                      background: "var(--color-danger)",
                      color: "var(--color-text-inverse)",
                      borderRadius: 10,
                      padding: "0 6px",
                    }}
                  >
                    {pendingTransfers.length}
                  </span>
                ) : (
                  pendingTransfers.length
                )}
                ）
              </>
            ),
            children: (
              <TransfersTab
                items={transfers}
                loading={loading}
                error={listErrors.transfer}
                highlightId={highlightId}
                pager={{
                  current: transferPg.page,
                  pageSize: transferPg.pageSize,
                  total: transferTotal,
                  limit: transferLimit,
                  onChange: transferPg.onChange,
                }}
                onRetry={load}
                onAskReview={askReview}
              />
            ),
          },
        ]}
      />

      <ReviewModal
        target={remarkTarget}
        remark={remark}
        settlePreview={settlePreview}
        settlePreviewError={settlePreviewError}
        onRemarkChange={setRemark}
        onOk={() => void doReview()}
        onCancel={() => {
          setRemarkTarget(null);
          setSettlePreview(null);
          setSettlePreviewError(false);
        }}
      />

      <Modal
        title="废弃押金退款单"
        open={abandonTarget !== null}
        okText="确认废弃"
        cancelText="取消"
        okButtonProps={{ danger: true, loading: abandonBusy }}
        onOk={() => void doAbandon()}
        onCancel={() => {
          setAbandonTarget(null);
          setAbandonReason("");
        }}
        destroyOnHidden
      >
        <Typography.Paragraph type="warning">
          仅用于「执行失败且钱没有出去」的押金退款单：废弃后押金按余额复位，不再退款。
        </Typography.Paragraph>
        {abandonTarget && (
          <Typography.Paragraph>
            {abandonTarget.child_name} · ￥{Number(abandonTarget.amount).toLocaleString()}（
            {KIND_LABEL[abandonTarget.kind] ?? abandonTarget.kind}）
          </Typography.Paragraph>
        )}
        <Input.TextArea
          rows={3}
          maxLength={200}
          showCount
          value={abandonReason}
          onChange={(e) => setAbandonReason(e.target.value)}
          placeholder="填写废弃原因（至少 2 个字，进审计）"
        />
      </Modal>

      <LinkSettleModal
        target={linkTarget}
        settle={linkSettle}
        error={linkSettleErr}
        onClose={closeLinkSettle}
      />

      <ExecuteModal
        target={execTarget}
        success={execSuccess}
        remark={execRemark}
        manualOverride={execManualOverride}
        queryingId={queryingId}
        onSuccessChange={setExecSuccess}
        onRemarkChange={setExecRemark}
        onManualOverrideChange={setExecManualOverride}
        onQueryGateway={(id) => void doQueryGateway(id)}
        onOk={() => void doExecute()}
        onCancel={() => {
          setExecTarget(null);
          setExecManualOverride(false);
        }}
      />
    </div>
  );
}
