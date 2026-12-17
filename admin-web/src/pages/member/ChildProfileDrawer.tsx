// 孩子档案抽屉（批 274）— 点会员管理里的孩子姓名打开
//
// 甲方现场：看"某个孩子的所有订单"要在订单 tab 里肉眼翻页（关键词不搜孩子名）。
// 本抽屉把五个视角聚到一处：档案 / 订单 / 押金 / 借阅预约 / 阅读测验 / 操作时间线。
// 数据全部复用既有接口（只多了三个筛选参数），抽屉自身不新增后端聚合端点。
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  App as AntdApp,
  Button,
  Descriptions,
  Drawer,
  Input,
  Modal,
  Popconfirm,
  Progress,
  Select,
  Space,
  Spin,
  Table,
  Tag,
  Typography,
} from "antd";
import PageTabs from "../../components/PageTabs";
import { useImageViewer } from "../../components/PreviewImage";
import { hasPermission, useAuth } from "../../auth";
import { createLatestRequest } from "../../utils/latestRequest";
import { orderActions } from "../../utils/orderActions";

import {
  apiArchiveChild,
  apiCancelOrder,
  apiGetChild,
  apiListOrders,
  apiRefundOrder,
  apiUnarchiveChild,
  apiVoucherUrl,
  type Child,
  type Order,
} from "../../api/members";
import { apiChildCard, apiBorrowRecords, type ChildCard } from "../../api/circulation";
import { apiGetDeposit, apiGetDepositLedgers } from "../../api/deposits";
import { apiListAuditLogs } from "../../api/admin";
import { apiGetChildGrowth } from "../../api/growth";
import { apiGetChildReading } from "../../api/reservations";
import type { components } from "../../api/schema";
import { ConfirmPaymentModal, OrderTimelineModal, type ConfirmTarget } from "./OrderModals";
import { MEMBER_COLOR, MEMBER_LABEL, ORDER_STATUS_LABEL, ORDER_TYPE_LABEL } from "./memberMeta";

type Deposit = components["schemas"]["DepositResponse"];
type DepositLedger = components["schemas"]["DepositLedgerResponse"];
type Growth = components["schemas"]["ChildGrowthResponse"];
type ReadingProfile = components["schemas"]["ChildReadingProfileResponse"];
type AuditLog = components["schemas"]["AuditLogResponse"];

const ACTION_LABEL: Record<string, string> = {
  "child.create": "建档",
  "child.update_profile": "编辑档案",
  "child.delete": "删除档案",
  "child.restore": "恢复删除",
  "child.archive": "归档",
  "child.unarchive": "恢复归档",
  "child.mark_pending_evaluation": "置待评估",
  "child.evaluate_approve": "评估通过",
  "order.create": "建单",
  "order.confirm_payment": "确认收款",
  "order.cancel": "取消订单",
  "order.refund_apply": "发起退款",
  "order.confirm_payment_done": "确认收款",
  "deposit.pay": "押金收款",
  "deposit.deduct": "押金扣除",
  "deposit.create_order": "创建押金单",
  "deposit.supplement_order": "创建补缴单",
  "deposit.refund_overdraft": "押金退款超额拦截",
  "deposit_refund.reissue": "重新发起押金退款",
  "circulation.borrow": "借书",
  "circulation.return": "还书",
  "circulation.renew": "续借",
  "borrow.overdue_mark": "逾期自动标记",
  "borrow.remind": "催还",
  "reservation.cancel": "取消预约",
  "reservation.expire": "预约超时释放",
  "activity.signin": "活动签到",
  "refund.review": "退款审核",
  "refund.execute": "退款执行",
  "refund.abandon": "废弃退款单",
  "refund.gateway_submitted": "退款提交微信",
  "refund.gateway_unknown": "退款结果未知",
  "refund.gateway_queried": "退款查单",
  "parent.create": "建档家长",
  "parent.update": "编辑家长",
  "parent.delete": "删除家长",
  "withdrawal.approve": "退会审核",
  "transfer.approve": "转让审核",
};

const fen = (v?: string | null) => (v == null || v === "" ? "—" : `￥${Number(v).toFixed(2)}`);

