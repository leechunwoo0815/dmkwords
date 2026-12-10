// 会员管理（第两百一十一批：1660 行 → 800 以下，纯结构拆分，零行为变更）
//
// 本页只负责：三个列表的取数/筛选/分页/失败态、tab 与 URL 镜像、待办徽标、
// 跨组件的资金/状态动作编排。列定义在 `member/columns.tsx`，弹窗在
// `member/{Parent,Child,Order}Modals.tsx`，共用文案与档案门禁在 `member/memberMeta.ts`。
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useConfigs } from "../hooks/useConfigs";
import { App as AntdApp, Button, Input, Select, Space, Table, Typography } from "antd";
import PageTabs from "../components/PageTabs";
import FilterChips from "../components/FilterChips";
import { PlusOutlined } from "@ant-design/icons";

import { useAuth } from "../auth";
import PaintEmpty from "../components/PaintEmpty";
import PaintPagination from "../components/PaintPagination";
import { useImageViewer } from "../components/PreviewImage";

import {
  apiCancelOrder,
  apiChildrenAttentionCounts,
  apiDeleteChild,
  apiDeleteParent,
  apiExportIncompleteChildren,
  apiExportOrders,
  apiListChildren,
  apiListOrders,
  apiListParentsPage,
  apiOrderCounts,
  apiVoucherUrl,
  type AttentionCounts,
  type Child,
  type Order,
  type Parent,
  type ParentRow,
} from "../api/members";
import { apiCreateDepositOrder, apiCreateSupplementOrder } from "../api/deposits";
import PayNextStepModal from "./member/PayNextStepModal";
import type { NextStepKey } from "./member/nextStep";
import { MEMBER_LABEL } from "./member/memberMeta";
import { childColumns, orderColumns, parentColumns } from "./member/columns";
import { ChildCreateModal, ChildEditModal, ObservationModal, ReadingProfileDrawer } from "./member/ChildModals";
import { ConfirmPaymentModal, OrderCreateModal, OrderTimelineModal, type ConfirmTarget } from "./member/OrderModals";
import { ParentCreateModal, ParentEditModal } from "./member/ParentModals";
import ArchiveChildModal from "./member/ArchiveChildModal";
import ChildProfileDrawer from "./member/ChildProfileDrawer";
import OrderFilters, {
  EMPTY_ORDER_FILTER,
  type OrderFilterState,
} from "./member/OrderFilters";
import { useMemberActions } from "./member/useMemberActions";
import { usePaintPagination } from "../hooks/usePaintPagination";
import { PaintHScrollbar } from "../components/PaintHScrollbar";
import ListCard from "../components/ListCard";
import PageHead from "../components/PageHead";

