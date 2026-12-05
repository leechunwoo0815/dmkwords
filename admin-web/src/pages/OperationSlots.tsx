// admin-web/src/pages/OperationSlots.tsx — 首页运营位（B-10，2026-12-05）
//
// 背景：首页「今日推荐」原先是书库 id 倒序前 6 本，运营完全不可控。本页给它一个配置入口：
// · 按书目 ID 配（逗号/空格分隔），保存前校验数量与存在性（后端 422 原文如实弹出）；
// · 「关闭运营位」= 一键回滚到改造前的默认排序（配置留着，事后可再打开）；
// · 预览区只读展示"小程序当前会拿到什么"（source=slot/fallback），不让运营猜。
import { useCallback, useEffect, useState } from "react";
import {
  App as AntdApp,
  Alert,
  Button,
  Card,
  Input,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";

import {
  apiListOperationSlots,
  apiUpdateOperationSlot,
  type OperationSlot,
} from "../api/catalog";
import ListCard from "../components/ListCard";
import PageHead from "../components/PageHead";
import PaintLoading from "../components/PaintLoading";

const SLOT_LABEL: Record<string, string> = {
  home_recommend: "首页 · 今日推荐",
};

export default function OperationSlots() {
  const { message } = AntdApp.useApp();
  const [list, setList] = useState<OperationSlot[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  // 编辑态：key → 输入框文本（逗号/空格分隔）
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [live, setLive] = useState<{ source: string; count: number; configured: boolean } | null>(null);
  const [previewError, setPreviewError] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    apiListOperationSlots()
      .then((rows) => {
        setList(rows);
        setDrafts(Object.fromEntries(rows.map((r) => [r.slot_key, r.book_ids.join(", ")])));
        setError("");
      })
      .catch((e: Error) => setError(e.message || "运营位加载失败"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const loadPreview = useCallback(() => {
    // 小程序当前实际会拿到的（公开接口，source=slot 才是运营位生效）
    fetch("/api/miniapp/operation-slots")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((data: { source: string; configured: boolean; items: unknown[] }) =>
        setLive({ source: data.source, configured: data.configured, count: data.items?.length ?? 0 }),
      )
      .catch((e: Error) => {
        // 失败不许静默成"未配置"：清掉预览并记下原因，页面据此说"取值未知"
        setLive(null);
        setPreviewError(e.message || "预览接口失败");
      });
  }, []);

  useEffect(() => {
    loadPreview();
  }, [loadPreview]);

  const save = async (slot: OperationSlot, patch: Partial<OperationSlot>) => {
    const raw = drafts[slot.slot_key] ?? "";
    const ids = raw
      .split(/[\s,，、]+/)
      .map((token) => token.trim())
      .filter(Boolean)
      .map((token) => Number(token));
    if (patch.book_ids === undefined && ids.some((id) => !Number.isInteger(id) || id <= 0)) {
      message.error("书目 ID 必须是正整数（逗号或空格分隔）");
      return;
    }
    try {
      await apiUpdateOperationSlot(slot.slot_key, {
        book_ids: patch.book_ids === undefined ? ids : undefined,
        enabled: patch.enabled,
        ...(patch.note !== undefined ? { note: patch.note } : {}),
        reason: "首页运营位",
      } as never);
      message.success("已保存");
      load();
      setPreviewError("");
      loadPreview();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "保存失败");
    }
  };

  if (loading) return <PaintLoading character="bear" />;

  return (
    <div>
      <PageHead
        title="首页运营位"
        desc="控制小程序首页「今日推荐」展示哪些书、按什么顺序；关闭即回落到最新入库（改造前行为）。"
      />
      {error && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message={`${error} · 下面不是最新配置——不代表运营位为空`}
          action={<Button size="small" onClick={load}>重试</Button>}
        />
      )}
      <Alert
        type={live?.source === "slot" ? "success" : "info"}
        showIcon
        style={{ marginBottom: 12 }}
        message={
          live === null
            ? `小程序当前取值未知（${previewError || "预览接口失败"}）——这不代表运营位未生效`
            : live.source === "slot"
              ? `小程序正在使用运营位（${live.count} 本）`
              : `小程序当前走默认推荐（最新入库 ${live.count} 本）——运营位${live.configured ? "已关闭" : "未配置"}`
        }
      />
      {list.map((slot) => (
        <ListCard key={slot.slot_key} title={SLOT_LABEL[slot.slot_key] ?? slot.slot_key}>
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <Space>
              <Typography.Text>启用</Typography.Text>
              <Switch
                checked={slot.enabled}
                onChange={(checked) => save(slot, { enabled: checked })}
              />
              <Typography.Text type="secondary">
                关闭 = 一键回滚（配置保留，随时可再打开）
              </Typography.Text>
            </Space>
            <Input.TextArea
              rows={2}
              value={drafts[slot.slot_key] ?? ""}
              placeholder="书目 ID，逗号或空格分隔（顺序即展示顺序，最多 20 本）"
              onChange={(e) =>
                setDrafts((prev) => ({ ...prev, [slot.slot_key]: e.target.value }))
              }
            />
            <Space>
              <Button type="primary" onClick={() => save(slot, {})}>
                保存书目
              </Button>
              <Typography.Text type="secondary">
                配置了 {slot.book_ids.length} 本
              </Typography.Text>
            </Space>
            <Card size="small" title="当前配置的书（含是否上架）">
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={slot.books}
                locale={{ emptyText: "还没有配置书目（走默认推荐）" }}
                columns={[
                  { title: "ID", dataIndex: "id", width: 80 },
                  { title: "书名", dataIndex: "title" },
                  {
                    title: "状态",
                    dataIndex: "status",
                    width: 100,
                    render: (status: number) =>
                      status === 1 ? (
                        <Tag color="green">上架</Tag>
                      ) : (
                        <Tag color="orange">未上架（不展示）</Tag>
                      ),
                  },
                ]}
              />
            </Card>
          </Space>
        </ListCard>
      ))}
    </div>
  );
}
