// admin-web/src/pages/OpsAlerts.tsx — 运维告警中心（F-04/B-07，2026-12-05）
//
// 外部审查：磁盘水位 / 备份新鲜度 / 恢复演练三条告警此前**只推企业微信**，管理端看不到状态，
// 「告警今天响过没有」「备份还新不新」只能去服务器翻 cron 日志。
//
// 本页只做**只读展示**（后端 `GET /api/admin/alerts/status` 聚合），不提供任何"发送告警/改阈值"
// 的入口——阈值在运维脚本里（disk_alert.sh 85% / backup_status.sh 26h / binlog 2h），
// 页面只显示同一口径的数字，避免"页面能改、脚本不认"的双份真相。
import { useCallback, useEffect, useState } from "react";
import { Button, Card, Space, Table, Tag, Tooltip, Typography } from "antd";
import { ReloadOutlined } from "@ant-design/icons";

import PageHead from "../components/PageHead";
import PaintEmpty from "../components/PaintEmpty";
import { apiAlertStatus } from "../api/admin";
import { formatAlertDetail, hasAlertDetail } from "../utils/alertDetail";

type AlertItem = {
  key: string;
  label: string;
  level: string;
  summary: string;
  detail: Record<string, unknown>;
  hint: string;
};

type AlertStatus = {
  checked_at: string;
  overall: string;
  items: AlertItem[];
  disk_free_bytes: number;
};

const LEVEL_META: Record<string, { color: string; label: string }> = {
  ok: { color: "green", label: "正常" },
  warn: { color: "orange", label: "注意" },
  critical: { color: "red", label: "异常" },
  unknown: { color: "default", label: "未知" },
};

function levelTag(level: string) {
  const meta = LEVEL_META[level] ?? { color: "default", label: "未知" };
  return <Tag color={meta.color}>{meta.label}</Tag>;
}

function fmtBytes(bytes: number): string {
  if (!bytes) return "0";
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

export default function OpsAlerts() {
  const [data, setData] = useState<AlertStatus | null>(null);
  const [loading, setLoading] = useState(true);
  // 取数失败不许渲染成"全部正常"——那是最危险的假绿（运维会以为没事）
  const [statusError, setStatusError] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    apiAlertStatus()
      .then((res) => {
        setData(res as AlertStatus);
        setStatusError("");
      })
      .catch((e: Error) => setStatusError(e.message || "告警状态加载失败"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const overall = data?.overall ?? "unknown";

  return (
    <>
      <PageHead
        title="运维告警"
        desc="磁盘水位 / 备份新鲜度 / 恢复演练 / 告警脚本的一次性只读汇总：阈值与服务器上的运维脚本同一口径。"
        extra={
          <Space>
            <Button icon={<ReloadOutlined />} loading={loading} onClick={load}>
              刷新
            </Button>
          </Space>
        }
      />

      {statusError ? (
        <PaintEmpty
          message="告警状态加载失败"
          description={`${statusError} · 这不代表系统正常，只是没取到状态——请重试`}
        />
      ) : (
        <>
          <Card size="small" style={{ marginBottom: 12 }}>
            <Space size={16} wrap>
              <span>
                总体状态：{levelTag(overall)}
                {overall === "critical" ? (
                  <Typography.Text type="danger" style={{ marginLeft: 8 }}>
                    有项目需要立刻处理
                  </Typography.Text>
                ) : null}
              </span>
              <Typography.Text type="secondary">
                检查时间 {data?.checked_at ?? "—"} · 磁盘剩余{" "}
                {fmtBytes(data?.disk_free_bytes ?? 0)}
              </Typography.Text>
            </Space>
          </Card>

          <Card size="small">
            <Table<AlertItem>
              rowKey="key"
              size="middle"
              loading={loading}
              dataSource={data?.items ?? []}
              pagination={false}
              // 批 290C（P1-13 / S619）：展开行渲染后端 detail（阈值/最后错误/最后失败时间等）
              expandable={{
                rowExpandable: (record) => hasAlertDetail(record.detail),
                expandedRowRender: (record) => (
                  <pre
                    style={{
                      margin: 0,
                      fontSize: 12,
                      whiteSpace: "pre-wrap",
                      wordBreak: "break-all",
                    }}
                  >
                    {formatAlertDetail(record.detail)}
                  </pre>
                ),
              }}
              columns={[
                { title: "项目", dataIndex: "label", width: 140 },
                {
                  title: "状态",
                  dataIndex: "level",
                  width: 90,
                  render: (level: string) => levelTag(level),
                },
                { title: "现状", dataIndex: "summary" },
                {
                  title: "处置建议",
                  dataIndex: "hint",
                  render: (hint: string) =>
                    hint ? (
                      <Tooltip title={hint}>
                        <Typography.Text type="secondary" ellipsis style={{ maxWidth: 380 }}>
                          {hint}
                        </Typography.Text>
                      </Tooltip>
                    ) : (
                      "—"
                    ),
                },
              ]}
            />
          </Card>

          <Typography.Paragraph type="secondary" style={{ marginTop: 12, fontSize: 12 }}>
            说明：告警推送的 webhook 配在服务器 crontab 行内（`DISK_ALERT_WEBHOOK` 等），应用侧读不到，
            因此「告警脚本」一项只报脚本是否就位，不报"是否真的推到人"。
          </Typography.Paragraph>
        </>
      )}
    </>
  );
}
