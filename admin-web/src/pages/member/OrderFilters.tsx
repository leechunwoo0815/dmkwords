// 订单筛选条（批 274）— 会员管理 · 订单 tab
//
// 甲方现场：只能按订单号/备注 + 状态筛，想看"某个孩子的单"要肉眼翻页。
// 这里补：孩子/家长联想、类型、收款方式、下单日期区间、快捷视图。
// 快捷视图 = 把常用组合固化成 chips（计数来自 `/orders/counts`，与列表同一筛选实现）。
import { useEffect, useRef, useState, type ReactNode } from "react";
import dayjs, { type Dayjs } from "dayjs";
import { DatePicker, Input, Select, Space, Tag } from "antd";
import FilterChips from "../../components/FilterChips";

import { apiListChildren } from "../../api/members";
import { PAY_METHOD_OPTIONS } from "../../constants/pay";
import { createLatestRequest } from "../../utils/latestRequest";
import { ORDER_STATUS_LABEL, ORDER_TYPE_LABEL } from "./memberMeta";

export type OrderQuickView = "all" | "pending" | "refund_in_flight" | "today" | "refunded";

export interface OrderFilterState {
  child_id?: number;
  child_label?: string;
  status?: string;
  order_type?: string;
  pay_method?: string;
  date_from?: string;
  date_to?: string;
  refund_status?: string;
  keyword?: string;
  quick: OrderQuickView;
}

export const EMPTY_ORDER_FILTER: OrderFilterState = { quick: "all" };

export interface OrderCounts {
  pending_manual_confirm: number | null;
  total: number | null;
  /** 批 274 快捷视图计数（与列表同一筛选实现） */
  today_new: number | null;
  refund_in_flight: number | null;
  refunded: number | null;
  today?: string;
}

/** 取数失败/未取到：label 显示「—」而非 0（同仓"失败不假 0"范式） */
export const UNKNOWN_ORDER_COUNTS: OrderCounts = {
  pending_manual_confirm: null,
  total: null,
  today_new: null,
  refund_in_flight: null,
  refunded: null,
  today: "",
};

