// admin-web/src/pages/OperationSlots.tsx — 首页运营位（B-10 + 批 255 AR 推荐）
//
// 2026-12-07：从"只能手填书目 ID"升级为：
// · 推荐模式（手动置顶+AR 自动补足 / 仅自动 / 仅手动 / 关闭）；
// · AR 窗口（±0.5，不足自动放宽）、展示本数、是否排除已读完/在借/已预约；
// · 书目选择器（搜索书名/ISBN 多选，顺序即展示顺序）；
// · 按孩子预览「今天实际会推荐什么、来源与放宽原因」——运营不再靠猜。
import { useCallback, useEffect, useState } from "react";
import {
  App as AntdApp,
  Alert,
  Button,
  Card,
  InputNumber,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";

import {
  apiListBooks,
  apiListOperationSlots,
  apiListSlotChildren,
  apiPreviewOperationSlot,
  apiUpdateOperationSlot,
  type OperationSlot,
  type OperationSlotPreview,
  type SlotChild,
} from "../api/catalog";
import ListCard from "../components/ListCard";
import PageHead from "../components/PageHead";
import PaintLoading from "../components/PaintLoading";

const SLOT_LABEL: Record<string, string> = {
  home_recommend: "首页 · 今日推荐",
};

const MODE_OPTIONS = [
  { value: "hybrid", label: "手动置顶 + AR 自动补足（推荐）" },
  { value: "auto", label: "仅按孩子 AR 自动推荐" },
  { value: "manual", label: "仅手动配置" },
  { value: "off", label: "关闭（回落最新入库）" },
];

const WINDOW_OPTIONS = [0.3, 0.5, 1.0, 1.5].map((v) => ({ value: v, label: `±${v}` }));

interface SlotSettings {
  mode: string;
  ar_window: number;
  display_limit: number;
  exclude_read: boolean;
}

export default function OperationSlots() {
  const { message } = AntdApp.useApp();
  const [list, setList] = useState<OperationSlot[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState<Record<string, number[]>>({});
  const [settings, setSettings] = useState<Record<string, SlotSettings>>({});
  const [bookOptions, setBookOptions] = useState<Record<string, { id: number; title: string }[]>>(
    {}
  );
  const [live, setLive] = useState<{ source: string; count: number; configured: boolean } | null>(
    null
  );
  const [previewError, setPreviewError] = useState("");
  const [children, setChildren] = useState<SlotChild[]>([]);
  const [childrenError, setChildrenError] = useState("");
  const [previewChild, setPreviewChild] = useState<number>();
  const [preview, setPreview] = useState<OperationSlotPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    apiListOperationSlots()
      .then((rows) => {
        setList(rows);
        setPicked(Object.fromEntries(rows.map((r) => [r.slot_key, r.book_ids])));
        setSettings(
          Object.fromEntries(
            rows.map((r) => [
              r.slot_key,
              {
                mode: r.mode,
                ar_window: r.ar_window,
                display_limit: r.display_limit,
                exclude_read: r.exclude_read,
              },
            ])
          )
        );
        setBookOptions(
          Object.fromEntries(
            rows.map((r) => [r.slot_key, r.books.map((b) => ({ id: b.id, title: b.title }))])
          )
        );
        setError("");
      })
      .catch((e: Error) => setError(e.message || "运营位加载失败"))
      .finally(() => setLoading(false));
  }, []);

  const loadPreview = useCallback(() => {
    fetch("/api/miniapp/operation-slots")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((data: { source: string; configured: boolean; items: unknown[] }) =>
        setLive({ source: data.source, configured: data.configured, count: data.items?.length ?? 0 })
      )
      .catch((e: Error) => {
        setLive(null);
        setPreviewError(e.message || "预览接口失败");
      });
  }, []);

  useEffect(() => {
    load();
    loadPreview();
    // 运营位专用选择器：只要 book.manage，带 AR 值（会员管理接口要求 member.manage 且 page_size≤100）
    apiListSlotChildren(undefined, 200)
      .then((rows) => setChildren(rows))
      .catch((e: Error) => setChildrenError(e.message || "孩子列表加载失败"));
  }, [load, loadPreview]);

  const searchChildren = async (keyword: string) => {
    try {
      const rows = await apiListSlotChildren(keyword, 100);
      setChildren(rows);
      setChildrenError("");
    } catch (e) {
      setChildrenError((e as Error).message || "孩子搜索失败");
    }
  };

  const searchBooks = async (slotKey: string, keyword: string) => {
    if (!keyword.trim()) return;
    try {
      const r = await apiListBooks({ page: 1, page_size: 20, keyword: keyword.trim() });
      const rows = (r.items ?? []).map((b) => ({ id: b.id, title: b.title }));
      setBookOptions((prev) => {
        const merged = [...(prev[slotKey] ?? [])];
        for (const row of rows) if (!merged.some((x) => x.id === row.id)) merged.push(row);
        return { ...prev, [slotKey]: merged };
      });
    } catch {
      // 搜索失败不打断配置；用户可重试（不弹错误以免掩盖保存问题）
    }
  };

  const save = async (
    slot: OperationSlot,
    overrides: Partial<Parameters<typeof apiUpdateOperationSlot>[1]> = {}
  ) => {
    const s = settings[slot.slot_key] ?? {
      mode: "hybrid",
      ar_window: 0.5,
      display_limit: 6,
      exclude_read: true,
    };
    try {
      await apiUpdateOperationSlot(slot.slot_key, {
        book_ids: picked[slot.slot_key] ?? [],
        enabled: slot.enabled,
        mode: s.mode,
        ar_window: s.ar_window,
        display_limit: s.display_limit,
        exclude_read: s.exclude_read,
        ...overrides,
        reason: "首页运营位",
      });
      message.success("已保存");
      loadPreview();
      load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "保存失败");
    }
  };

  const runPreview = async (slotKey: string) => {
    if (!previewChild) {
      message.warning("请先选择要预览的孩子");
      return;
    }
    setPreviewLoading(true);
    try {
      setPreview(await apiPreviewOperationSlot(slotKey, previewChild));
    } catch (e) {
      message.error(e instanceof Error ? e.message : "预览失败");
    } finally {
      setPreviewLoading(false);
    }
  };

  if (loading) return <PaintLoading character="bear" />;

  return (
    <div>
      <PageHead
        title="首页运营位"
        desc="手动置顶 + 按孩子当前 AR 自动补足；不足自动放宽窗口，同一天顺序稳定、次日轮换。"
      />
      {error && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message={`${error} · 下面不是最新配置——不代表运营位为空`}
          action={
            <Button size="small" onClick={load}>
              重试
            </Button>
          }
        />
      )}
      <Alert
        type={live?.source === "fallback" ? "info" : "success"}
        showIcon
        style={{ marginBottom: 12 }}
        message={
          // 2026-12-08 审计 P2-08：这里请求的是**公开接口且不带身份/孩子**，
          // 返回的是"游客回落"结果，不能说成"小程序正在按孩子 AR 推荐"。
          live === null
            ? `公开接口当前取值未知（${previewError || "预览接口失败"}）——这不代表运营位未生效`
            : `游客视角（未选孩子）：${
                live.source === "slot"
                  ? `运营位生效，当前 ${live.count} 本`
                  : live.source === "ar_auto"
                    ? `按 AR 自动推荐，当前 ${live.count} 本`
                    : `默认推荐（最新入库 ${live.count} 本）——运营位${live.configured ? "已关闭" : "未配置"}`
              }；登录家长按孩子 AR 的实际效果见下方「按孩子预览」`
        }
      />

      {list.map((slot) => {
        const s = settings[slot.slot_key] ?? {
          mode: "hybrid",
          ar_window: 0.5,
          display_limit: 6,
          exclude_read: true,
        };
        return (
          <ListCard key={slot.slot_key} title={SLOT_LABEL[slot.slot_key] ?? slot.slot_key}>
            <Space direction="vertical" size={12} style={{ width: "100%" }}>
              <Space wrap>
                <Typography.Text>启用</Typography.Text>
                <Switch
                  checked={slot.enabled}
                  onChange={(checked) => {
                    // 先本地落值：否则“刚开启用、立刻点保存配置”时 save() 仍读到旧的 enabled，
                    // 第二次保存会把刚打开的开关又关回去（慢网络下可复现）。
                    setList((prev) =>
                      prev.map((row) =>
                        row.slot_key === slot.slot_key ? { ...row, enabled: checked } : row
                      )
                    );
                    save(slot, { enabled: checked });
                  }}
                />
                <Typography.Text type="secondary">关闭 = 回落最新入库（配置保留）</Typography.Text>
              </Space>

              <Space wrap size={16}>
                <span>
                  <Typography.Text>推荐模式：</Typography.Text>
                  <Select
                    style={{ width: 250 }}
                    value={s.mode}
                    options={MODE_OPTIONS}
                    onChange={(v) =>
                      setSettings((prev) => ({ ...prev, [slot.slot_key]: { ...s, mode: v } }))
                    }
                  />
                </span>
                <span>
                  <Typography.Text>AR 窗口：</Typography.Text>
                  <Select
                    style={{ width: 100 }}
                    value={s.ar_window}
                    options={WINDOW_OPTIONS}
                    onChange={(v) =>
                      setSettings((prev) => ({ ...prev, [slot.slot_key]: { ...s, ar_window: v } }))
                    }
                  />
                </span>
                <span>
                  <Typography.Text>展示本数：</Typography.Text>
                  <InputNumber
                    min={1}
                    max={20}
                    value={s.display_limit}
                    onChange={(v) =>
                      setSettings((prev) => ({
                        ...prev,
                        [slot.slot_key]: { ...s, display_limit: Number(v) || 6 },
                      }))
                    }
                  />
                </span>
                <span>
                  <Typography.Text>排除已读完/在借/已预约：</Typography.Text>
                  <Switch
                    checked={s.exclude_read}
                    onChange={(v) =>
                      setSettings((prev) => ({
                        ...prev,
                        [slot.slot_key]: { ...s, exclude_read: v },
                      }))
                    }
                  />
                </span>
              </Space>

              <Select
                mode="multiple"
                showSearch
                filterOption={false}
                style={{ width: "100%" }}
                placeholder="搜索书名/ISBN 添加书目（顺序即展示顺序，最多 20 本）"
                value={picked[slot.slot_key] ?? []}
                onSearch={(kw) => searchBooks(slot.slot_key, kw)}
                onChange={(ids: number[]) =>
                  setPicked((prev) => ({ ...prev, [slot.slot_key]: ids }))
                }
                options={(bookOptions[slot.slot_key] ?? []).map((b) => ({
                  value: b.id,
                  label: `${b.title}（#${b.id}）`,
                }))}
                maxTagCount="responsive"
              />

              <Space>
                <Button type="primary" onClick={() => save(slot)}>
                  保存配置
                </Button>
                <Typography.Text type="secondary">
                  已选 {picked[slot.slot_key]?.length ?? 0} 本
                </Typography.Text>
              </Space>

              <Card size="small" title="按孩子预览（今天实际会推荐什么）">
                {childrenError && (
                  <Alert
                    type="warning"
                    showIcon
                    style={{ marginBottom: 8 }}
                    message={`孩子列表加载失败（${childrenError}）——可稍后重试，不代表没有孩子`}
                  />
                )}
                <Space wrap style={{ marginBottom: 12 }}>
                  <Select
                    showSearch
                    filterOption={false}
                    style={{ width: 300 }}
                    placeholder="搜索并选择孩子"
                    value={previewChild}
                    onChange={(v) => {
                      setPreviewChild(v);
                      // 换孩子必须清掉上一个孩子的预览，否则看到的是别人的推荐却不自知
                      setPreview(null);
                    }}
                    onSearch={(kw) => searchChildren(kw)}
                    options={children.map((c) => ({
                      value: c.id,
                      label: `${c.name}（#${c.id} · AR ${c.ar_level || "未设"}）`,
                    }))}
                  />
                  <Button loading={previewLoading} onClick={() => runPreview(slot.slot_key)}>
                    预览今天
                  </Button>
                </Space>
                {preview && (
                  <>
                    <Space wrap size={16} style={{ marginBottom: 8 }}>
                      <Tag color={preview.source === "fallback" ? "default" : "green"}>
                        来源 {preview.source}
                      </Tag>
                      <Typography.Text>孩子 AR：{preview.child_ar ?? "未设置"}</Typography.Text>
                      <Typography.Text>窗口：±{preview.window}</Typography.Text>
                      {preview.relaxed && <Tag color="orange">已自动放宽</Tag>}
                      {preview.reason && <Tag color="red">{preview.reason}</Tag>}
                      <Typography.Text type="secondary">
                        手动 {preview.counts.manual ?? 0} / 自动 {preview.counts.auto ?? 0} / 兜底{" "}
                        {preview.counts.fallback ?? 0}
                      </Typography.Text>
                    </Space>
                    <Table
                      size="small"
                      rowKey="id"
                      pagination={false}
                      dataSource={preview.items}
                      locale={{ emptyText: "今天没有可推荐的书（检查孩子 AR / 书目 AR 配置）" }}
                      columns={[
                        { title: "ID", dataIndex: "id", width: 70 },
                        { title: "书名", dataIndex: "title" },
                        {
                          title: "AR 区间",
                          key: "ar",
                          width: 120,
                          render: (_, r) =>
                            r.ar_min != null && r.ar_max != null
                              ? r.ar_min === r.ar_max
                                ? `${r.ar_min}`
                                : `${r.ar_min}-${r.ar_max}`
                              : "待配置",
                        },
                        { title: "蓝思", dataIndex: "lexile", width: 130 },
                        {
                          title: "状态",
                          dataIndex: "status",
                          width: 90,
                          render: (v: number) =>
                            v === 1 ? <Tag color="green">上架</Tag> : <Tag color="orange">未上架</Tag>,
                        },
                      ]}
                    />
                  </>
                )}
              </Card>

              <Card size="small" title="当前配置的书（含是否上架）">
                <Table
                  size="small"
                  rowKey="id"
                  pagination={false}
                  dataSource={slot.books}
                  locale={{ emptyText: "还没有配置书目（走自动推荐/默认推荐）" }}
                  columns={[
                    { title: "ID", dataIndex: "id", width: 80 },
                    { title: "书名", dataIndex: "title" },
                    {
                      title: "状态",
                      dataIndex: "status",
                      width: 120,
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
        );
      })}
    </div>
  );
}
