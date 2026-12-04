// 转让台账表格（第两百一十三批：从 RefundCenter.tsx 抽出）
import { Button, Space, Table, Tag, Typography } from "antd";

import type { TransferItem } from "../../api/refunds";
import PaintEmpty from "../../components/PaintEmpty";
import PaintPagination from "../../components/PaintPagination";
import { PaintHScrollbar } from "../../components/PaintHScrollbar";
import { STATUS_COLOR, STATUS_LABEL, type TabPager } from "./meta";

export interface TransfersTabProps {
  items: TransferItem[];
  loading: boolean;
  error: string;
  highlightId: number | null;
  pager: TabPager;
  onRetry: () => void;
  onAskReview: (kind: "transfer", id: number, approve: boolean, title: string, content: string) => void;
}

export function TransfersTab({ items, loading, error, highlightId, pager, onRetry, onAskReview }: TransfersTabProps) {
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
      <Table<TransferItem>
        loading={loading}
        locale={{ emptyText: error ? null : <PaintEmpty character="cat" /> }}
        rowKey="id"
        rowClassName={(r) => (r.id === highlightId ? "wm13-highlight-row" : "")}
        dataSource={items}
        size="middle"
        pagination={false}
        columns={[
          { title: "转出方", dataIndex: "source_name", width: 90 },
          { title: "受让方", dataIndex: "target_name", width: 90 },
          {
            title: "状态",
            dataIndex: "status",
            width: 80,
            render: (s, r) => (
              <>
                <Tag color={STATUS_COLOR[s]}>{STATUS_LABEL[s] ?? s}</Tag>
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
          { title: "审核截止", dataIndex: "expires_at", width: 140, render: (v) => v.replace("T", " ").slice(0, 19) },
          { title: "申请时间", dataIndex: "created_at", width: 140, render: (v) => v.replace("T", " ").slice(0, 19) },
          {
            title: "操作",
            key: "op",
            width: 220,
            fixed: "right" as const,
            render: (_, r) =>
              r.status === "pending" ? (
                <Space>
                  <Button
                    type="primary"
                    size="small"
                    onClick={() =>
                      onAskReview(
                        "transfer",
                        r.id,
                        true,
                        "通过转让",
                        `${r.source_name} → ${r.target_name}：转出方退会（年费不退）+ 押金退款自动发起；受让方转正式会员并继承到期日；词数/等级/积分各是各的`,
                      )
                    }
                  >
                    通过
                  </Button>
                  <Button
                    size="small"
                    danger
                    onClick={() =>
                      onAskReview("transfer", r.id, false, "拒绝转让", `${r.source_name} → ${r.target_name}：拒绝后双方解锁`)
                    }
                  >
                    拒绝
                  </Button>
                </Space>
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