export default function MemberManage() {
  const { configs, failed: configsFailed } = useConfigs();
  const { message } = AntdApp.useApp();
  const { user } = useAuth();
  // W5 URL 状态镜像：tab/keyword/page 进 URL（replaceState 不堆栈），刷新还原
  const readUrl = () => new URLSearchParams(window.location.search);
  const updateUrl = useCallback((params: Record<string, string | undefined>) => {
    const url = new URL(window.location.href);
    Object.entries(params).forEach(([k, v]) => {
      if (v === undefined || v === "") url.searchParams.delete(k);
      else url.searchParams.set(k, v);
    });
    window.history.replaceState(null, "", url.toString());
  }, []);
  const urlInitialPage = Number(readUrl().get("page")) || 1;
  // W6-D10（2026-10-28）：三个 tab 各自分页键——原先共用一个 `page`，刷新后串页
  const urlOrderPage = Number(readUrl().get("opage")) || urlInitialPage;
  const urlParentPage = Number(readUrl().get("ppage")) || 1;
  const [tab, setTab] = useState<string>(() => {
    const t0 = readUrl().get("tab");
    return t0 === "orders" || t0 === "parents" ? t0 : "children";
  });
  const changeTab = useCallback(
    (t: string) => {
      setTab(t);
      updateUrl({ tab: t, page: undefined, opage: undefined, ppage: undefined });
    },
    [updateUrl],
  );

  // 孩子列表
  const [children, setChildren] = useState<Child[]>([]);
  const [childTotal, setChildTotal] = useState(0);
  const [keyword, setKeyword] = useState<string>(() => readUrl().get("keyword") ?? "");
  const [statusFilter, setStatusFilter] = useState<string | undefined>();
  const [loading, setLoading] = useState(false);
  // 订单列表
  const [orders, setOrders] = useState<Order[]>([]);
  // R10b（插修 14 目视补刀）：通知"去处理"跳订单 tab 行高亮 3 秒——
  // 锚点=订单行响应的 enrollment_id（通知 ref_id）；时序从数据到达起算
  // （R5 教训：挂载即起算接口返回前窗口已烧掉）
  const [orderHighlightId, setOrderHighlightId] = useState<number | null>(() =>
    readUrl().get("tab") === "orders" && readUrl().get("highlight")
      ? Number(readUrl().get("highlight"))
      : null,
  );
  const [orderHlArmed, setOrderHlArmed] = useState(false);
  useEffect(() => {
    if (!orderHlArmed && tab === "orders" && orders.length) setOrderHlArmed(true);
  }, [tab, orders, orderHlArmed]);
  useEffect(() => {
    if (orderHighlightId === null || !orderHlArmed) return;
    const t = setTimeout(() => setOrderHighlightId(null), 3000);
    return () => clearTimeout(t);
  }, [orderHighlightId, orderHlArmed]);
  const [orderTotal, setOrderTotal] = useState(0);
  // 批 274：订单筛选统一对象（孩子/类型/收款方式/日期/快捷视图），旧 orderStatus/orderKeyword 并入
  const [orderFilter, setOrderFilter] = useState<OrderFilterState>(() => ({
    ...EMPTY_ORDER_FILTER,
    keyword: readUrl().get("okeyword") ?? undefined,
  }));
  const [orderLoading, setOrderLoading] = useState(false); // W6
  // 批 274：归档视图（默认排除）+ 档案抽屉 + 归档/恢复原因弹窗
  const [archivedView, setArchivedView] = useState<"exclude" | "only">("exclude");
  const [profileChildId, setProfileChildId] = useState<number | null>(null);
  const [archiveTarget, setArchiveTarget] = useState<{ child: Child; archived: boolean } | null>(
    null,
  );
  const [orderBy, setOrderBy] = useState<string | undefined>(); // W7
  // W6-D4（第十轮 P2，2026-10-24）：初值 0 让"还没取到/取失败"与"真值 0"不可区分——
  // 人工收款确认队列（资金域）会显示「待确认 0」→ 漏确认/漏收款。改成 `null` = **未知**，
  // label 渲染「—」而不是 0（同仓 Layout/Notifications/CircleManage 的"失败不假 0"范式）。
  const [orderCounts, setOrderCounts] = useState<{
    pending_manual_confirm: number | null;
    total: number | null;
    /** 批 274 快捷视图计数（与列表同一筛选实现） */
    today_new: number | null;
    refund_in_flight: number | null;
    refunded: number | null;
  }>({
    pending_manual_confirm: null,
    total: null,
    today_new: null,
    refund_in_flight: null,
    refunded: null,
  }); // W3
  // WM3-B1 家长管理 tab
  const [parents, setParents] = useState<ParentRow[]>([]);
  const [parentTotal, setParentTotal] = useState(0);
  const [parentLoading, setParentLoading] = useState(false);
  // D6 挂账收口（2026-10-24）：本页是**一页三列表**（孩子/订单/家长）。此前三处 catch 只弹
  // toast（`message.error`），表格会回落成空态——后端故障时看起来像"库里没有这些数据"，
  // 与 U10「禁假 0/假空」相反。检查器 A2 是**文件级**判据（页面里有一个失败态就算过），
  // 所以本页长期假绿；这里**逐列表**留痕（各自 banner + 重试 + 失败时抑制空态）。
  const [childListError, setChildListError] = useState("");
  const [orderListError, setOrderListError] = useState("");
  const [parentListError, setParentListError] = useState("");
  // 弹窗："打开的是哪个对象"由本页持有，弹窗自身管表单与取数
  const [parentOpen, setParentOpen] = useState(false);
  const [childOpen, setChildOpen] = useState(false);
  const [childPresetParent, setChildPresetParent] = useState<Parent | null>(null);
  const [orderOpen, setOrderOpen] = useState(false);
  const [orderChild, setOrderChild] = useState<Child | null>(null);
  const [confirmOrder, setConfirmOrder] = useState<ConfirmTarget | null>(null);
  const [obsChild, setObsChild] = useState<Child | null>(null);
  const [readingChild, setReadingChild] = useState<Child | null>(null);
  const [editChild, setEditChild] = useState<Child | null>(null);
  const [editParent, setEditParent] = useState<ParentRow | null>(null);
  const [timelineOrder, setTimelineOrder] = useState<Order | null>(null);
  const viewer = useImageViewer();
  const childPg = usePaintPagination(undefined, urlInitialPage);
  const orderPg = usePaintPagination(undefined, urlOrderPage);
  const parentPg = usePaintPagination(undefined, urlParentPage);
  // 第一百九十五批：会员待办徽标 + 两个筛选（互斥，见下方 chips）
  const [attention, setAttention] = useState<AttentionCounts | null>(null);
  const [expiringDays, setExpiringDays] = useState<number | undefined>();
  const [missingProfile, setMissingProfile] = useState(false);
  // 收款后的「下一步」弹窗（入馆码 / 预约 / 阅读档案）
  const [payResult, setPayResult] = useState<Order | null>(null);
  const navigate = useNavigate();
  const hasOrderFilter =
    Boolean(
      orderFilter.child_id ||
        orderFilter.status ||
        orderFilter.order_type ||
        orderFilter.pay_method ||
        orderFilter.keyword ||
        orderFilter.refund_status ||
        orderFilter.date_from ||
        orderFilter.date_to,
    ) || orderFilter.quick !== "all";

  const loadChildren = useCallback(
    (page: number) => {
      setLoading(true);
      apiListChildren({
        page,
        page_size: childPg.pageSize,
        keyword: keyword || undefined,
        status: statusFilter,
        expiring_days: expiringDays,
        missing_profile: missingProfile || undefined,
        archived: archivedView,
      })
        .then((r) => {
          setChildren(r.items ?? []);
          setChildTotal(r.total);
          setChildListError("");
        })
        .catch((e: Error) => setChildListError(e.message || "列表加载失败"))
        .finally(() => setLoading(false));
    },
    [keyword, statusFilter, childPg.pageSize, expiringDays, missingProfile, archivedView],
  );

  // 收款成功后的「下一步」：弹窗按订单类型 + 押金状态给推荐（第一百九十六批）
  const openPayNextStep = (order: Order) => {
    if (order.child_id == null) return; // 契约里可空（活动单无孩子）
    setPayResult(order);
  };

  // 弹窗里点「创建押金订单 / 押金补缴」→ 建单成功后直接接确认收款（建单 ≠ 收到钱）
  const onCreateDepositOrder = async (child: Child, kind: "deposit" | "supplement") => {
    try {
      const created =
        kind === "supplement"
          ? await apiCreateSupplementOrder(child.id)
          : await apiCreateDepositOrder(child.id);
      message.success(
        `已创建${kind === "supplement" ? "押金补缴" : "押金"}订单 ￥${Number(created.amount).toLocaleString()}，请确认收款`,
      );
      setPayResult(null);
      setConfirmOrder({
        id: created.order_id,
        order_type: kind,
        amount: created.amount,
        child_name: child.name,
        parent_name: child.parent_name ?? "",
      });
    } catch (e) {
      message.error(e instanceof Error ? e.message : "创建押金订单失败");
    }
  };

  // 弹窗里的导航入口（带上下文孩子：借阅台可直接开卡）
  const onNextStepGo = (key: NextStepKey, child: Child) => {
    setPayResult(null);
    if (key === "go_circulation") navigate(`/circulation?child_id=${child.id}`);
    else if (key === "go_activities") navigate("/activities");
    else if (key === "go_deposits") navigate(`/deposits?child_id=${child.id}`);
  };

  // 待办徽标：取不到就显示 —（列表有独立失败态，不因徽标把页面判成故障）
  const loadAttention = useCallback(() => {
    apiChildrenAttentionCounts()
      .then(setAttention)
      // A1-ok: 徽标是提示性数字，失败降级为「—」，不影响建档/收款等主操作
      .catch((e: Error) => {
        console.error(e);
        setAttention(null);
      });
  }, []);

  const loadOrders = useCallback(
    (page: number) => {
      setOrderLoading(true);
      // 快捷视图"今日新单"映射成下单日期闭区间（后端 date_from/date_to 是自然日）
      const today = new Date();
      const todayStr = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(
        today.getDate(),
      ).padStart(2, "0")}`;
      apiListOrders({
        page,
        page_size: orderPg.pageSize,
        status: orderFilter.status,
        order_by: orderBy,
        keyword: orderFilter.keyword,
        child_id: orderFilter.child_id,
        order_type: orderFilter.order_type,
        pay_method: orderFilter.pay_method,
        refund_status: orderFilter.refund_status,
        date_from: orderFilter.quick === "today" ? todayStr : orderFilter.date_from,
        date_to: orderFilter.quick === "today" ? todayStr : orderFilter.date_to,
      })
        .then((r) => {
          setOrders(r.items ?? []);
          setOrderTotal(r.total);
          setOrderListError("");
        })
        .catch((e: Error) => setOrderListError(e.message || "列表加载失败"))
        .finally(() => setOrderLoading(false));
    },
    [orderFilter, orderBy, orderPg.pageSize],
  );

  const exportOrders = async () => {
    try {
      const today = new Date();
      const todayStr = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(
        today.getDate(),
      ).padStart(2, "0")}`;
      await apiExportOrders({
        status: orderFilter.status,
        keyword: orderFilter.keyword,
        child_id: orderFilter.child_id,
        order_type: orderFilter.order_type,
        pay_method: orderFilter.pay_method,
        refund_status: orderFilter.refund_status,
        date_from: orderFilter.quick === "today" ? todayStr : orderFilter.date_from,
        date_to: orderFilter.quick === "today" ? todayStr : orderFilter.date_to,
      });
      message.success("已导出当前筛选结果");
    } catch (e) {
      message.error(e instanceof Error ? e.message : "导出失败");
    }
  };

  useEffect(() => {
    if (tab === "children") loadChildren(childPg.page);
  }, [loadChildren, childPg.page, tab]);
  useEffect(() => {
    if (tab === "children") loadAttention();
  }, [tab, loadAttention]);

  // R10c（计数同源第 8 案·假 0，20260907 目视）：URL 直跳 orders tab 时
  // children 懒加载守卫（tab==="children"）不触发——label「孩子档案（0）」假 0
  // （违 U10），切进去才变真数（"里外不一致"）。orders tab 的 W3 counts 先例
  // 同款兜底：挂载无条件拉一次轻量 total（page_size=1）；parents 挂载即拉
  // （F1 已修）无此病，兜底拉取冗余无害（prev===0 守卫防覆盖）双保险。
  useEffect(() => {
    // 徽标 total 的冗余兜底（title 栏懒加载负责主取数；prev===0 守卫防覆盖）
    apiListChildren({ page: 1, page_size: 1 })
      .then((r) => setChildTotal((prev) => (prev === 0 ? r.total : prev)))
      .catch(() => undefined); // A1-ok: 徽标兜底，主取数另有失败态
    apiListParentsPage({ page: 1, page_size: 1 })
      .then((r) => setParentTotal((prev) => (prev === 0 ? r.total : prev)))
      .catch(() => undefined); // A1-ok: 同上（家长总数徽标）
    // 仅挂载一次（懒加载落地后 total 由其维护——不重复拉）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 三个"会动钱/动状态"的动作统一在 hook 里（退款申请 / 标记待评估 / 评估通过）
  const { onRefundOrder, onMarkPendingEvaluation, onEvaluateApprove } = useMemberActions({
    configs,
    reloadChildren: () => loadChildren(childPg.page),
    reloadOrders: () => loadOrders(orderPg.page),
    goOrdersFirstPage: () => {
      changeTab("orders");
      if (orderPg.page !== 1) orderPg.setPage(1);
      else loadOrders(1);
    },
  });

  useEffect(() => {
    if (tab === "orders") loadOrders(orderPg.page);
  }, [loadOrders, orderPg.page, tab]);

  // WM3-B1 家长管理列表
  const loadParents = useCallback(
    (page: number) => {
      setParentLoading(true);
      apiListParentsPage({ page, page_size: parentPg.pageSize })
        .then((r) => {
          setParents(r.items ?? []);
          setParentTotal(r.total);
          setParentListError("");
        })
        .catch((e: Error) => setParentListError(e.message || "列表加载失败"))
        .finally(() => setParentLoading(false));
    },
    [parentPg.pageSize],
  );
  // F1（同族第三次，E-03 反模式 1）：家长 tab 标题计数唯一数据源=loadParents 的
  // total——守卫导致默认 tab 下「家长（0）」。挂载即拉（与 A1 对称，模式已验证无害）
  useEffect(() => {
    loadParents(parentPg.page);
  }, [loadParents, parentPg.page, tab]);

  // W3 订单 Tab 待确认计数（轻量单请求）；WM3-A1：页面挂载即拉，不设 tab 守卫
  // B4（插修5）计数不刷新同族第四案（A1→F4→W3→B4）：状态变更点显式刷计数，
  // 不靠派生依赖（orderTotal 不是计数的因——确认收款只翻状态不改总数）
  const refreshOrderCounts = useCallback(() => {
    apiOrderCounts()
      .then((c) =>
        setOrderCounts({
          pending_manual_confirm: c.pending_manual_confirm,
          total: c.total,
          today_new: c.today_new,
          refund_in_flight: c.refund_in_flight,
          refunded: c.refunded,
        }),
      )
      // A1-ok: 计数失败置 **null（未知）**——label 随之显示「—」而非 0，属可见未知态而非"假 0"；
      // 整页列表另有各自失败态，计数不阻塞列表（W6-D4：原实现是静默保留初值 0）
      .catch(() =>
        setOrderCounts({
          pending_manual_confirm: null,
          total: null,
          today_new: null,
          refund_in_flight: null,
          refunded: null,
        }),
      );
  }, []);
  useEffect(() => {
    refreshOrderCounts();
  }, [refreshOrderCounts, tab]);

  return (
    <>
      <PageHead
        title="会员管理"
        desc="家长建档 → 添加孩子 → 创建订单 → 确认收款（人工收款路径；微信线上支付在后期模块接入）。"
        extra={
          <Space>
            <Button
              onClick={async () => {
                try {
                  await apiExportIncompleteChildren();
                  message.success("已导出资料待补名单");
                } catch (e) {
                  message.error(e instanceof Error ? e.message : "导出失败");
                }
              }}
            >
              导出资料待补
            </Button>
            <Button
              onClick={() => {
                setChildPresetParent(null);
                setChildOpen(true);
              }}
            >
              为孩子建档
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setParentOpen(true)}>
              新建家长账号
            </Button>
          </Space>
        }
      />
      {/* P2-55：配置没取到时订单文案里的金额是**默认值**——如实提示（调价后不一致会误导收银） */}
      {configsFailed && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 12 }}>
          价格配置未取到：订单金额文案按默认值展示，可能与实际收费不一致——请刷新或到「系统配置」确认。
        </Typography.Text>
      )}

      <ListCard
        title="会员台账"
        tabs={
          <PageTabs
            activeKey={tab}
            onChange={changeTab}
            items={[
              { key: "children", label: `孩子档案（${childTotal}）` },
              { key: "parents", label: `家长（${parentTotal}）` },
              {
                key: "orders",
                // WM3-D1：待确认数 M>0 时红底白字胶囊（M=0 保持原样避免满屏红）
                label: (
                  <>
                    {/* B8：筛选态显示筛选后的总数（并标注），未筛选才显示全局计数——两套口径不再混用 */}
                    订单（{hasOrderFilter ? `${orderTotal}（筛选）` : (orderCounts.total ?? (orderTotal || "—"))} · 待确认{" "}
                    {orderCounts.pending_manual_confirm === null ? (
                      // W6-D4：未取到 = 未知，显式写「—」（不许 0 —— 那是"确认队列空"的错误结论）
                      <Typography.Text type="warning">—（未取到）</Typography.Text>
                    ) : orderCounts.pending_manual_confirm > 0 ? (
                      <span style={{ background: "var(--color-danger)", color: "var(--color-text-inverse)", borderRadius: 10, padding: "0 6px" }}>
                        {orderCounts.pending_manual_confirm}
                      </span>
                    ) : (
                      orderCounts.pending_manual_confirm
                    )}
                    ）
                  </>
                ),
              },
            ]}
          />
        }
      >
        {tab === "children" && (
          <>
            {/* 第一百九十五批：待办徽标——点击即筛选（三者互斥），运营不必自己记状态名 */}
            {/* 批 276：主标签（PageTabs）与子筛选（FilterChips）形状区分；计数带「—」未知态 */}
            <div style={{ marginBottom: 8 }}>
            <FilterChips
              label="快捷筛选："
              value={
                missingProfile
                  ? "missing"
                  : expiringDays === 7
                    ? "expiring"
                    : statusFilter === "pending_evaluation"
                      ? "pending"
                      : archivedView === "only"
                        ? "archived"
                        : "all"
              }
              onChange={(key) => {
                setStatusFilter(undefined);
                setExpiringDays(undefined);
                setMissingProfile(false);
                setArchivedView("exclude");
                if (key === "all") {
                  childPg.setPage(1);
                  return;
                }
                if (key === "pending") setStatusFilter("pending_evaluation");
                if (key === "expiring") setExpiringDays(7);
                if (key === "missing") setMissingProfile(true);
                if (key === "archived") setArchivedView("only");
                childPg.setPage(1);
              }}
              options={[
                { key: "all", label: "全部" },
                { key: "pending", label: "待评估", count: attention ? attention.pending_evaluation : null },
                { key: "expiring", label: "7 天内到期", count: attention ? attention.expiring_7d : null },
                {
                  key: "missing",
                  label: "资料缺失",
                  count: attention ? attention.missing_profile : null,
                  title: "生日或性别未填；列表行内会标注具体缺哪项",
                },
                { key: "archived", label: "已归档", count: attention ? attention.archived : null },
              ]}
            />
            </div>
            <Space style={{ marginBottom: 12 }}>
              <Input.Search
                placeholder="孩子姓名 / 英文名 / 家长手机号" allowClear style={{ width: 260 }} defaultValue={keyword}
                onSearch={(v) => { setKeyword(v); childPg.setPage(1); updateUrl({ keyword: v || undefined, page: undefined }); }}
              />
              <Select
                placeholder="会员状态" allowClear style={{ width: 130 }} value={statusFilter}
                onChange={(v) => { setStatusFilter(v); childPg.setPage(1); }}
                // WM3-A4：头部"全部"选项（空串后端 falsy 天然不过滤；allowClear 小 × 无感知）
                options={[{ value: "", label: "全部" }, ...Object.entries(MEMBER_LABEL).map(([value, label]) => ({ value, label }))]}
              />
            </Space>
            {childListError && (
              <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
                {childListError} · 本次刷新失败：列表可能不是最新的（不代表没有孩子档案）——请重试
                <Typography.Link onClick={() => loadChildren(childPg.page)} style={{ marginLeft: 8 }}>重试</Typography.Link>
              </Typography.Text>
            )}
            <Table<Child>
              locale={{ emptyText: childListError ? null : <PaintEmpty character="star" /> }}
              rowKey="id"
              loading={loading}
              dataSource={children}
              size="middle"
              pagination={false}
              columns={childColumns({
                onCreateOrder: (r) => {
                  setOrderChild(r);
                  setOrderOpen(true);
                },
                onMarkPendingEvaluation,
                onEvaluateApprove,
                onOpenReadingProfile: (r) => setReadingChild(r),
                onOpenObservation: (r) => setObsChild(r),
                onEditChild: (r) => setEditChild(r),
                onOpenProfile: (r) => setProfileChildId(r.id),
                onArchiveChild: (r) => setArchiveTarget({ child: r, archived: true }),
                onUnarchiveChild: (r) => setArchiveTarget({ child: r, archived: false }),
                onDeleteChild: async (r) => {
                  try {
                    await apiDeleteChild(r.id);
                    message.success("孩子已删除（软删，订单历史保留）");
                    loadChildren(childPg.page);
                  } catch (e) {
                    message.error((e as Error).message);
                  }
                },
              })}
              scroll={{ x: "100%" }}
            />
            <PaintHScrollbar auto />
            <PaintPagination current={childPg.page} pageSize={childPg.pageSize} total={childTotal}
              onChange={(p, s) => { childPg.onChange(p, s); updateUrl({ page: String(p) }); }} />
          </>
        )}

        {tab === "orders" && (
          <>
            {/* 批 274：孩子/家长联想、类型、收款方式、日期区间、快捷视图 + 导出 */}
            <Space align="start" wrap>
              <OrderFilters
                value={orderFilter}
                onChange={(next) => {
                  setOrderFilter(next);
                  orderPg.setPage(1);
                  updateUrl({ okeyword: next.keyword || undefined, opage: undefined });
                }}
                counts={orderCounts}
                extra={<Button onClick={exportOrders}>导出 Excel</Button>}
              />
            </Space>
            {orderListError && (
              <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
                {orderListError} · 本次刷新失败：列表可能不是最新的（不代表没有订单）——请重试
                <Typography.Link onClick={() => loadOrders(orderPg.page)} style={{ marginLeft: 8 }}>重试</Typography.Link>
              </Typography.Text>
            )}
            <Table<Order>
              locale={{ emptyText: orderListError ? null : <PaintEmpty character="star" /> }}
              rowKey="id"
              dataSource={orders}
              size="middle"
              loading={orderLoading}
              rowClassName={(r) => (r.enrollment_id != null && r.enrollment_id === orderHighlightId ? "wm13-highlight-row" : "")}
              pagination={false}
              onChange={(_p, _f, sorter) => {
                const sort = Array.isArray(sorter) ? sorter[0] : sorter;
                if (sort?.order) {
                  const next = `${String(sort.columnKey)}_${sort.order === "ascend" ? "asc" : "desc"}`;
                  setOrderBy(next);
                  orderPg.setPage(1);
                } else {
                  setOrderBy(undefined);
                }
              }}
              columns={orderColumns({
                isSuperadmin: user?.role === "superadmin",
                onConfirmPay: (r) => setConfirmOrder(r),
                onCancelOrder: async (r) => {
                  try {
                    await apiCancelOrder(r.id);
                    message.success("订单已取消");
                    loadOrders(orderPg.page);
                  } catch (e) {
                    message.error((e as Error).message);
                  }
                },
                onRefund: onRefundOrder,
                onViewRefundProgress: () => navigate("/refund-center"),
                onViewTimeline: (r) => setTimelineOrder(r),
                onViewVoucher: (r) => viewer.open(apiVoucherUrl(r.id)),
                onOpenChildProfile: (childId) => setProfileChildId(childId),
              })}
              scroll={{ x: "100%" }}
            />
            <PaintHScrollbar auto />
            <PaintPagination current={orderPg.page} pageSize={orderPg.pageSize} total={orderTotal}
              onChange={(p, s) => { orderPg.onChange(p, s); updateUrl({ opage: String(p) }); }} />
          </>
        )}

        {tab === "parents" && (
          <>
            {parentListError && (
              <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
                {parentListError} · 本次刷新失败：列表可能不是最新的（不代表没有家长账号）——请重试
                <Typography.Link onClick={() => loadParents(parentPg.page)} style={{ marginLeft: 8 }}>重试</Typography.Link>
              </Typography.Text>
            )}
            <Table<ParentRow>
              locale={{ emptyText: parentListError ? null : <PaintEmpty character="star" /> }}
              rowKey="id"
              dataSource={parents}
              size="middle"
              loading={parentLoading}
              pagination={false}
              columns={parentColumns({
                onAddChild: (r) => {
                  // 订单守卫不该把建档入口一起关掉（甲方报障）：只预选这位家长
                  setChildPresetParent({ id: r.id, name: r.name, phone: r.phone } as unknown as Parent);
                  setChildOpen(true);
                },
                onEditParent: (r) => setEditParent(r),
                onDeleteParent: async (r) => {
                  try {
                    await apiDeleteParent(r.id);
                    message.success("家长已删除（软删，订单历史保留）");
                    loadParents(parentPg.page);
                  } catch (e) {
                    message.error((e as Error).message);
                  }
                },
              })}
              scroll={{ x: "100%" }}
            />
            <PaintHScrollbar auto />
            <PaintPagination current={parentPg.page} pageSize={parentPg.pageSize} total={parentTotal}
              onChange={(p, s) => { parentPg.onChange(p, s); updateUrl({ ppage: String(p) }); }} />
          </>
        )}
      </ListCard>

      <ParentCreateModal
        open={parentOpen}
        onClose={() => setParentOpen(false)}
        onCreated={(created) => {
          // F1：预选值进 options，避免 antd 显示裸数字 ID（由建档弹窗收下预选）
          setParentOpen(false);
          setChildPresetParent(created);
          setChildOpen(true);
        }}
      />

      <ParentEditModal
        parent={editParent}
        onClose={() => setEditParent(null)}
        onSaved={() => loadParents(parentPg.page)}
      />

      <ChildCreateModal
        open={childOpen}
        presetParent={childPresetParent}
        onClose={() => {
          setChildOpen(false);
          setChildPresetParent(null);
        }}
        onCreated={() => loadChildren(1)}
      />

      <ChildEditModal
        child={editChild}
        onClose={() => setEditChild(null)}
        onSaved={() => loadChildren(childPg.page)}
      />

      <OrderCreateModal
        open={orderOpen}
        child={orderChild}
        configs={configs}
        onClose={() => {
          setOrderOpen(false);
          setOrderChild(null);
        }}
        onCreated={() => {
          changeTab("orders");
          if (orderPg.page !== 1) orderPg.setPage(1);
          else loadOrders(1);
        }}
      />

      <ConfirmPaymentModal
        order={confirmOrder}
        openImage={viewer.open}
        onClose={() => setConfirmOrder(null)}
        onConfirmed={(paid) => {
          loadOrders(orderPg.page);
          loadChildren(childPg.page);
          loadAttention();
          refreshOrderCounts(); // B4：确认收款 → 待确认数即变（同点触发，不刷页面）
          openPayNextStep(paid); // 第一百九十六批：按订单类型 + 押金状态给下一步
        }}
      />

      <ObservationModal child={obsChild} openImage={viewer.open} onClose={() => setObsChild(null)} />

      <ReadingProfileDrawer child={readingChild} onClose={() => setReadingChild(null)} />

      <OrderTimelineModal order={timelineOrder} onClose={() => setTimelineOrder(null)} />

      {/* 第一百九十五批：收款完成后的衔接动作 */}
      <ChildProfileDrawer
        childId={profileChildId}
        onClose={() => setProfileChildId(null)}
        onEdit={(c) => {
          setProfileChildId(null);
          setEditChild(c);
        }}
        onCreateOrder={(c) => {
          setProfileChildId(null);
          setOrderChild(c);
          setOrderOpen(true);
        }}
        onChanged={() => {
          loadChildren(childPg.page);
          loadAttention();
          loadOrders(orderPg.page);
        }}
      />

      <ArchiveChildModal
        target={archiveTarget}
        onClose={() => setArchiveTarget(null)}
        onDone={() => {
          loadChildren(childPg.page);
          loadAttention();
        }}
      />

      <PayNextStepModal
        order={payResult}
        onClose={() => setPayResult(null)}
        onOpenReading={(c) => {
          setPayResult(null);
          setReadingChild(c);
        }}
        onGo={onNextStepGo}
        onCreateDeposit={onCreateDepositOrder}
      />

      {/* 收款凭证 / 选图本地预览：统一走全屏干净预览（无窗口壳，可缩放旋转） */}
      {viewer.node}
    </>
  );
}
