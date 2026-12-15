import { useCallback, useEffect, useMemo, useState } from "react";
import {
  App as AntdApp,
  Button,
  Card,
  Popconfirm,
  Popover,
  Table,
  Tag,
  Typography,
} from "antd";
import { PlayCircleOutlined, ReloadOutlined } from "@ant-design/icons";

import PageHead from "../components/PageHead";
import PaintEmpty from "../components/PaintEmpty";
import { PaintHScrollbar } from "../components/PaintHScrollbar";
import DeadLetterPanel from "../components/DeadLetterPanel";
import MediaHealthPanel from "../components/MediaHealthPanel";
import PaymentReconcilePanel from "../components/PaymentReconcilePanel";
import { hasPermission, useAuth } from "../auth";
import {
  apiRunTask,
  apiTaskRuns,
  apiTaskSpecs,
  TaskRunItem,
  TaskSpecItem,
} from "../api/admin";

const GROUP_COLORS: Record<string, string> = {
  会员: "blue",
  借阅: "green",
  资金: "red",
  活动: "orange",
  系统: "purple",
};

function statusTag(status: string): React.ReactNode {
  switch (status) {
    case "success":
      return <Tag color="green">成功</Tag>;
    case "failed":
      return <Tag color="red">失败</Tag>;
    case "skipped":
      return <Tag color="orange">跳过</Tag>;
    default:
      return <Tag color="default">运行中</Tag>;
  }
}

function lastRunCell(
  last: TaskSpecItem["last_run"] | undefined,
  consecutiveFailures?: number,
): React.ReactNode {
  if (!last) {
    return <span style={{ color: "var(--color-text-tertiary)" }}>从未运行</span>;
  }
  // 2026-10-12 拍板（P10）：连续失败 ≥2 标红——"最后一次碰巧成功"不再把连续失败洗白
  if ((consecutiveFailures ?? 0) >= 2) {
    return (
      <Popover
        content={
          <div style={{ maxWidth: 320, whiteSpace: "pre-wrap" }}>
            {`连续失败 ${consecutiveFailures} 次（最近一次：${last.status}）
${last.error ?? ""}`}
          </div>
        }
        trigger="hover"
      >
        <span style={{ color: "var(--color-danger)", fontWeight: 600, cursor: "help" }}>
          <Tag color="red">连续失败 {consecutiveFailures} 次</Tag> {last.started_at}
        </span>
      </Popover>
    );
  }
  const node = (
    <span>
      {statusTag(last.status)} {last.started_at}
    </span>
  );
  if (last.status === "failed" && last.error) {
    return (
      <Popover
        content={<div style={{ maxWidth: 320, whiteSpace: "pre-wrap" }}>{last.error}</div>}
        trigger="hover"
      >
        <span style={{ cursor: "help" }}>{node}</span>
      </Popover>
    );
  }
  return node;
}

