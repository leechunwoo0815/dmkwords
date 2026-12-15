// 会员管理三张表的列定义（第两百一十一批：从 MemberManage.tsx 抽出）
//
// 只做渲染，不取数：所有动作以回调注入（父页负责 API、toast 与列表刷新）。
// 订单操作列仍**只由** `utils/orderActions.ts` 的矩阵决定——押金单永不出现退款。
import { Button, Popconfirm, Space, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import type { TableProps } from "antd";

import type { Child, Order, ParentRow } from "../../api/members";
import { orderActions } from "../../utils/orderActions";
import { payMethodLabel } from "../../constants/pay";
import { MEMBER_COLOR, MEMBER_LABEL, ORDER_STATUS_LABEL, ORDER_TYPE_LABEL, archiveAccessAllowed } from "./memberMeta";

type Cols<T> = NonNullable<TableProps<T>["columns"]>;

export interface ChildColumnHandlers {
  onCreateOrder: (r: Child) => void;
  onMarkPendingEvaluation: (r: Child) => void;
  onEvaluateApprove: (r: Child) => void;
  onOpenReadingProfile: (r: Child) => void;
  onOpenObservation: (r: Child) => void;
  onEditChild: (r: Child) => void;
  onDeleteChild: (r: Child) => Promise<void> | void;
  /** 批 274：点姓名打开档案抽屉 */
  onOpenProfile: (r: Child) => void;
  /** 批 274：归档 / 恢复（有订单也能用；原因在弹窗里填） */
  onArchiveChild: (r: Child) => void;
  onUnarchiveChild: (r: Child) => void;
  /** 批 281：软删孩子恢复（已删除视图） */
  onRestoreChild: (r: Child) => void;
  deletedView?: boolean;
}

export function childColumns(h: ChildColumnHandlers): Cols<Child> {
  const archiveTip = (r: Child) =>
    archiveAccessAllowed(r)
      ? undefined
      : `未入会/已过期/已退会不开放（当前：${MEMBER_LABEL[r.member_status] ?? r.member_status}）`;

  return [
    // fix33 R4：头像列（与建档/编辑弹窗同源，走 public/avatars 本地资产零 token）
    {
      title: "头像",
      key: "avatar",
      width: 56,
      render: (_, r) =>
        r.avatar ? (
          <img
            src={`/avatars/${r.avatar}.png`}
            alt={r.avatar}
            width={32}
            height={32}
            style={{ borderRadius: "50%", display: "block" }}
          />
        ) : (
          <Typography.Text type="secondary">—</Typography.Text>
        ),
    },
    {
      title: "孩子",
      key: "child",
      width: 160,
      render: (_, r) => (
        <div>
          <div>
            {/* 批 274：姓名可点 → 档案抽屉（订单/押金/借阅/阅读/时间线） */}
            <Typography.Link onClick={() => h.onOpenProfile(r)}>{r.name}</Typography.Link>
            {r.english_name ? `（${r.english_name}）` : ""}
            {r.is_archived ? (
              <Tag style={{ marginLeft: 6 }} color="default">
                已归档
              </Tag>
            ) : null}
            {/* 批 276：资料缺失要"看得出缺哪项"——只给一个总数，运营点进来还是不知道问题在哪 */}
            {!r.birthday || r.gender == null ? (
              <Tooltip title="点击打开编辑，补全生日 / 性别">
                <Tag
                  style={{ marginLeft: 6, cursor: "pointer" }}
                  color="warning"
                  onClick={() => h.onEditChild(r)}
                >
                  缺{[!r.birthday ? "生日" : "", r.gender == null ? "性别" : ""]
                    .filter(Boolean)
                    .join("/")}
                </Tag>
              </Tooltip>
            ) : null}
          </div>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {r.grade || "—"}
            {r.ar_level ? ` · AR ${r.ar_level}` : ""}
          </Typography.Text>
        </div>
      ),
    },
    {
      title: "家长",
      key: "parent",
      width: 150,
      render: (_, r) => (
        <div>
          <div>{r.parent_name}</div>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {r.parent_phone}
          </Typography.Text>
        </div>
      ),
    },
    { title: "性别", dataIndex: "gender", width: 56, render: (g) => (g === 1 ? "男" : g === 2 ? "女" : "—") },
    {
      // 批 277：生日必须有可见列——只在行内写「缺生日」却不给入口，运营不知道怎么补
      title: "生日",
      dataIndex: "birthday",
      width: 112,
      render: (v: string | null, r) =>
        v ? (
          dayjs(v).format("YYYY-MM-DD")
        ) : (
          <Tag color="warning" style={{ cursor: "pointer" }} onClick={() => h.onEditChild(r)}>
            未填 · 去补
          </Tag>
        ),
    },
    // 年级 / AR 已并入「孩子」列副行（同一份数据展示两次＝浪费横向空间）
    {
      title: "会员状态",
      dataIndex: "member_status",
      width: 100,
      render: (s: string) => <Tag color={MEMBER_COLOR[s]}>{MEMBER_LABEL[s] ?? s}</Tag>,
    },
    {
      title: "会员期限",
      dataIndex: "member_expire",
      width: 160,
      render: (v, r) => {
        // 开始/到期合到一列：上行到期（逾期红、7 天内黄），下行开始（弱化）
        const start = r.member_start ? <div className="cell-sub">起 {r.member_start}</div> : null;
        if (!v) return <>{start ?? "—"}</>;
        const expireMs = new Date(String(v).replace(/-/g, "/")).getTime();
        const days = Math.ceil((expireMs - Date.now()) / 86400000);
        if (days < 0) {
          return (
            <>
              <span style={{ color: "var(--color-danger)", fontWeight: 600 }}>
                {v} · 已过期 {-days} 天
              </span>
              {start}
            </>
          );
        }
        const soon = days <= 7;
        return (
          <>
            <span style={soon ? { color: "var(--color-warning)", fontWeight: 600 } : undefined}>
              {v} · 剩 {days} 天
            </span>
            {start}
          </>
        );
      },
    },
    {
      title: "操作",
      key: "op",
      width: 340,
      fixed: "right" as const,
      render: (_, r) =>
        h.deletedView ? (
          // 批 281（P1-2）：已删除视图只给一个出口——恢复（其余动作对软删行没有意义）
          <Space size={8}>
            <Button type="link" size="small" onClick={() => h.onRestoreChild(r)}>
              恢复
            </Button>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              已删除
            </Typography.Text>
          </Space>
        ) : (
          <Space size={0} wrap>
            <Button type="link" size="small" onClick={() => h.onCreateOrder(r)}>
              创建订单
            </Button>
            {r.member_status === "observation" && (
              <Button type="link" size="small" onClick={() => h.onMarkPendingEvaluation(r)}>
                标记待评估
              </Button>
            )}
            {r.member_status === "pending_evaluation" && (
              <Button type="link" size="small" onClick={() => h.onEvaluateApprove(r)}>
                评估通过
              </Button>
            )}
            {/* 第一百九十五批：未入会/已过期/已退会不开放（按钮置灰 + 说明原因） */}
            <Tooltip title={archiveTip(r)}>
              <span>
                <Button
                  type="link"
                  size="small"
                  disabled={!archiveAccessAllowed(r)}
                  onClick={() => h.onOpenReadingProfile(r)}
                >
                  阅读档案
                </Button>
              </span>
            </Tooltip>
            <Tooltip title={archiveTip(r)}>
              <span>
                <Button
                  type="link"
                  size="small"
                  disabled={!archiveAccessAllowed(r)}
                  onClick={() => h.onOpenObservation(r)}
                >
                  评估报告
                </Button>
              </span>
            </Tooltip>
            <Button type="link" size="small" onClick={() => h.onEditChild(r)}>
              编辑
            </Button>
            {/* 批 274：有订单 → 不能物理删，给「归档」出口（只影响管理端列表） */}
            {r.is_archived ? (
              <Button type="link" size="small" onClick={() => h.onUnarchiveChild(r)}>
                恢复
              </Button>
            ) : r.has_orders ? (
              <Tooltip title="已创建订单 → 不能物理删除；可归档收纳（不删数据）">
                <Button type="link" size="small" danger onClick={() => h.onArchiveChild(r)}>
                  归档
                </Button>
              </Tooltip>
            ) : (
              <Popconfirm
                title={`确认删除孩子 ${r.name}？`}
                okText="删除"
                okButtonProps={{ danger: true }}
                onConfirm={() => h.onDeleteChild(r)}
              >
                <Button type="link" size="small" danger>
                  删除
                </Button>
              </Popconfirm>
            )}
          </Space>
        ),
    },
  ];
}

export interface OrderColumnHandlers {
  isSuperadmin: boolean;
  onConfirmPay: (r: Order) => void;
  onCancelOrder: (r: Order) => Promise<void> | void;
  onRefund: (r: Order) => void;
  onViewRefundProgress: () => void;
  onViewTimeline: (r: Order) => void;
  onViewVoucher: (r: Order) => void;
  /** 批 274：点孩子名 → 档案抽屉（订单行直接跳"这个人"的档案） */
  onOpenChildProfile?: (childId: number) => void;
}

export function orderColumns(h: OrderColumnHandlers): Cols<Order> {
  return [
    {
      title: "订单号",
      dataIndex: "order_no",
      width: 160,
      ellipsis: true,
      render: (v) => (
        <Typography.Text code style={{ fontSize: 12 }}>
          {v}
        </Typography.Text>
      ),
    },
    {
      title: "类型",
      dataIndex: "order_type",
      width: 160,
      ellipsis: true,
      render: (t: string, r: Order) => (
        <>
          {ORDER_TYPE_LABEL[t] ?? t}
          {t === "deposit" || t === "deposit_supplement" ? (
            Number(r.deposit_refunded_amount || 0) > 0 ? (
              <Tag color="volcano" style={{ marginLeft: 4 }}>
                {r.deposit_status === "refunded" ? "押金已退" : "押金部分退"} ￥
                {Number(r.deposit_refunded_amount).toFixed(2)}
              </Tag>
            ) : null
          ) : null}
        </>
      ),
    },
    {
      title: "孩子 / 家长",
      key: "child_parent",
      width: 120,
      render: (_, r) => (
        <div>
          <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={r.child_name ?? undefined}>
            {r.child_id != null && h.onOpenChildProfile ? (
              <Typography.Link onClick={() => h.onOpenChildProfile!(r.child_id!)}>
                {r.child_name ?? "—"}
              </Typography.Link>
            ) : (
              (r.child_name ?? "—")
            )}
          </div>
          <div
            title={r.parent_name ?? undefined}
            style={{
              fontSize: 12,
              color: "var(--color-text-secondary)",
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
          >
            {r.parent_name ?? "—"}
          </div>
        </div>
      ),
    },
    {
      title: "金额 / 收款方式",
      dataIndex: "amount",
      key: "amount",
      width: 140,
      sorter: true,
      render: (v: string, r: Order) => (
        <>
          <Typography.Text strong>￥{Number(v).toLocaleString()}</Typography.Text>
          <div style={{ fontSize: 12, color: "var(--color-text-secondary)" }}>{payMethodLabel(r.pay_method)}</div>
        </>
      ),
    },
    {
      title: "状态",
      dataIndex: "status",
      width: 104,
      render: (s: string) => (
        <Tag color={s === "paid" ? "green" : s === "cancelled" ? "default" : s === "refunded" ? "volcano" : "orange"}>
          {ORDER_STATUS_LABEL[s] ?? s}
        </Tag>
      ),
    },
    {
      title: "创建时间",
      dataIndex: "create_time",
      key: "created_at",
      width: 156,
      sorter: true,
      render: (v) => String(v ?? "").slice(0, 19).replace("T", " "),
    },
    {
      title: "操作",
      key: "op",
      width: 220,
      fixed: "right" as const,
      render: (_, r) => {
        // S2 门禁矩阵（纯函数 `utils/orderActions.ts`，单测直测）：
        // 押金单永不出现「退款」；退款在途 → 查看退款进度；已退/已取消 → 查看流水。
        const acts = orderActions(r);
        return (
          <Space wrap>
            {acts.includes("confirm_pay") && (
              <Button type="link" size="small" onClick={() => h.onConfirmPay(r)}>
                确认收款
              </Button>
            )}
            {acts.includes("cancel") && (
              <Popconfirm
                title={`确认取消订单 ${r.order_no}（￥${Number(r.amount).toLocaleString()}）？取消后需重新下单`}
                okText="取消订单"
                okButtonProps={{ danger: true }}
                onConfirm={() => h.onCancelOrder(r)}
              >
                <Button type="link" size="small" danger>
                  取消
                </Button>
              </Popconfirm>
            )}
            {acts.includes("view_voucher") && (
              <Button type="link" size="small" onClick={() => h.onViewVoucher(r)}>
                查看凭证
              </Button>
            )}
            {acts.includes("refund") && h.isSuperadmin && (
              <Button type="link" size="small" danger onClick={() => h.onRefund(r)}>
                退款
              </Button>
            )}
            {acts.includes("view_refund_progress") && (
              <Button type="link" size="small" onClick={() => h.onViewRefundProgress()}>
                查看退款进度
              </Button>
            )}
            {acts.includes("view_timeline") && (
              <Button type="link" size="small" onClick={() => h.onViewTimeline(r)}>
                查看流水
              </Button>
            )}
          </Space>
        );
      },
    },
  ];
}

export interface ParentColumnHandlers {
  onAddChild: (r: ParentRow) => void;
  onEditParent: (r: ParentRow) => void;
  onDeleteParent: (r: ParentRow) => Promise<void> | void;
}

export function parentColumns(h: ParentColumnHandlers): Cols<ParentRow> {
  return [
    { title: "姓名", dataIndex: "name", width: 130 },
    { title: "手机号", dataIndex: "phone", width: 130 },
    { title: "备注", dataIndex: "remark", width: 160, ellipsis: true, render: (v) => v || "—" },
    { title: "名下孩子", dataIndex: "children_count", width: 80 },
    {
      title: "创建时间",
      dataIndex: "create_time",
      width: 140,
      render: (v) => String(v ?? "").slice(0, 19).replace("T", " "),
    },
    {
      title: "操作",
      key: "op",
      width: 230,
      fixed: "right" as const,
      render: (_, r) => (
        <Space>
          {/* 2026-11-03：家长有订单时只锁"改资料/删家长"，不锁"加孩子"—— */}
          {/* 订单守卫不该把建档入口一起关掉（甲方报障）。 */}
          <Button type="link" size="small" onClick={() => h.onAddChild(r)}>
            添加孩子
          </Button>
          <Tooltip title={r.has_orders ? "名下孩子已创建订单，禁止修改（仍可添加孩子）" : undefined}>
            <Button type="link" size="small" disabled={r.has_orders} onClick={() => h.onEditParent(r)}>
              编辑
            </Button>
          </Tooltip>
          <Popconfirm
            title={r.has_orders ? "名下孩子已创建订单，禁止删除" : `确认删除家长 ${r.name}（名下孩子一并隐藏）？`}
            okText="删除"
            okButtonProps={{ danger: true }}
            disabled={r.has_orders}
            onConfirm={() => h.onDeleteParent(r)}
          >
            <Tooltip title={r.has_orders ? "名下孩子已创建订单，禁止删除" : undefined}>
              <Button type="link" size="small" danger disabled={r.has_orders}>
                删除
              </Button>
            </Tooltip>
          </Popconfirm>
        </Space>
      ),
    },
  ];
}
