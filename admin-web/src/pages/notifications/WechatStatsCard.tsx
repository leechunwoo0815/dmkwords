// admin-web/src/pages/notifications/WechatStatsCard.tsx — 微信订阅通道成绩单（B-21，2026-12-05）
//
// 为什么要这张卡：订阅通道一直 `WECHAT_SUBSCRIBE_ENABLED=false`，界面上**看不出**"通道关着"
// 还是"开了但没人送达"。这里把四类状态摆出来，并把 43101（用户未订阅）单独计数——
// 它既不是送达也不是故障，混在 failed 里会让人误以为通道坏了。
import { useEffect, useState } from "react";
import { Alert, Space, Tag, Typography } from "antd";

import { apiGetWechatStats, type WechatStats } from "../../api/admin";

export function WechatStatsCard() {
  const [stats, setStats] = useState<WechatStats | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    apiGetWechatStats(7)
      .then((data) => {
        setStats(data);
        setError("");
      })
      .catch((e: Error) => setError(e.message || "微信通道统计加载失败"));
  }, []);

  if (error) {
    return (
      <Alert
        type="warning"
        showIcon
        style={{ marginBottom: 12 }}
        message={`${error} · 通道状态未知（这不代表通道正常）`}
      />
    );
  }
  if (!stats) return null;

  return (
    <Alert
      type={stats.enabled ? "info" : "warning"}
      showIcon
      style={{ marginBottom: 12 }}
      message={
        <Space wrap size={[12, 4]}>
          <Typography.Text strong>微信订阅通道</Typography.Text>
          <Tag color={stats.enabled ? "green" : "default"}>
            {stats.enabled ? "已启用" : "未启用（仅站内信）"}
          </Tag>
          <Typography.Text type="secondary">
            近 {stats.days} 天：发送 {stats.sent} · 跳过 {stats.skipped} · 失败 {stats.failed} · 排队{" "}
            {stats.queued}
          </Typography.Text>
          <Tag color={stats.unauthorized > 0 ? "orange" : "default"}>
            未订阅(43101) {stats.unauthorized}
            {stats.unauthorized_ratio > 0 ? ` · ${stats.unauthorized_ratio}%` : ""}
          </Tag>
          <Tag color={stats.templates_configured === stats.templates_total ? "green" : "orange"}>
            模板 {stats.templates_configured}/{stats.templates_total}
          </Tag>
          {stats.template_missing > 0 && <Tag color="red">缺模板 {stats.template_missing}</Tag>}
          {stats.last_sent_at && (
            <Typography.Text type="secondary">最近送达 {stats.last_sent_at}</Typography.Text>
          )}
        </Space>
      }
    />
  );
}
