// 预约管理（WM6：列表 / 状态筛选 / 核销转借阅）
import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { App as AntdApp, Button, Input, Modal, Select, Space, Table, Tag, Typography } from "antd";
import ListCard from "../components/ListCard";
import PageHead from "../components/PageHead";
import PaintEmpty from "../components/PaintEmpty";
import PaintPagination from "../components/PaintPagination";

import {
  apiCancelReservation,
  apiCheckoutReservation,
  apiListReservations,
  type ReservationItem,
} from "../api/reservations";

import { usePaintPagination } from "../hooks/usePaintPagination";
import { cfgNum, useConfigs } from "../hooks/useConfigs";
import { PaintHScrollbar } from "../components/PaintHScrollbar";
import { fmtDateTime } from "../utils/datetime";

const STATUS_LABEL: Record<string, string> = {
  active: "锁定中", expired: "已超时", cancelled: "已取消",
  checked_out: "已借出", exception: "副本异常",
};
const STATUS_COLOR: Record<string, string> = {
  active: "blue", expired: "red", cancelled: "default",
  checked_out: "green", exception: "orange",
};

export default function Reservations() {
  // 第八轮 E 批剩余：锁定时长读后端配置（原先文案写死 72 小时，改配置不跟随）
  const { configs } = useConfigs();
  const { message, modal } = AntdApp.useApp();
  const [searchParams] = useSearchParams();
  const [items, setItems] = useState<ReservationItem[]>([]);
  const [status, setStatus] = useState("");
  // P3 管理端族（2026-10-22）：原写 `decodeURIComponent(searchParams.get("keyword")!)`——
  // URLSearchParams 已经解码过一次，再解一次遇 `%` 关键词（如「50%」）抛 URIError，
  // 且发生在 useState 初始化器里 → **整页崩**（当前无带参跳转，属潜伏）。
  const [keyword, setKeyword] = useState(searchParams.get("keyword") ?? "");
  // W6-D9（2026-10-28）：输入框与生效关键词分离 + 300ms 防抖（原先逐键发请求）
  const kwDebounceReady = useRef(false);
  const [kwInput, setKwInput] = useState(keyword);
  const [loading, setLoading] = useState(true);
  const { page, pageSize, setPage, onChange: onPageChange } = usePaintPagination(15, 1, 200);
  // B-14（2026-12-05）：服务端分页后总数来自 `X-Total-Count`（筛选后的全量，不是本页行数）；
  // 原先只有"最近 200 条"，页码靠客户端切片——第 201 条起的老预约既看不到也翻不到。
  const [total, setTotal] = useState(0);
  // P2-11（第九轮审查）：取数失败不许渲染成空表（预约页空表 = "没人预约"的语义结论）
  const [listError, setListError] = useState("");
  // 2026-12-07：馆员代客取消预约（原因必填、通知家长）
  const [cancelTarget, setCancelTarget] = useState<ReservationItem | null>(null);
  const [cancelReason, setCancelReason] = useState("");
  const [cancelBusy, setCancelBusy] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    apiListReservations(status || undefined, keyword || undefined, page, pageSize)
      .then((r) => {
        setItems(r.items ?? []);
        setTotal(r.total ?? (r.items?.length ?? 0));
        setListError("");
      })
      .catch((e: Error) => setListError(e.message || "预约列表加载失败"))
      .finally(() => setLoading(false));
  }, [status, keyword, page, pageSize, message]);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    if (!kwDebounceReady.current) { kwDebounceReady.current = true; return; }
    const timer = window.setTimeout(() => {
      setKeyword(kwInput);
      setPage(1);
    }, 300);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kwInput]);

  const onCheckout = (r: ReservationItem) => {
    modal.confirm({
      title: "核销预约转借阅",
      content: `${r.child_name} 预约的《${r.book_title}》：核销后立即登记借出（走标准借书校验：额度/押金/同书未还）。`,
      okText: "核销借出",
      cancelText: "取消",
      onOk: async () => {
        try {
          const res = await apiCheckoutReservation(r.id);
          message.success(`已借出，应还日期 ${res.due_at.slice(0, 10)}`);
          load();
        } catch (e) {
          message.error((e as Error).message);
        }
      },
    });
  };

  const submitCancel = async () => {
    if (!cancelTarget) return;
    const reason = cancelReason.trim();
    if (!reason) {
      message.warning("请填写取消原因（家长可见）");
      return;
    }
    setCancelBusy(true);
    try {
      await apiCancelReservation(cancelTarget.id, reason);
      message.success("预约已取消，家长已收到通知");
      setCancelTarget(null);
      setCancelReason("");
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setCancelBusy(false);
    }
  };

  return (
    <div>
      <PageHead
        title="预约管理"
        desc={`家长在小程序发起预约后，副本锁定 ${cfgNum(configs, "reservation_hours", 72)} 小时；到店取书时在此核销转借阅。`}
      />
      <ListCard
        title="预约单"
        count={`共 ${total} 条`}
        filter={
          <Space>
            <Input.Search
          placeholder="搜孩子名 / 家长名 / 手机号" allowClear style={{ width: 240 }}
          value={kwInput}
          onChange={(e) => setKwInput(e.target.value)}
          onSearch={(v) => { setKwInput(v); setKeyword(v); setPage(1); }}
        />
        <Select
          placeholder="预约状态" style={{ width: 140 }} value={status}
          onChange={(v) => { setStatus(v ?? ""); setPage(1); }}
          // B7（插修5）：头插「全部」空串口径（A4 订单页先例，替 allowClear）
          options={[{ value: "", label: "全部" },
            ...Object.entries(STATUS_LABEL).map(([value, label]) => ({ value, label }))]}
        />
          </Space>
        }
      >
      {listError && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {listError} · 本次刷新失败：列表可能不是最新的（不代表没有预约单）——请重试
          <Typography.Link onClick={load} style={{ marginLeft: 8 }}>重试</Typography.Link>
        </Typography.Text>
      )}
      <Table<ReservationItem> locale={{ emptyText: listError ? null : <PaintEmpty character="bear" /> }}
        rowKey="id" loading={loading} dataSource={items} size="middle"
        pagination={false}
        columns={[
          { title: "孩子", dataIndex: "child_name", width: 90 },
          {
            title: "家长", key: "parent", width: 140, render: (_, r) => (
              <div>
                <div>{r.parent_name}</div>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>{r.parent_phone}</Typography.Text>
              </div>
            ),
          },
          { title: "书名", dataIndex: "book_title", width: 170, ellipsis: true },
          { title: "副本ID", dataIndex: "copy_id", width: 70 },
          {
            title: "状态", key: "status", width: 104, render: (_, r) => (
              <Tag color={STATUS_COLOR[r.status]}>
                {r.expired && r.status === "active" ? "已超时（待释放）" : STATUS_LABEL[r.status] ?? r.status}
              </Tag>
            ),
          },
          { title: "预约时间", dataIndex: "created_at", width: 138, render: fmtDateTime },
          { title: "锁定截止", dataIndex: "expires_at", width: 138, render: fmtDateTime },
          {
            title: "操作", key: "op", width: 178, fixed: "right" as const, render: (_, r) => (
              r.status === "active" ? (
                <Space size={0}>
                  {!r.expired && (
                    <Button type="link" size="small" onClick={() => onCheckout(r)}>核销借出</Button>
                  )}
                  {/* 2026-12-07：小程序能取消，后台必须配套（超时的 active 也可由馆员直接取消） */}
                  <Button type="link" size="small" danger onClick={() => setCancelTarget(r)}>取消预约</Button>
                </Space>
              ) : <span>—</span>
            ),
          },
        ]}
       scroll={{ x: "100%" }}/>
          <PaintHScrollbar auto />
        <PaintPagination current={page} pageSize={pageSize} total={total} onChange={onPageChange} maxPageSize={200} />
      </ListCard>

      <Modal
        title="取消预约"
        open={!!cancelTarget}
        onOk={submitCancel}
        confirmLoading={cancelBusy}
        okText="确认取消"
        okButtonProps={{ danger: true }}
        cancelText="返回"
        onCancel={() => {
          setCancelTarget(null);
          setCancelReason("");
        }}
      >
        <Typography.Paragraph type="secondary">
          {cancelTarget
            ? `${cancelTarget.child_name} 预约的《${cancelTarget.book_title}》：取消后立即释放锁定副本，并给家长发一条站内信。`
            : ""}
        </Typography.Paragraph>
        <Input.TextArea
          rows={3}
          maxLength={200}
          showCount
          placeholder="取消原因（必填，家长可见）"
          value={cancelReason}
          onChange={(e) => setCancelReason(e.target.value)}
        />
      </Modal>
    </div>
  );
}
