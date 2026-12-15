// 管理待办面板（第两百一十二批：从 Notifications.tsx 抽出）
//
// 视图下拉（待处理/已处理/里程碑知会）+ 事项类型 + 申请人搜索 + 只读/截断提示条 + 表格。
// 「标记已处理」弹窗与提交也收在本组件内（成功后回调父页重拉列表）。
//
// A2-ok: 列表取数与失败态在父页 `Notifications.tsx`（`inboxListError` 经 props 传入并渲染提示条+重试）；
// 本文件唯一 `apiHandle...` 调用是"标记已处理"这个写操作，不产生列表假空。
import { memo } from "react";
import { App as AntdApp, Button, Input, Modal, Select, Table, Tag, Typography } from "antd";
import { LinkOutlined } from "@ant-design/icons";
import { useNavigate } from "react-router-dom";
import { useState } from "react";

import { apiHandleAdminInbox, type AdminInboxItem } from "../../api/admin";
import PaintEmpty from "../../components/PaintEmpty";
import { PaintHScrollbar } from "../../components/PaintHScrollbar";
import { TODO_REFRESH_EVENT } from "../../hooks/useTodoCounts";
import { ADMIN_REF_ROUTE, ADMIN_SCENE_OPTIONS, MILESTONE_SCENE, waitCell } from "./meta";

export interface AdminPanelProps {
  adminTab: string;
  scene?: string;
  kwInput: string;
  /** 待处理数（与徽标同源；null = 未知，不显示数字） */
  todoTabCount: number | null;
  inbox: AdminInboxItem[];
  loading: boolean;
  readOnly: boolean;
  truncated: boolean;
  totalAll: number;
  scanLimit: number | null;
  expanded: React.Key[];
  error: string;
  onChangeTab: (next: string) => void;
  onSceneChange: (next?: string) => void;
  onKwInput: (v: string) => void;
  onKwSearch: (v: string) => void;
  onExpandedChange: (keys: React.Key[]) => void;
  onRetry: () => void;
  /** 处理成功后的重拉 */
  reload: () => void;
}

