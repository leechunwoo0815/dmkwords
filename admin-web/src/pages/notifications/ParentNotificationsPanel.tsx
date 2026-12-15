// 家长通知面板（第两百一十二批：从 Notifications.tsx 抽出）
//
// 只负责渲染：三个筛选（全部/未读/已读 + 场景 + 姓名搜索）、失败提示条、表格与行展开。
// 取数、计数与 URL 镜像都在父页（Notifications.tsx），本组件不碰接口。
import { memo, useMemo } from "react";
import { Button, Input, Select, Table, Tag, Typography } from "antd";
import { LinkOutlined } from "@ant-design/icons";
import { useNavigate } from "react-router-dom";

import type { AdminNotification } from "../../api/admin";
import PaintEmpty from "../../components/PaintEmpty";
import { PaintHScrollbar } from "../../components/PaintHScrollbar";
import { fmtDateTime } from "../../utils/datetime";
import { REF_META, SCENE_OPTIONS, wechatTag } from "./meta";

export interface ParentPanelProps {
  parentTab: string;
  allCount: number;
  unreadCount: number;
  scene?: string;
  kwInput: string;
  items: AdminNotification[];
  loading: boolean;
  error: string;
  onChangeTab: (next: string) => void;
  onSceneChange: (next?: string) => void;
  onKwInput: (v: string) => void;
  onKwSearch: (v: string) => void;
  onToggleRead: (r: AdminNotification) => void;
  onRetry: () => void;
}

export const ParentNotificationsPanel = memo(function ParentNotificationsPanel({
  parentTab,
  allCount,
  unreadCount,
  scene,
  kwInput,
  items,
  loading,
  error,
  onChangeTab,
  onSceneChange,
  onKwInput,
  onKwSearch,
  onToggleRead,
  onRetry,
}: ParentPanelProps) {
  const navigate = useNavigate();

  const expandContent = useMemo(
    () => (r: AdminNotification) => {
      const meta = REF_META[r.ref_type];
      // F2/C38：ref_id 是数据库内部 ID，馆员无意义——标签只留中文类型名
      const refText = r.ref_type ? (meta?.label ?? r.ref_type) : "无关联对象";
      const refRoute = meta?.route?.(r);
      return (
        <div style={{ padding: "4px 8px 8px" }}>
          <div style={{ color: "var(--color-text)" }}>
            <Typography.Text>完整内容：{r.content}</Typography.Text>
          </div>
          <div style={{ marginTop: 8, display: "flex", alignItems: "center", gap: 8 }}>
            <Tag color="blue">{refText}</Tag>
            {refRoute && (
              <Button
                size="small"
                icon={<LinkOutlined />}
                onClick={() => {
                  navigate(refRoute);
                }}
              >
                查看关联
              </Button>
            )}
          </div>
        </div>
      );
    },
    [navigate],
  );

  return (
    <>
      <div style={{ display: "flex", gap: 8, marginBottom: 16, flexWrap: "wrap" }}>
        <Select
          value={parentTab === "unread" || parentTab === "read" ? parentTab : "all"}
          style={{ width: 150 }}
          options={[
            { value: "all", label: `全部（${allCount}）` },
            { value: "unread", label: `未读（${unreadCount}）` },
            { value: "read", label: `已读（${Math.max(0, allCount - unreadCount)}）` },
          ]}
          onChange={onChangeTab}
        />
        <Select
          allowClear
          placeholder="场景筛选"
          style={{ width: 200 }}
          value={scene}
          onChange={(v) => {
            const next = v || undefined; // 选「全部场景」(空串) 与 allowClear 清除同义
            onSceneChange(next);
          }}
          options={SCENE_OPTIONS}
        />
        <Input.Search
          allowClear
          placeholder="按家长姓名搜索"
          style={{ width: 220 }}
          value={kwInput}
          onChange={(e) => onKwInput(e.target.value)}
          onSearch={(v) => onKwSearch(v)}
        />
      </div>
      {error && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {error} · 本次刷新失败：列表可能不是最新的（不代表没有通知记录）——请重试
          <Typography.Link onClick={onRetry} style={{ marginLeft: 8 }}>
            重试
          </Typography.Link>
        </Typography.Text>
      )}
      <Table<AdminNotification>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={items}
        locale={{ emptyText: error ? null : <PaintEmpty message="暂无通知记录" /> }}
        pagination={false}
        expandable={{
          expandedRowRender: expandContent,
        }}
        columns={[
          { title: "时间", dataIndex: "created_at", width: 130, render: fmtDateTime },
          { title: "家长", dataIndex: "parent_name", width: 96, ellipsis: true },
          { title: "分类", dataIndex: "category", width: 72 },
          { title: "标题", dataIndex: "title", width: 190, ellipsis: true },
          {
            title: "微信通道",
            dataIndex: "wechat_status",
            width: 100,
            render: (v: string, r) => <span title={r.wechat_error || undefined}>{wechatTag(v)}</span>,
          },
          {
            title: "已读",
            dataIndex: "read",
            width: 110,
            fixed: "right" as const,
            render: (v: boolean, r) => (
              <Button size="small" type={r.read ? "default" : "primary"} onClick={() => onToggleRead(r)}>
                {v ? "标记未读" : "标记已读"}
              </Button>
            ),
          },
        ]}
        scroll={{ x: "100%" }}
      />
      <PaintHScrollbar auto />
    </>
  );
});
