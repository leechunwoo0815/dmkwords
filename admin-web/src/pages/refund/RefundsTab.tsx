// 退款台账表格（第两百一十三批：从 RefundCenter.tsx 抽出）
//
// 只渲染；通过/拒绝/执行/查单全部回调父页（资金动作留在 RefundCenter，便于单点审查）。
import { Button, Space, Table, Tag, Typography } from "antd";

import type { RefundRequestItem } from "../../api/refunds";
import PaintEmpty from "../../components/PaintEmpty";
import PaintPagination from "../../components/PaintPagination";
import { PaintHScrollbar } from "../../components/PaintHScrollbar";
import { payMethodLabel } from "../../constants/pay";
import { KIND_LABEL, ORDER_TYPE_LABEL, STATUS_COLOR, STATUS_LABEL, type TabPager } from "./meta";

export interface RefundsTabProps {
  items: RefundRequestItem[];
  loading: boolean;
  error: string;
  highlightId: number | null;
  pager: TabPager;
  queryingId: number | null;
  onRetry: () => void;
  onAskReview: (kind: "refund", id: number, approve: boolean, title: string, content: string) => void;
  onAskExecute: (r: RefundRequestItem) => void;
  onAskAbandon: (r: RefundRequestItem) => void;
  onQueryGateway: (id: number) => void;
}

export function RefundsTab({
  items,
  loading,
  error,
  highlightId,
  pager,
  queryingId,
  onRetry,
  onAskReview,
  onAskExecute,
  onAskAbandon,
  onQueryGateway,
}: RefundsTabProps) {
  return (
    <>
      {error && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {error} · 列表未加载，不代表没有待办——请重试
          <Typography.Link onClick={onRetry} style={{ marginLeft: 8 }}>
            重试
          </Typography.Link>
        </Typography.Text>
      )}
      <Table<RefundRequestItem>
        loading={loading}
        locale={{ emptyText: error ? null : <PaintEmpty character="cat" /> }}
        rowKey="id"
        rowClassName={(r) => (r.id === highlightId ? "wm13-highlight-row" : "")}
        dataSource={items}
        size="middle"
        pagination={false}
        columns={[
          { title: "类型", dataIndex: "kind", width: 84, render: (k) => KIND_LABEL[k] ?? k },
          { title: "孩子", dataIndex: "child_name", width: 80 },
          {
            title: "关联",
            key: "rel",
            width: 140,
            ellipsis: true,
            render: (_, r) =>
              r.order_no ? (
                <div>
                  <Typography.Text code style={{ fontSize: 12 }}>
                    {r.order_no}
                  </Typography.Text>
                  <div style={{ fontSize: 12, color: "var(--color-text-secondary)" }}>
                    {ORDER_TYPE_LABEL[r.order_type ?? ""] ?? r.order_type}
                    {r.pay_method ? ` · ${payMethodLabel(r.pay_method)}` : ""}
                  </div>
                </div>
              ) : (
                "押金账户"
              ),
          },
          {
            title: "金额 / 渠道",
            dataIndex: "amount",
            width: 110,
            render: (v, r) => (
              <>
                <Typography.Text strong>￥{Number(v).toLocaleString()}</Typography.Text>
                <div style={{ marginTop: 2 }}>
                  {r.refund_channel === "wechat" ? <Tag color="processing">微信原路</Tag> : <Tag>线下打款</Tag>}
                </div>
              </>
            ),
          },
          { title: "家长原因", dataIndex: "reason", width: 140, ellipsis: true },
          {
            title: "状态",
            dataIndex: "status",
            width: 140,
            render: (s, r) => (
              <>
                <Tag color={STATUS_COLOR[s]}>{STATUS_LABEL[s] ?? s}</Tag>
                {r.gateway_unknown_at ? <Tag color="warning">结果未知</Tag> : null}
                {r.review_remark ? (
                  <Typography.Text
                    type="secondary"
                    title={r.review_remark}
                    style={{
                      display: "block",
                      fontSize: 12,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {r.review_remark}
                  </Typography.Text>
                ) : null}
              </>
            ),
          },
          { title: "申请时间", dataIndex: "created_at", width: 140, render: (v) => v.replace("T", " ").slice(0, 19) },
          {
            title: "操作",
            key: "op",
            width: 160,
            fixed: "right" as const,
            render: (_, r) =>
              r.status === "pending" ? (
                <Space>
                  <Button
                    type="primary"
                    size="small"
                    onClick={() =>
                      onAskReview("refund", r.id, true, "通过退款", `${r.child_name} · ￥${r.amount}（${KIND_LABEL[r.kind]}）`)
                    }
                  >
                    通过
                  </Button>
                  <Button
                    size="small"
                    danger
                    onClick={() =>
                      onAskReview("refund", r.id, false, "拒绝退款", `${r.child_name} · ￥${r.amount}（${KIND_LABEL[r.kind]}）`)
                    }
                  >
                    拒绝
                  </Button>
                </Space>
              ) : r.status === "approved" || r.status === "failed" ? (
                <Space>
                  <Button type="primary" size="small" onClick={() => onAskExecute(r)}>
                    {r.status === "failed" ? "重试执行" : "执行退款"}
                  </Button>
                  {/* X-04：只有「押金类 + 执行失败」可废弃（钱没出去 → 押金复位）；订单类失败仍走重试/审核 */}
                  {r.status === "failed" && r.kind === "deposit" ? (
                    <Button size="small" danger type="link" onClick={() => onAskAbandon(r)}>
                      废弃
                    </Button>
                  ) : null}
                </Space>
              ) : r.status === "processing" && r.refund_channel === "wechat" ? (
                // WM12-C：执行中的线上退款 → 可查单确认微信侧结果（未知态必须查单才能重试）
                <Button size="small" loading={queryingId === r.id} onClick={() => onQueryGateway(r.id)}>
                  查单
                </Button>
              ) : (
                <span>—</span>
              ),
          },
        ]}
        scroll={{ x: "100%" }}
      />
      <PaintHScrollbar auto />
      <PaintPagination
        current={pager.current}
        pageSize={pager.pageSize}
        total={pager.total ?? items.length}
        onChange={pager.onChange}
        listLimit={pager.limit}
      />
    </>
  );
}