export default function ChildProfileDrawer({
  childId,
  onClose,
  onEdit,
  onCreateOrder,
  onChanged,
}: {
  childId: number | null;
  onClose: () => void;
  onEdit: (c: Child) => void;
  onCreateOrder: (c: Child) => void;
  onChanged: () => void;
}) {
  const { message, modal } = AntdApp.useApp();
  const { permissions, user } = useAuth();
  const canAudit = hasPermission(permissions, "audit.view");
  const isSuper = user?.role === "superadmin";
  const navigate = useNavigate();
  const viewer = useImageViewer();
  const orderSeq = useRef(createLatestRequest());
  const childIdRef = useRef(childId);
  const [child, setChild] = useState<Child | null>(null);
  const [loading, setLoading] = useState(false);
  const [tab, setTab] = useState("orders");
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiveReason, setArchiveReason] = useState("");
  const [archiving, setArchiving] = useState(false);
  const [confirmOrder, setConfirmOrder] = useState<ConfirmTarget | null>(null);
  const [timelineOrder, setTimelineOrder] = useState<Order | null>(null);

  // 订单（抽屉内自带筛选/分页）
  const [orders, setOrders] = useState<Order[]>([]);
  const [orderTotal, setOrderTotal] = useState(0);
  const [orderStatus, setOrderStatus] = useState<string | undefined>();
  const [orderPage, setOrderPage] = useState(1);
  const [orderLoading, setOrderLoading] = useState(false);
  const [orderError, setOrderError] = useState("");

  const [deposit, setDeposit] = useState<Deposit | null>(null);
  const [ledgers, setLedgers] = useState<DepositLedger[]>([]);
  const [card, setCard] = useState<ChildCard | null>(null);
  const [borrowTotal, setBorrowTotal] = useState<number | null>(null);
  const [reading, setReading] = useState<ReadingProfile | null>(null);
  const [growth, setGrowth] = useState<Growth | null>(null);
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [auditError, setAuditError] = useState("");
  // 各段独立的失败态（A1：禁止"失败吞成空"——取不到就说取不到，不假装"没有数据"）
  const [errors, setErrors] = useState<Record<string, string>>({});
  const fail = (key: string, e: unknown) =>
    setErrors((s) => ({ ...s, [key]: e instanceof Error ? e.message : "加载失败" }));
  const errBanner = (key: string) =>
    errors[key] ? (
      <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
        {key} 加载失败：{errors[key]}（不代表没有记录）
      </Typography.Text>
    ) : null;

  const open = childId != null;

  useEffect(() => {
    childIdRef.current = childId;
    if (childId == null) return;
    // 切孩子先作废仍在飞的订单响应，并清空上一孩子的所有分段状态
    orderSeq.current.begin();
    setChild(null);
    setTab("orders");
    setOrderPage(1);
    setOrderStatus(undefined);
    setOrders([]);
    setOrderTotal(0);
    setOrderLoading(false);
    setOrderError("");
    setDeposit(null);
    setLedgers([]);
    setCard(null);
    setBorrowTotal(null);
    setReading(null);
    setGrowth(null);
    setLogs([]);
    setAuditError("");
    setErrors({});
    setLoading(true);
    const forChild = childId;
    apiGetChild(childId)
      .then((c) => {
        if (childIdRef.current === forChild) setChild(c);
      })
      .catch((e: Error) => {
        if (childIdRef.current === forChild) message.error(e.message);
      })
      .finally(() => {
        if (childIdRef.current === forChild) setLoading(false);
      });
  }, [childId, message]);

  const loadOrders = useCallback(() => {
    if (childId == null) return;
    const token = orderSeq.current.begin();
    setOrderLoading(true);
    apiListOrders({ child_id: childId, status: orderStatus, page: orderPage, page_size: 5 })
      .then((r) => {
        if (!orderSeq.current.isLatest(token)) return;
        setOrders(r.items ?? []);
        setOrderTotal(r.total);
        setOrderError("");
      })
      .catch((e: Error) => {
        if (!orderSeq.current.isLatest(token)) return;
        const msg = e.message || "订单加载失败";
        setOrderError(msg);
        message.error(`订单加载失败：${msg}`);
      })
      .finally(() => {
        if (orderSeq.current.isLatest(token)) setOrderLoading(false);
      });
  }, [childId, orderStatus, orderPage, message]);

  useEffect(() => {
    if (open && tab === "orders") loadOrders();
  }, [open, tab, loadOrders]);

  // 懒加载：切到哪个 tab 才拉哪个（抽屉打开不该打 5 个接口）
  useEffect(() => {
    if (!open || childId == null) return;
    const forChild = childId;
    const alive = () => childIdRef.current === forChild;
    if (tab === "deposit" && deposit === null) {
      apiGetDeposit(childId)
        .then((v) => {
          if (alive()) setDeposit(v);
        })
        .catch((e: unknown) => {
          if (alive()) fail("押金", e);
        });
      apiGetDepositLedgers(childId)
        .then((v) => {
          if (alive()) setLedgers(v);
        })
        .catch((e: unknown) => {
          if (alive()) fail("押金流水", e);
        });
    }
    if (tab === "borrow" && card === null) {
      apiChildCard(childId)
        .then((v) => {
          if (alive()) setCard(v);
        })
        .catch((e: unknown) => {
          if (alive()) fail("借阅", e);
        });
      apiBorrowRecords({ child_id: childId, page: 1, page_size: 1 })
        .then((r) => {
          if (alive()) setBorrowTotal(r.total);
        })
        .catch((e: unknown) => {
          if (alive()) fail("借阅记录", e);
        });
    }
    if (tab === "reading" && reading === null) {
      apiGetChildReading(childId)
        .then((v) => {
          if (alive()) setReading(v);
        })
        .catch((e: unknown) => {
          if (alive()) fail("阅读概览", e);
        });
      apiGetChildGrowth(childId)
        .then((v) => {
          if (alive()) setGrowth(v);
        })
        .catch((e: unknown) => {
          if (alive()) fail("成长概览", e);
        });
    }
    if (tab === "timeline" && canAudit && logs.length === 0 && !auditError) {
      // 批 290A（P0-03 / S628）：按 child_id 聚合孩子关联对象（订单/借阅/预约/押金/退款/报名）审计
      apiListAuditLogs({ page: 1, page_size: 50, child_id: childId })
        .then((r) => {
          if (alive()) setLogs(r.items ?? []);
        })
        .catch((e: Error) => {
          if (alive()) setAuditError(e.message);
        });
    }
  }, [open, childId, tab, deposit, card, reading, logs.length, auditError, canAudit]);

  const refreshAfterOrderMutation = () => {
    loadOrders();
    onChanged();
  };

  const cancelOrder = async (o: Order) => {
    try {
      await apiCancelOrder(o.id);
      message.success("订单已取消");
      refreshAfterOrderMutation();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "取消失败");
    }
  };

  const initiateRefund = (o: Order) => {
    let remark = "";
    modal.confirm({
      title: "发起退款申请（待审核）",
      content: (
        <div>
          <div style={{ marginBottom: 8 }}>
            {o.order_no} · ￥{Number(o.amount).toLocaleString()}（仅超管）
          </div>
          <div style={{ marginBottom: 8, color: "var(--color-warning)" }}>
            这里只发起申请，钱不会立即退出——需再到「退款中心」审核通过并执行。
          </div>
          <Input.TextArea
            rows={2}
            onChange={(e) => {
              remark = e.target.value;
            }}
            placeholder="退款说明（留痕）"
          />
        </div>
      ),
      okText: "发起申请",
      onOk: async () => {
        try {
          const r = await apiRefundOrder(o.id, remark || "退款执行");
          message.success(`已发起退款申请（${r?.status ?? "待审核"}）——请到「退款中心」审核执行`);
          refreshAfterOrderMutation();
        } catch (e) {
          message.error((e as Error).message);
          return Promise.reject(e);
        }
      },
    });
  };

  const doArchive = async (archived: boolean) => {
    if (childId == null) return;
    setArchiving(true);
    try {
      const fn = archived ? apiArchiveChild : apiUnarchiveChild;
      const updated = await fn(childId, archiveReason.trim());
      setChild(updated);
      setArchiveOpen(false);
      setArchiveReason("");
      message.success(archived ? "已归档（列表默认隐藏，可恢复）" : "已恢复");
      onChanged();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "操作失败");
    } finally {
      setArchiving(false);
    }
  };

  return (
    <>
    <Drawer
      open={open}
      onClose={onClose}
      width={760}
      title={
        child ? (
          <Space size={8}>
            <span>{child.name}</span>
            {child.english_name ? (
              <Typography.Text type="secondary">{child.english_name}</Typography.Text>
            ) : null}
            <Tag color={MEMBER_COLOR[child.member_status]}>
              {MEMBER_LABEL[child.member_status] ?? child.member_status}
            </Tag>
            {child.is_archived ? <Tag>已归档</Tag> : null}
          </Space>
        ) : (
          "孩子档案"
        )
      }
      extra={
        child ? (
          <Space>
            <Button onClick={() => onCreateOrder(child)}>建单</Button>
            <Button onClick={() => onEdit(child)}>编辑</Button>
            <Button
              danger={!child.is_archived}
              onClick={() => {
                setArchiveReason("");
                setArchiveOpen(true);
              }}
            >
              {child.is_archived ? "恢复归档" : "归档"}
            </Button>
          </Space>
        ) : null
      }
    >
      {loading && !child ? (
        <Spin />
      ) : child ? (
        <>
          <Descriptions size="small" column={2} bordered style={{ marginBottom: 12 }}>
            <Descriptions.Item label="家长">
              {child.parent_name} · {child.parent_phone}
            </Descriptions.Item>
            <Descriptions.Item label="会员码">{child.member_code ?? "—"}</Descriptions.Item>
            <Descriptions.Item label="年级 / AR">
              {child.grade || "—"} / {child.ar_level || "—"}
            </Descriptions.Item>
            <Descriptions.Item label="会员期限">
              {child.member_start ?? "—"} ~ {child.member_expire ?? "—"}
            </Descriptions.Item>
            <Descriptions.Item label="订单">
              {child.has_orders ? "有订单（不可物理删除，可归档）" : "无订单"}
            </Descriptions.Item>
            <Descriptions.Item label="归档">
              {child.is_archived ? `已归档 ${child.archived_at ?? ""}` : "未归档"}
            </Descriptions.Item>
            <Descriptions.Item label="资料完整度" span={2}>
              {(() => {
                const filled = [
                  Boolean(child.name),
                  child.gender != null,
                  Boolean(child.birthday),
                  Boolean(child.english_name),
                  Boolean(child.grade),
                  Boolean(child.avatar),
                ].filter(Boolean).length;
                const percent = Math.round((filled / 6) * 100);
                return (
                  <Space size={8}>
                    <Progress
                      percent={percent}
                      size="small"
                      style={{ width: 160, marginBottom: 0 }}
                      status={percent === 100 ? "success" : "normal"}
                    />
                    <Typography.Text type="secondary">
                      {filled}/6 项（姓名 / 性别 / 生日 / 英文名 / 年级 / 头像）
                      {child.birthday ? "" : " · 缺生日"}
                      {child.gender == null ? " · 缺性别" : ""}
                    </Typography.Text>
                  </Space>
                );
              })()}
            </Descriptions.Item>
          </Descriptions>

          <PageTabs
            activeKey={tab}
            onChange={setTab}
            items={[
              {
                key: "orders",
                label: `订单（${orderTotal}）`,
                children: (
                  <>
                    {errBanner("订单")}
                    {orderError ? (
                      <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
                        订单加载失败：{orderError}（不代表没有订单）
                        <Typography.Link onClick={() => loadOrders()} style={{ marginLeft: 8 }}>
                          重试
                        </Typography.Link>
                      </Typography.Text>
                    ) : null}
                    <Space style={{ marginBottom: 8 }}>
                      <Typography.Text type="secondary">状态：</Typography.Text>
                      <Select
                        size="small"
                        style={{ width: 150 }}
                        value={orderStatus ?? ""}
                        onChange={(v) => {
                          setOrderStatus(v || undefined);
                          setOrderPage(1);
                        }}
                        options={[
                          { value: "", label: "全部状态" },
                          ...Object.entries(ORDER_STATUS_LABEL).map(([value, label]) => ({
                            value,
                            label,
                          })),
                        ]}
                      />
                    </Space>
                    <Table<Order>
                      size="small"
                      rowKey="id"
                      loading={orderLoading}
                      dataSource={orders}
                      scroll={{ x: 780 }}
                      pagination={{
                        current: orderPage,
                        pageSize: 5,
                        total: orderTotal,
                        onChange: setOrderPage,
                        showSizeChanger: false,
                      }}
                      columns={[
                        { title: "订单号", dataIndex: "order_no", width: 160 },
                        {
                          title: "类型",
                          dataIndex: "order_type",
                          width: 90,
                          render: (v: string) => ORDER_TYPE_LABEL[v] ?? v,
                        },
                        { title: "金额", dataIndex: "amount", width: 90, render: fen },
                        {
                          title: "状态",
                          dataIndex: "status",
                          width: 100,
                          render: (v: string) => ORDER_STATUS_LABEL[v] ?? v,
                        },
                        { title: "下单时间", dataIndex: "created_at", width: 140 },
                        {
                          title: "操作",
                          key: "op",
                          width: 210,
                          fixed: "right" as const,
                          render: (_, r) => {
                            const acts = orderActions(r);
                            return (
                              <Space wrap size={0}>
                                {acts.includes("confirm_pay") && (
                                  <Button type="link" size="small" onClick={() => setConfirmOrder(r)}>
                                    确认收款
                                  </Button>
                                )}
                                {acts.includes("cancel") && (
                                  <Popconfirm
                                    title={`确认取消订单 ${r.order_no}？取消后需重新下单`}
                                    okText="取消订单"
                                    okButtonProps={{ danger: true }}
                                    onConfirm={() => cancelOrder(r)}
                                  >
                                    <Button type="link" size="small" danger>
                                      取消
                                    </Button>
                                  </Popconfirm>
                                )}
                                {acts.includes("refund") && isSuper && (
                                  <Button type="link" size="small" danger onClick={() => initiateRefund(r)}>
                                    退款
                                  </Button>
                                )}
                                {acts.includes("view_voucher") && (
                                  <Button
                                    type="link"
                                    size="small"
                                    onClick={() => viewer.open(apiVoucherUrl(r.id))}
                                  >
                                    查看凭证
                                  </Button>
                                )}
                                {acts.includes("view_refund_progress") && (
                                  <Button
                                    type="link"
                                    size="small"
                                    onClick={() => {
                                      onClose();
                                      navigate("/refund-center");
                                    }}
                                  >
                                    查看退款进度
                                  </Button>
                                )}
                                {acts.includes("view_timeline") && (
                                  <Button type="link" size="small" onClick={() => setTimelineOrder(r)}>
                                    查看流水
                                  </Button>
                                )}
                              </Space>
                            );
                          },
                        },
                      ]}
                    />
                  </>
                ),
              },
              {
                key: "deposit",
                label: "押金与余额",
                children: deposit === null ? (
                  <>
                    {errBanner("押金")}
                    <Typography.Text type="secondary">加载中或暂无押金记录…</Typography.Text>
                  </>
                ) : (
                  <>
                    {errBanner("押金")}
                    <Descriptions size="small" column={2} bordered>
                      <Descriptions.Item label="押金状态">{deposit.status}</Descriptions.Item>
                      <Descriptions.Item label="可退余额">{fen(deposit.available_amount)}</Descriptions.Item>
                      <Descriptions.Item label="应缴">{fen(deposit.amount)}</Descriptions.Item>
                      <Descriptions.Item label="未缴">{fen(deposit.unpaid_balance)}</Descriptions.Item>
                      <Descriptions.Item label="已扣">{fen(deposit.deducted_amount)}</Descriptions.Item>
                      <Descriptions.Item label="已补缴">{fen(deposit.supplemented_total)}</Descriptions.Item>
                    </Descriptions>
                    <Table<DepositLedger>
                      size="small"
                      rowKey="id"
                      style={{ marginTop: 12 }}
                      dataSource={ledgers.slice(0, 10)}
                      pagination={false}
                      columns={[
                        { title: "类型", dataIndex: "entry_type", width: 110 },
                        { title: "金额", dataIndex: "amount", width: 100, render: fen },
                        { title: "时间", dataIndex: "create_time", width: 150 },
                        { title: "备注", dataIndex: "remark" },
                      ]}
                    />
                  </>
                ),
              },
              {
                key: "borrow",
                label: "借阅与预约",
                children: card === null ? (
                  <>
                    {errBanner("借阅")}
                    <Typography.Text type="secondary">加载中…</Typography.Text>
                  </>
                ) : (
                  <>
                    {errBanner("借阅")}
                    <Descriptions size="small" column={3} bordered>
                      <Descriptions.Item label="在借">{card.active_borrows}</Descriptions.Item>
                      <Descriptions.Item label="逾期">{card.overdue_count}</Descriptions.Item>
                      <Descriptions.Item label="预约">{card.reservation_count}</Descriptions.Item>
                      <Descriptions.Item label="可借额度">{card.available_quota}</Descriptions.Item>
                      <Descriptions.Item label="历史借阅">
                        {borrowTotal === null ? "—" : borrowTotal}
                      </Descriptions.Item>
                      <Descriptions.Item label="借书资格">
                        {card.borrow_block ?? "正常"}
                      </Descriptions.Item>
                    </Descriptions>
                    <Table
                      size="small"
                      rowKey="id"
                      style={{ marginTop: 12 }}
                      dataSource={card.records ?? []}
                      pagination={false}
                      columns={[
                        { title: "书名", dataIndex: "book_title" },
                        { title: "状态", dataIndex: "status", width: 90 },
                        { title: "借出", dataIndex: "borrowed_at", width: 130 },
                        { title: "应还", dataIndex: "due_at", width: 130 },
                      ]}
                    />
                  </>
                ),
              },
              {
                key: "reading",
                label: "阅读与测验",
                children:
                  reading === null && growth === null ? (
                    <Typography.Text type="secondary">加载中…</Typography.Text>
                  ) : (
                    <>
                      {errBanner("阅读概览")}
                      <Descriptions size="small" column={2} bordered>
                        <Descriptions.Item label="读完本数">
                        {reading?.total_finished ?? "—"}
                      </Descriptions.Item>
                      <Descriptions.Item label="累计阅读分钟">
                        {reading?.total_reading_minutes ?? "—"}
                      </Descriptions.Item>
                      <Descriptions.Item label="签到天数">
                        {reading?.total_checkin_days ?? "—"}
                      </Descriptions.Item>
                      <Descriptions.Item label="当前连续">
                        {reading?.current_streak ?? "—"}
                      </Descriptions.Item>
                      <Descriptions.Item label="累计词数">
                        {growth?.summary.words_total ?? "—"}
                      </Descriptions.Item>
                      <Descriptions.Item label="累计积分">
                        {growth?.summary.points_total ?? "—"}
                      </Descriptions.Item>
                      <Descriptions.Item label="等级">
                        {growth?.summary.level ?? "—"}
                      </Descriptions.Item>
                      <Descriptions.Item label="读完本数（成长）">
                        {growth?.summary.books_total ?? "—"}
                      </Descriptions.Item>
                      </Descriptions>
                    </>
                  ),
              },
              ...(canAudit
                ? [
                    {
                      key: "timeline",
                      label: "操作时间线",
                      children: auditError ? (
                        <Typography.Text type="warning">
                          时间线加载失败：{auditError}
                        </Typography.Text>
                      ) : (
                        <Table<AuditLog>
                          size="small"
                          rowKey="id"
                          dataSource={logs}
                          pagination={false}
                          columns={[
                            {
                              title: "时间",
                              dataIndex: "created_at",
                              width: 150,
                            },
                            {
                              title: "动作",
                              dataIndex: "action",
                              width: 120,
                              render: (v: string) => ACTION_LABEL[v] ?? v,
                            },
                            {
                              title: "对象",
                              key: "target",
                              width: 130,
                              render: (_, r) => `${r.target_type} #${r.target_id}`,
                            },
                            { title: "操作人", dataIndex: "actor_name", width: 90 },
                            { title: "原因", dataIndex: "reason" },
                          ]}
                        />
                      ),
                    },
                  ]
                : []),
            ]}
          />
        </>
      ) : null}

      <Modal
        open={archiveOpen}
        title={child?.is_archived ? "恢复归档" : "归档孩子档案"}
        okText={child?.is_archived ? "恢复" : "归档"}
        confirmLoading={archiving}
        onCancel={() => setArchiveOpen(false)}
        onOk={() => doArchive(!child?.is_archived)}
      >
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          归档只影响管理端列表：默认不显示、可筛选查看、可随时恢复；不删数据，不影响家长端。
        </Typography.Paragraph>
        <Input.TextArea
          rows={3}
          value={archiveReason}
          onChange={(e) => setArchiveReason(e.target.value)}
          placeholder="原因（必填，写入审计）"
        />
      </Modal>
    </Drawer>
    <ConfirmPaymentModal
      order={confirmOrder}
      openImage={viewer.open}
      onClose={() => setConfirmOrder(null)}
      onConfirmed={() => refreshAfterOrderMutation()}
    />
    <OrderTimelineModal order={timelineOrder} onClose={() => setTimelineOrder(null)} />
    {viewer.node}
    </>
  );
}