export default function OrderFilters({
  value,
  onChange,
  counts,
  extra,
}: {
  value: OrderFilterState;
  onChange: (next: OrderFilterState) => void;
  /** 第一行末尾的附加操作（如「导出 Excel」），避免单独占一行 */
  extra?: ReactNode;
  counts: {
    pending_manual_confirm: number | null;
    today_new: number | null;
    refund_in_flight: number | null;
    refunded: number | null;
    today?: string;
  };
}) {
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState(false);
  const [options, setOptions] = useState<{ value: number; label: string }[]>([]);
  const searchTimer = useRef<number>();
  const searchSeq = useRef(createLatestRequest());
  // 批 285（七维 P2 + 批 279 挂账）：联想搜索 300ms 防抖 + 请求序号（旧响应不得覆盖新结果）
  useEffect(() => () => window.clearTimeout(searchTimer.current), []);

  const patch = (p: Partial<OrderFilterState>) => onChange({ ...value, ...p });

  // 应用视图 / 点「全部」时日期要跟着 state 走；RangePicker 不传 value 会永远显示旧日期
  const dateValue: [Dayjs | null, Dayjs | null] | null =
    value.date_from || value.date_to
      ? [value.date_from ? dayjs(value.date_from) : null, value.date_to ? dayjs(value.date_to) : null]
      : null;
  // 视图回填的 child_id 不一定在当前联想结果里：补一个带 label 的选项，避免 Select 只显示数字
  const childOptions =
    value.child_id && !options.some((o) => o.value === value.child_id)
      ? [
          { value: value.child_id, label: value.child_label ?? `孩子 #${value.child_id}` },
          ...options,
        ]
      : options;

  const searchChild = (keyword: string) => {
    window.clearTimeout(searchTimer.current);
    if (!keyword.trim()) return;
    const term = keyword.trim();
    searchTimer.current = window.setTimeout(() => {
      const token = searchSeq.current.begin();
      setSearching(true);
      setSearchError(false);
      apiListChildren({ page: 1, page_size: 10, keyword: term })
        .then((r) => {
          if (!searchSeq.current.isLatest(token)) return;
          setOptions(
            (r.items ?? []).map((c) => ({
              value: c.id,
              label: `${c.name}（${c.parent_name ?? ""} ${c.parent_phone ?? ""}）`,
            })),
          );
          setSearchError(false);
        })
        .catch(() => {
          if (!searchSeq.current.isLatest(token)) return;
          // 批 283（七维 P2）：原实现只有 finally，500/断网被当成"查无此孩"且 unhandled rejection。
          setOptions([]);
          setSearchError(true);
        })
        .finally(() => {
          if (searchSeq.current.isLatest(token)) setSearching(false);
        });
    }, 300);
  };

  return (
    <Space direction="vertical" size={8} style={{ marginBottom: 12, width: "100%" }}>
      <Space wrap>
        <Select
          showSearch
          allowClear
          loading={searching}
          placeholder="按孩子/家长姓名、手机号搜"
          style={{ width: 280 }}
          value={value.child_id}
          filterOption={false}
          onSearch={searchChild}
          onChange={(id, option) => {
            const label = Array.isArray(option) ? undefined : (option as { label?: string })?.label;
            patch({ child_id: id ?? undefined, child_label: id ? label : undefined });
          }}
          options={childOptions}
          notFoundContent={searchError ? "搜索失败，请重试" : undefined}
        />
        <Select
          allowClear
          placeholder="订单类型"
          style={{ width: 130 }}
          value={value.order_type}
          onChange={(v) => patch({ order_type: v })}
          options={Object.entries(ORDER_TYPE_LABEL).map(([value, label]) => ({ value, label }))}
        />
        <Select
          allowClear
          placeholder="订单状态"
          style={{ width: 140 }}
          value={value.status}
          onChange={(v) =>
            patch({ status: v, refund_status: undefined, quick: "all" })
          }
          options={Object.entries(ORDER_STATUS_LABEL).map(([value, label]) => ({ value, label }))}
        />
        <Select
          allowClear
          placeholder="收款方式"
          style={{ width: 120 }}
          value={value.pay_method}
          onChange={(v) => patch({ pay_method: v })}
          // 批 290C（P1-14 / S629）：复用 constants/pay 的完整清单（含 alipay/card/wechat）
          options={PAY_METHOD_OPTIONS}
        />
        <DatePicker.RangePicker
          value={dateValue}
          placeholder={["下单起", "下单止"]}
          onChange={(v) =>
            patch({
              date_from: v?.[0] ? v[0].format("YYYY-MM-DD") : undefined,
              date_to: v?.[1] ? v[1].format("YYYY-MM-DD") : undefined,
              quick: "all",
            })
          }
        />
        <Input.Search
          key={value.keyword ?? ""}
          allowClear
          placeholder="订单号 / 备注"
          style={{ width: 200 }}
          defaultValue={value.keyword}
          onChange={(e) => {
            if (e.target.value === "") patch({ keyword: undefined });
          }}
          onSearch={(v) => patch({ keyword: v || undefined })}
        />
        {value.child_id ? (
          <Tag closable onClose={() => patch({ child_id: undefined, child_label: undefined })}>
            仅看：{value.child_label ?? `孩子 #${value.child_id}`}
          </Tag>
        ) : null}
        {extra}
      </Space>
      <FilterChips
        label="快捷筛选："
        value={value.quick}
        onChange={(key) => {
          if (key === "all") {
            onChange({ ...EMPTY_ORDER_FILTER });
            return;
          }
          const map: Record<string, Partial<OrderFilterState>> = {
            pending: { quick: "pending", status: "pending_manual_confirm", refund_status: undefined },
            refund_in_flight: { quick: "refund_in_flight", status: undefined, refund_status: "in_flight" },
            today: { quick: "today", status: undefined, refund_status: undefined },
            refunded: { quick: "refunded", status: "refunded", refund_status: undefined },
          };
          patch(map[key] ?? {});
        }}
        options={[
          { key: "all", label: "全部" },
          { key: "pending", label: "待确认收款", count: counts.pending_manual_confirm },
          { key: "refund_in_flight", label: "退款在途", count: counts.refund_in_flight },
          { key: "today", label: "今日新单", count: counts.today_new },
          { key: "refunded", label: "已退款", count: counts.refunded },
        ]}
      />
    </Space>
  );
}