export default function TaskBoard() {
  const { message } = AntdApp.useApp(); // F-L4/T34：App context 化（禁静态 message）
  const { permissions } = useAuth();
  // 批 285（七维 P2）：死信/媒体体检后端均为 ops.view（仅超管）；staff 不再渲染必然 403 的面板
  const canOps = hasPermission(permissions, "ops.view");
  const [specs, setSpecs] = useState<TaskSpecItem[]>([]);
  const [runs, setRuns] = useState<TaskRunItem[]>([]);
  const [running, setRunning] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  // N-6（第九轮 D 批）：失败不许只弹 toast——表空着会被读成「一个任务都没有」
  const [listError, setListError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [s, r] = await Promise.all([apiTaskSpecs(), apiTaskRuns(20)]);
      setSpecs(s.items);
      setRuns(r.items);
      setListError("");
    } catch (e) {
      setListError((e as Error).message || "任务清单加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // F4/C40：运行记录任务名用注册表 display_name 显示中文；历史任务映射不到回退英文
  const nameMap = useMemo(
    () => Object.fromEntries(specs.map((s) => [s.name, s.display_name])),
    [specs]
  );

  const trigger = async (name: string, displayName: string) => {
    setRunning(name);
    try {
      const result = await apiRunTask(name);
      if (result.status === "success") {
        message.success(`${displayName} 执行成功（处理 ${result.processed ?? 0} 条）`);
      } else {
        message.error(`${displayName} 执行失败：${result.error ?? ""}`);
      }
      await load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setRunning(null);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <PageHead
        title="任务看板"
        desc="媒体体检 / 死信队列 / 收款对账 / 定时任务；失败与积压都在这页暴露，不在别处悄悄吞掉。"
      />
      {canOps && <MediaHealthPanel />}
      {canOps && <DeadLetterPanel />}
      <PaymentReconcilePanel />
      <Card
        title="定时任务"
        extra={
          <Button icon={<ReloadOutlined />} onClick={() => void load()}>
            刷新
          </Button>
        }
      >
      {listError && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {listError} · 本次刷新失败：列表可能不是最新的（请重试）
          <Typography.Link onClick={() => void load()} style={{ marginLeft: 8 }}>重试</Typography.Link>
        </Typography.Text>
      )}
        <Table<TaskSpecItem>
          rowKey="name"
          size="small"
          loading={loading}
          dataSource={specs}
          locale={{ emptyText: listError ? null : <PaintEmpty message="暂无任务" /> }}
          pagination={false}
          columns={[
            { title: "任务", dataIndex: "display_name", width: 160 },
            {
              title: "分组",
              dataIndex: "group",
              width: 90,
              render: (g: string) => <Tag color={GROUP_COLORS[g] ?? "default"}>{g}</Tag>,
            },
            {
              title: "执行周期",
              dataIndex: "interval_seconds",
              width: 110,
              // 后端给 schedule_text（cron 任务要显示钟点，例：每天 08:00）；老字段兜底保留
              render: (_: number, r: TaskSpecItem) =>
                r.schedule_text ??
                (r.interval_seconds >= 86400
                  ? "每天"
                  : r.interval_seconds >= 3600
                    ? `每 ${r.interval_seconds / 3600} 小时`
                    : `每 ${r.interval_seconds / 60} 分钟`),
            },
            {
              title: "上次运行",
              dataIndex: "last_run",
              width: 200,
              render: (last: TaskSpecItem["last_run"] | undefined, row: TaskSpecItem) =>
                lastRunCell(last, row.consecutive_failures),
            },
            {
              title: "操作",
              width: 110,
              fixed: "right" as const,
              render: (_: unknown, r) => (
                // P2-21（2026-10-17 第六十九批·大审查）：无权触发的任务**禁按钮 + 说明**，
                // 不再让专员点了才吃 403（判据来自后端 `manual_allowed`，与服务层强制点同源）
                r.manual_allowed === false ? (
                  <Popover content="该任务属资金/系统组，仅超级管理员可手动触发（调度器照常自动执行）">
                    <Button size="small" disabled icon={<PlayCircleOutlined />}>
                      手动触发
                    </Button>
                  </Popover>
                ) : (
                  <Popconfirm
                    title={`确认手动执行「${r.display_name}」？`}
                    onConfirm={() => void trigger(r.name, r.display_name)}
                  >
                    <Button
                      size="small"
                      type="primary"
                      icon={<PlayCircleOutlined />}
                      loading={running === r.name}
                    >
                      手动触发
                    </Button>
                  </Popconfirm>
                )
              ),
            },
          ]}
         scroll={{ x: "max-content" }}/>
          <PaintHScrollbar auto />
      </Card>
      <Card title="运行记录（最近 20 条）">
        <Table<TaskRunItem>
          rowKey={(r) => `${r.task_name}-${r.started_at}`}
          size="small"
          loading={loading}
          dataSource={runs}
          locale={{ emptyText: listError ? null : <PaintEmpty message="暂无运行记录" /> }}
          pagination={false}
          expandable={{
            expandedRowRender: (r) =>
              r.error ? (
                <div style={{ whiteSpace: "pre-wrap" }}>失败原因：{r.error}</div>
              ) : (
                <div style={{ color: "var(--color-text-tertiary)" }}>本次运行无异常</div>
              ),
          }}
          columns={[
            { title: "任务", dataIndex: "task_name", width: 180, render: (v: string) => nameMap[v] ?? v },
            { title: "结果", dataIndex: "status", width: 90, render: statusTag },
            { title: "处理条数", dataIndex: "processed", width: 100 },
            { title: "开始时间", dataIndex: "started_at", width: 180 },
            {
              title: "失败原因",
              dataIndex: "error",
              ellipsis: true,
              render: (v: string | null) =>
                v ?? <span style={{ color: "var(--color-text-tertiary)" }}>—</span>,
            },
          ]}
         scroll={{ x: "max-content" }}/>
          <PaintHScrollbar auto />
      </Card>
    </div>
  );
}