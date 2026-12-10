// 订单筛选条（批 274）— 会员管理 · 订单 tab
//
// 甲方现场：只能按订单号/备注 + 状态筛，想看"某个孩子的单"要肉眼翻页。
// 这里补：孩子/家长联想、类型、收款方式、下单日期区间、快捷视图。
// 快捷视图 = 把常用组合固化成 chips（计数来自 `/orders/counts`，与列表同一筛选实现）。
import { useState } from "react";
import { DatePicker, Input, Select, Space, Tag, Typography } from "antd";

import { apiListChildren } from "../../api/members";
import { ORDER_STATUS_LABEL, ORDER_TYPE_LABEL } from "./memberMeta";

export const PAY_METHOD_LABEL: Record<string, string> = {
  scan: "扫码",
  transfer: "转账",
  cash: "现金",
  wechat: "微信支付",
};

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

export default function OrderFilters({
  value,
  onChange,
  counts,
}: {
  value: OrderFilterState;
  onChange: (next: OrderFilterState) => void;
  counts: {
    pending_manual_confirm: number | null;
    today_new: number | null;
    refund_in_flight: number | null;
  };
}) {
  const [searching, setSearching] = useState(false);
  const [options, setOptions] = useState<{ value: number; label: string }[]>([]);

  const patch = (p: Partial<OrderFilterState>) => onChange({ ...value, ...p });

  const searchChild = async (keyword: string) => {
    if (!keyword.trim()) return;
    setSearching(true);
    try {
      const r = await apiListChildren({ page: 1, page_size: 10, keyword: keyword.trim() });
      setOptions(
        (r.items ?? []).map((c) => ({
          value: c.id,
          label: `${c.name}（${c.parent_name ?? ""} ${c.parent_phone ?? ""}）`,
        })),
      );
    } finally {
      setSearching(false);
    }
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
          options={options}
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
          onChange={(v) => patch({ status: v, quick: v ? "all" : value.quick })}
          options={Object.entries(ORDER_STATUS_LABEL).map(([value, label]) => ({ value, label }))}
        />
        <Select
          allowClear
          placeholder="收款方式"
          style={{ width: 120 }}
          value={value.pay_method}
          onChange={(v) => patch({ pay_method: v })}
          options={Object.entries(PAY_METHOD_LABEL).map(([value, label]) => ({ value, label }))}
        />
        <DatePicker.RangePicker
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
          allowClear
          placeholder="订单号 / 备注"
          style={{ width: 200 }}
          defaultValue={value.keyword}
          onSearch={(v) => patch({ keyword: v || undefined })}
        />
        {value.child_id ? (
          <Tag closable onClose={() => patch({ child_id: undefined, child_label: undefined })}>
            仅看：{value.child_label ?? `孩子 #${value.child_id}`}
          </Tag>
        ) : null}
      </Space>
      <Space wrap>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          快捷视图：
        </Typography.Text>
        <Tag.CheckableTag checked={value.quick === "all"} onChange={() => onChange({ ...EMPTY_ORDER_FILTER })}>
          全部
        </Tag.CheckableTag>
        <Tag.CheckableTag
          checked={value.quick === "pending"}
          onChange={() =>
            patch({ quick: "pending", status: "pending_manual_confirm", refund_status: undefined })
          }
        >
          待确认收款 {counts.pending_manual_confirm ?? "—"}
        </Tag.CheckableTag>
        <Tag.CheckableTag
          checked={value.quick === "refund_in_flight"}
          onChange={() =>
            patch({ quick: "refund_in_flight", status: undefined, refund_status: "in_flight" })
          }
        >
          退款在途 {counts.refund_in_flight ?? "—"}
        </Tag.CheckableTag>
        <Tag.CheckableTag
          checked={value.quick === "today"}
          onChange={() => patch({ quick: "today", status: undefined, refund_status: undefined })}
        >
          今日新单 {counts.today_new ?? "—"}
        </Tag.CheckableTag>
        <Tag.CheckableTag
          checked={value.quick === "refunded"}
          onChange={() => patch({ quick: "refunded", status: "refunded", refund_status: undefined })}
        >
          已退款
        </Tag.CheckableTag>
      </Space>
    </Space>
  );
}