export const AdminInboxPanel = memo(function AdminInboxPanel({
  adminTab,
  scene,
  kwInput,
  todoTabCount,
  inbox,
  loading,
  readOnly,
  truncated,
  totalAll,
  scanLimit,
  expanded,
  error,
  onChangeTab,
  onSceneChange,
  onKwInput,
  onKwSearch,
  onExpandedChange,
  onRetry,
  reload,
}: AdminPanelProps) {
  const { message } = AntdApp.useApp();
  const navigate = useNavigate();
  const [handleTarget, setHandleTarget] = useState<AdminInboxItem | null>(null);
  const [handleReason, setHandleReason] = useState("");
  const [handleSaving, setHandleSaving] = useState(false);

  const submitHandle = async () => {
    if (!handleTarget) return;
    if (!handleReason.trim()) {
      message.error("必须填写处理原因（留痕）");
      return;
    }
    setHandleSaving(true);
    try {
      await apiHandleAdminInbox(handleTarget.id, handleReason.trim());
      message.success("已标记为已处理");
      setHandleTarget(null);
      setHandleReason("");
      // L3：徽标计数即时刷新
      window.dispatchEvent(new Event(TODO_REFRESH_EVENT));
      reload();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setHandleSaving(false);
    }
  };

  // R3：管理待办行展开——完整内容+关联对象+超管处理结果（staff 只读视角的"查看"目标）
  const adminExpandContent = (r: AdminInboxItem) => {
    const meta = ADMIN_REF_ROUTE[r.ref_type];
    // G9（2026-10-13）：里程碑达成是**知会**（PRD §7.4 线下表扬/朋友圈/颁奖候选），
    // 不是待审事项 → 显示态恒为"已达成·可线下表扬"，并给一条直达孩子成长档案的链。
    const milestone = r.scene === "admin.milestone_achieved";
    const label = milestone
      ? "里程碑"
      : meta
        ? { refund_request: "退款申请", withdrawal_request: "退会申请", transfer: "权益转让", activity: "活动", activity_enrollment: "活动报名" }[r.ref_type] ?? r.ref_type
        : r.ref_type;
    return (
      <div style={{ padding: "4px 8px 8px" }}>
        <div style={{ color: "var(--color-text)" }}>
          <Typography.Text>完整内容：{r.content}</Typography.Text>
        </div>
        <div style={{ marginTop: 8, display: "flex", alignItems: "center", gap: 8 }}>
          <Tag color="blue">
            {label}#{r.ref_id}
          </Tag>
          {milestone && (
            <Button size="small" icon={<LinkOutlined />} onClick={() => navigate(`/growth?child_id=${r.ref_id}`)}>
              查看成长档案
            </Button>
          )}
          <span style={{ color: "var(--color-text-tertiary)" }}>
            {r.effective_status === "done" && r.handled_by_name
              ? `超管 ${r.handled_by_name} 已处理`
              : r.effective_status === "done"
                // 机器推导的终态（审核推进自动审结 / 里程碑知会）：如实显示状态文案；
                // 原实现落在"待超管处理"——无人可处理却挂着待办提示，是误导。
                ? r.status_text
                : r.effective_status === "invalid"
                  ? r.status_text
                  : "待超管处理"}
          </span>
        </div>
      </div>
    );
  };

  const inboxColumns = [
    { title: "时间", dataIndex: "created_at", width: 130, render: (v: string) => (v || "").replace("T", " ").slice(0, 16) },
    { title: "事项", dataIndex: "title", width: 110, ellipsis: true },
    { title: "申请人", dataIndex: "applicant_name", width: 120, ellipsis: true },
    {
      title: "金额",
      dataIndex: "amount",
      width: 90,
      render: (v: string | null) => (v ? `￥${Number(v).toLocaleString()}` : "—"),
    },
    {
      title: "状态",
      dataIndex: "status_text",
      width: 150,
      ellipsis: true,
      render: (v: string, r: AdminInboxItem) =>
        r.effective_status === "pending" ? (
          <Tag color="orange">{v}</Tag>
        ) : r.linkage ? (
          <Tag color="default" bordered={false}>
            {v}
          </Tag> // T20d：联动单灰态
        ) : (
          <span style={{ color: "var(--color-text-tertiary)" }}>
            {v}
            {r.effective_status === "done" && r.handled_by_name ? ` · ${r.handled_by_name}` : ""}
          </span>
        ),
    },
    {
      title: "已等待",
      dataIndex: "created_at",
      width: 120,
      render: (v: string, r: AdminInboxItem) => (r.effective_status === "pending" ? waitCell(v) : "—"),
    },
    {
      title: "操作",
      key: "action",
      width: 180,
      fixed: "right" as const,
      render: (_: unknown, r: AdminInboxItem) => {
        const meta = ADMIN_REF_ROUTE[r.ref_type];
        const route = meta ? (meta.tab ? `${meta.path}?tab=${meta.tab}&highlight=${r.ref_id}` : meta.path) : undefined;
        // T20g：staff 只读视角——去处理改"查看"、隐藏"标记已处理"（权限矩阵后端不动）
        // R3（#5）：staff"查看"=行展开详情（不跳退款中心——staff 无 audit.view，
        // 跨页即 403 风暴）；超管"查看"保持跳退款中心
        return (
          <span style={{ display: "inline-flex", gap: 8 }}>
            {route && !readOnly && (
              <Button size="small" type="link" icon={<LinkOutlined />} onClick={() => navigate(route)}>
                {r.effective_status === "pending" ? "去处理" : "查看"}
              </Button>
            )}
            {readOnly && (
              <Button
                size="small"
                type="link"
                icon={<LinkOutlined />}
                onClick={() =>
                  onExpandedChange(
                    expanded.includes(r.id) ? expanded.filter((k) => k !== r.id) : [...expanded, r.id],
                  )
                }
              >
                {expanded.includes(r.id) ? "收起" : "查看"}
              </Button>
            )}
            {r.effective_status === "pending" && !readOnly && (
              <Button
                size="small"
                onClick={() => {
                  setHandleTarget(r);
                  setHandleReason("");
                }}
              >
                标记已处理
              </Button>
            )}
          </span>
        );
      },
    },
  ];

  return (
    <>
      <div style={{ display: "flex", gap: 8, marginBottom: 16, flexWrap: "wrap" }}>
        <Select
          value={adminTab === "done" ? "done" : adminTab === "milestone" ? "milestone" : "todo"}
          style={{ width: 190 }}
          options={[
            { value: "todo", label: todoTabCount === null ? "待处理" : `待处理（${todoTabCount}）` },
            { value: "done", label: "已处理" },
            // G9：知会类单独一档（不进待办数、不进待处理/已处理名单）
            { value: "milestone", label: "里程碑知会" },
          ]}
          onChange={onChangeTab}
        />
        <Select
          allowClear
          placeholder="事项类型"
          style={{ width: 180 }}
          value={adminTab === "milestone" ? MILESTONE_SCENE : scene}
          disabled={adminTab === "milestone"} // 该视图固定按里程碑场景取数
          onChange={(v) => onSceneChange(v || undefined)}
          options={ADMIN_SCENE_OPTIONS}
        />
        <Input.Search
          allowClear
          placeholder="按申请人搜索"
          style={{ width: 220 }}
          value={kwInput}
          onChange={(e) => onKwInput(e.target.value)}
          onSearch={(v) => onKwSearch(v)}
        />
      </div>
      {readOnly && (
        <div
          style={{
            background: "var(--color-warning-soft)",
            border: "1px solid var(--color-warning)",
            borderRadius: 6,
            padding: "6px 12px",
            marginBottom: 12,
          }}
        >
          <Typography.Text type="warning">仅超级管理员可操作，您可查看处理进展</Typography.Text>
        </div>
      )}
      {truncated && (
        <div
          style={{
            background: "var(--color-bg-subtle)",
            border: "1px solid var(--color-border)",
            borderRadius: 6,
            padding: "6px 12px",
            marginBottom: 12,
          }}
        >
          <Typography.Text type="secondary">
            该筛选下历史共 {totalAll} 条；待办墙按显示态实时排序，只加载最近
            {scanLimit ?? "若干"} 条已审结记录（未销项一条不落）。更早的历史可用下方「场景 / 关键词」缩小范围查询。
          </Typography.Text>
        </div>
      )}
      {error && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {error} · 本次刷新失败：列表可能不是最新的（不代表没有待办）——请重试
          <Typography.Link onClick={onRetry} style={{ marginLeft: 8 }}>
            重试
          </Typography.Link>
        </Typography.Text>
      )}
      <Table<AdminInboxItem>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={inbox}
        locale={{
          // 失败时抑制空态：否则「没有待处理的申请，一切安好」会把接口故障读成"真没有待办"
          emptyText: error ? null : (
            <PaintEmpty
              message={
                adminTab === "todo"
                  ? "没有待处理的申请，一切安好"
                  : adminTab === "milestone"
                    ? "暂无里程碑达成记录"
                    : "暂无已处理记录"
              }
            />
          ),
        }}
        pagination={false}
        expandable={{
          expandedRowRender: adminExpandContent,
          expandedRowKeys: expanded,
          onExpandedRowsChange: (keys) => onExpandedChange([...keys]),
        }}
        onRow={(r) => {
          if (r.effective_status === "pending") return { style: { background: "var(--color-warning-soft)" } };
          if (r.linkage) return { style: { background: "var(--color-bg-subtle)" } }; // T20d：联动单灰行
          if (r.effective_status === "invalid") return { style: { background: "var(--color-bg-subtle)" } };
          return {};
        }}
        columns={inboxColumns}
        scroll={{ x: "100%" }}
      />
      <PaintHScrollbar auto />

      <Modal
        title="标记已处理"
        open={handleTarget !== null}
        onOk={() => void submitHandle()}
        onCancel={() => setHandleTarget(null)}
        confirmLoading={handleSaving}
        okText="确认处理"
        cancelText="取消"
      >
        <div style={{ marginBottom: 8, color: "var(--color-text-secondary)" }}>
          {handleTarget?.title} · {handleTarget?.applicant_name}
          <br />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {handleTarget?.content}
          </Typography.Text>
        </div>
        <Input.TextArea
          rows={3}
          maxLength={200}
          showCount
          placeholder="必须填写处理原因（审计留痕，如：家长线下协商解决）"
          value={handleReason}
          onChange={(e) => setHandleReason(e.target.value)}
        />
      </Modal>
    </>
  );
});
