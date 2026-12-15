// 退会台账表格（第两百一十三批：从 RefundCenter.tsx 抽出）
//
// R4 联动单语义在这里：`source !== "normal"` 的退会单只能「查看详情」（只读结算明细），
// 绝不给通过/拒绝——它由退款/转让流程驱动。
import { Button, Space, Table, Tag, Tooltip, Typography } from "antd";

import type { WithdrawalItem } from "../../api/refunds";
import PaintEmpty from "../../components/PaintEmpty";
import PaintPagination from "../../components/PaintPagination";
import { PaintHScrollbar } from "../../components/PaintHScrollbar";
import { STATUS_COLOR, STATUS_LABEL, STATUS_TOOLTIP, type TabPager } from "./meta";

export interface WithdrawalsTabProps {
  items: WithdrawalItem[];
  loading: boolean;
  error: string;
  highlightId: number | null;
  pager: TabPager;
  onRetry: () => void;
  onAskReview: (kind: "withdrawal", id: number, approve: boolean, title: string, content: string) => void;
  onOpenLink: (r: WithdrawalItem) => void;
}

export function WithdrawalsTab({
  items,
  loading,
  error,
  highlightId,
  pager,
  onRetry,
  onAskReview,
  onOpenLink,
}: WithdrawalsTabProps) {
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
      <Table<WithdrawalItem>
        loading={loading}
        locale={{ emptyText: error ? null : <PaintEmpty character="cat" /> }}
        rowKey="id"
        rowClassName={(r) => (r.id === highlightId ? "wm13-highlight-row" : "")}
        dataSource={items}
        size="middle"
        pagination={false}
        columns={[
          { title: "孩子", dataIndex: "child_name", width: 90 },
          { title: "当前状态", dataIndex: "member_status", width: 90 },
          { title: "退会原因", dataIndex: "reason", width: 160, ellipsis: true },
          {
            title: "状态",
            dataIndex: "status",
            width: 140,
            render: (s, r) => (
              <>
                <Tooltip title={STATUS_TOOLTIP[s]}>
                  <Tag color={STATUS_COLOR[s]}>{STATUS_LABEL[s] ?? s}</Tag>
                </Tooltip>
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
            width: 220,
            fixed: "right" as const,
            render: (_, r) => {
              if (r.status !== "applying") return <span>—</span>;
              // R4：联动退会单（退款/转让驱动）灰态语义——超管仅"查看详情"
              //（settle-preview 只读，无通过/拒绝）；直接退会单保持审核按钮
              if (r.source && r.source !== "normal") {
                return (
                  <Button size="small" onClick={() => onOpenLink(r)}>
                    查看详情
                  </Button>
                );
              }
              return (
                <Space>
                  <Button
                    type="primary"
                    size="small"
                    onClick={() =>
                      onAskReview(
                        "withdrawal",
                        r.id,
                        true,
                        "通过退会",
                        `${r.child_name}：退会后转为 withdrawn，自动发起押金退款（退可用余额）`,
                      )
                    }
                  >
                    通过
                  </Button>
                  <Button
                    size="small"
                    danger
                    onClick={() =>
                      onAskReview("withdrawal", r.id, false, "拒绝退会", `${r.child_name}：拒绝后解锁，家长可再次申请`)
                    }
                  >
                    拒绝
                  </Button>
                </Space>
              );
            },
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
