// admin-web/src/pages/OperationSlots.tsx — 首页运营位（B-10 + 批 255 AR 推荐）
//
// 2026-12-07：从"只能手填书目 ID"升级为：
// · 推荐模式（手动置顶+AR 自动补足 / 仅自动 / 仅手动 / 关闭）；
// · AR 窗口（±0.5，不足自动放宽）、展示本数、是否排除已读完/在借/已预约；
// · 书目选择器（搜索书名/ISBN 多选，顺序即展示顺序）；
// · 按孩子预览「今天实际会推荐什么、来源与放宽原因」——运营不再靠猜。
import { Fragment, useCallback, useEffect, useRef, useState } from "react";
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
  apiMediaUrl,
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
import PickedBooks from "./opslot/PickedBooks";
import PaintLoading from "../components/PaintLoading";
import { createLatestRequest } from "../utils/latestRequest";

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
  // 批 278：拖拽排序列表要显示书名——已知的（搜索/已配置/预览）都记下来
  const [bookTitles, setBookTitles] = useState<Record<number, string>>({});
  const [previewLoading, setPreviewLoading] = useState(false);
  // 批 285：联想搜索防抖 + 请求序号（多槽位各自独立）
  const childrenSeq = useRef(createLatestRequest());
  const childrenTimer = useRef<number>();
  const bookSeq = useRef<Record<string, ReturnType<typeof createLatestRequest>>>({});
  const bookTimers = useRef<Record<string, number | undefined>>({});
  useEffect(
    () => () => {
      window.clearTimeout(childrenTimer.current);
      Object.values(bookTimers.current).forEach((t) => window.clearTimeout(t));
    },
    [],
  );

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

  const searchChildren = (keyword: string) => {
    window.clearTimeout(childrenTimer.current);
    childrenTimer.current = window.setTimeout(() => {
      const token = childrenSeq.current.begin();
      apiListSlotChildren(keyword, 100)
        .then((rows) => {
          if (!childrenSeq.current.isLatest(token)) return;
          setChildren(rows);
          setChildrenError("");
        })
        .catch((e: Error) => {
          if (!childrenSeq.current.isLatest(token)) return;
          setChildrenError(e.message || "孩子搜索失败");
        });
    }, 300);
  };

  const searchBooks = (slotKey: string, keyword: string) => {
    if (!keyword.trim()) return;
    window.clearTimeout(bookTimers.current[slotKey]);
    bookTimers.current[slotKey] = window.setTimeout(() => {
      let seq = bookSeq.current[slotKey];
      if (!seq) {
        seq = createLatestRequest();
        bookSeq.current[slotKey] = seq;
      }
      const token = seq.begin();
      apiListBooks({ page: 1, page_size: 20, keyword: keyword.trim() })
        .then((r) => {
          if (!seq.isLatest(token)) return;
          const rows = (r.items ?? []).map((b) => ({ id: b.id, title: b.title }));
          setBookTitles((prev) => {
            const next = { ...prev };
            for (const row of rows) next[row.id] = row.title;
            return next;
          });
          setBookOptions((prev) => {
            const merged = [...(prev[slotKey] ?? [])];
            for (const row of rows) if (!merged.some((x) => x.id === row.id)) merged.push(row);
            return { ...prev, [slotKey]: merged };
          });
        })
        .catch(() => {
          // 搜索失败不打断配置；用户可重试（不弹错误以免掩盖保存问题）
        });
    }, 300);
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

      <div className="opslot-grid">
        {list.map((slot) => {
          const s = settings[slot.slot_key] ?? {
            mode: "hybrid",
            ar_window: 0.5,
            display_limit: 6,
            exclude_read: true,
          };
          return (
            <Fragment key={slot.slot_key}>
              {/* 左：配置 */}
              <div className="opslot-main">
                <ListCard
                  padded
                  title={SLOT_LABEL[slot.slot_key] ?? slot.slot_key}
                  extra={
                    <Space size={8}>
                      <Typography.Text type="secondary">启用</Typography.Text>
                      <Switch
                        checked={slot.enabled}
                        onChange={(checked) => {
                          setList((prev) =>
                            prev.map((row) =>
                              row.slot_key === slot.slot_key ? { ...row, enabled: checked } : row
                            )
                          );
                          save(slot, { enabled: checked });
                        }}
                      />
                    </Space>
                  }
                >
                  <div className="opslot-form">
                    <label className="opslot-field">
                      <span>推荐模式</span>
                      <Select
                        style={{ width: "100%" }}
                        value={s.mode}
                        options={MODE_OPTIONS}
                        onChange={(v) =>
                          setSettings((prev) => ({ ...prev, [slot.slot_key]: { ...s, mode: v } }))
                        }
                      />
                    </label>
                    <label className="opslot-field">
                      <span>AR 匹配窗口</span>
                      <Select
                        style={{ width: "100%" }}
                        value={s.ar_window}
                        options={WINDOW_OPTIONS}
                        onChange={(v) =>
                          setSettings((prev) => ({
                            ...prev,
                            [slot.slot_key]: { ...s, ar_window: v },
                          }))
                        }
                      />
                    </label>
                    <label className="opslot-field">
                      <span>展示本数</span>
                      <InputNumber
                        min={1}
                        max={20}
                        style={{ width: "100%" }}
                        value={s.display_limit}
                        onChange={(v) =>
                          setSettings((prev) => ({
                            ...prev,
                            [slot.slot_key]: { ...s, display_limit: Number(v) || 6 },
                          }))
                        }
                      />
                    </label>
                    <label className="opslot-field">
                      <span>排除已读完 / 在借 / 已预约</span>
                      <Switch
                        checked={s.exclude_read}
                        onChange={(v) =>
                          setSettings((prev) => ({
                            ...prev,
                            [slot.slot_key]: { ...s, exclude_read: v },
                          }))
                        }
                      />
                    </label>
                  </div>

                  <div className="opslot-field" style={{ marginBottom: 12 }}>
                    <span>手动置顶书目（顺序即展示顺序，最多 20 本）</span>
                    <Select
                      mode="multiple"
                      showSearch
                      filterOption={false}
                      style={{ width: "100%" }}
                      placeholder="搜索书名 / ISBN 添加"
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
                    <PickedBooks
                      ids={picked[slot.slot_key] ?? []}
                      titleOf={(id) =>
                        bookTitles[id] ??
                        slot.books.find((b) => b.id === id)?.title ??
                        preview?.items.find((b) => b.id === id)?.title ??
                        `#${id}`
                      }
                      onChange={(ids) =>
                        setPicked((prev) => ({ ...prev, [slot.slot_key]: ids }))
                      }
                    />
                  </div>

                  <div className="opslot-actions">
                    <Button type="primary" onClick={() => save(slot)}>
                      保存配置
                    </Button>
                    <Typography.Text type="secondary">
                      已选 {picked[slot.slot_key]?.length ?? 0} 本；保存后右侧预览即时刷新
                    </Typography.Text>
                  </div>
                </ListCard>

                <ListCard padded title="已配置书目" count={`${slot.books.length} 本`}>
                  <Table
                    size="small"
                    rowKey="id"
                    pagination={false}
                    dataSource={slot.books}
                    locale={{ emptyText: "还没有配置书目（走自动推荐 / 默认推荐）" }}
                    columns={[
                      {
                        title: "封面",
                        key: "cover",
                        width: 64,
                        render: (_, r) => (
                          <img
                            className="opslot-thumb"
                            src={r.cover_path ? apiMediaUrl(r.id, "cover", r.cover_path) : undefined}
                            alt=""
                          />
                        ),
                      },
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
                </ListCard>
              </div>

              {/* 右：预览（sticky） */}
              <aside className="opslot-side">
                <ListCard
                  padded
                  title="按孩子预览"
                  extra={
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      今天实际会推荐什么
                    </Typography.Text>
                  }
                >
                  {childrenError && (
                    <Alert
                      type="warning"
                      showIcon
                      style={{ marginBottom: 8 }}
                      message={`孩子列表加载失败（${childrenError}）——可稍后重试`}
                    />
                  )}
                  <Space wrap style={{ marginBottom: 12, width: "100%" }}>
                    <Select
                      showSearch
                      filterOption={false}
                      style={{ width: 240 }}
                      placeholder="搜索并选择孩子"
                      value={previewChild}
                      onChange={(v) => {
                        setPreviewChild(v);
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
                  {preview ? (
                    <>
                      <Space wrap size={8} style={{ marginBottom: 10 }}>
                        <Tag color={preview.source === "fallback" ? "default" : "green"}>
                          来源 {preview.source}
                        </Tag>
                        <Tag>孩子 AR {preview.child_ar ?? "未设置"}</Tag>
                        <Tag>窗口 ±{preview.window}</Tag>
                        {preview.relaxed && <Tag color="orange">已自动放宽</Tag>}
                        {preview.reason && <Tag color="red">{preview.reason}</Tag>}
                      </Space>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        手动 {preview.counts.manual ?? 0} / 自动 {preview.counts.auto ?? 0} / 兜底{" "}
                        {preview.counts.fallback ?? 0}
                      </Typography.Text>
                      <div className="opslot-books">
                        {preview.items.length === 0 ? (
                          <Typography.Text type="secondary">
                            今天没有可推荐的书（检查孩子 AR / 书目 AR 配置）
                          </Typography.Text>
                        ) : (
                          preview.items.map((b) => (
                            <div className="opslot-book" key={b.id}>
                              <img
                                className="opslot-thumb"
                                src={b.cover_path ? apiMediaUrl(b.id, "cover", b.cover_path) : undefined}
                                alt=""
                              />
                              <div className="opslot-book-body">
                                <div className="opslot-book-title" title={b.title}>
                                  {b.title}
                                </div>
                                <div className="opslot-book-meta">
                                  AR{" "}
                                  {b.ar_min != null && b.ar_max != null
                                    ? b.ar_min === b.ar_max
                                      ? b.ar_min
                                      : `${b.ar_min}-${b.ar_max}`
                                    : "待配置"}
                                  {b.status !== 1 ? " · 未上架" : ""}
                                </div>
                              </div>
                            </div>
                          ))
                        )}
                      </div>
                    </>
                  ) : (
                    <Typography.Text type="secondary">
                      选一个孩子点「预览今天」，这里会显示他实际看到的书。
                    </Typography.Text>
                  )}
                </ListCard>

                <Card size="small" title="线上实况（游客视角）">
                  <Alert
                    type={live?.source === "fallback" ? "info" : "success"}
                    showIcon
                    message={
                      live === null
                        ? `公开接口当前取值未知（${previewError || "预览接口失败"}）——不代表运营位未生效`
                        : live.source === "slot"
                          ? `运营位生效，当前 ${live.count} 本`
                          : live.source === "ar_auto"
                            ? `按 AR 自动推荐，当前 ${live.count} 本`
                            : `默认推荐（最新入库 ${live.count} 本）——运营位${live.configured ? "已关闭" : "未配置"}`
                    }
                    description={
                      live === null
                        ? undefined
                        : "游客（未登录/未选孩子）看到的兜底内容；登录家长按孩子 AR 的实际效果见上方预览。"
                    }
                  />
                </Card>
              </aside>
            </Fragment>
          );
        })}
      </div>
    </div>
  );
}
