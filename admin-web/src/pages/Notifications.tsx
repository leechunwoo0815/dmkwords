// 通知中心（第两百一十二批：891 → 700 以下，纯结构拆分，零行为变更）
//
// 本页只负责：URL 五态镜像、两个列表的取数/失败态/60s 轮询、已读翻转、分页与导出；
// 场景表/关联对象路由在 `notifications/meta.tsx`，两个视图的面板在
// `notifications/ParentNotificationsPanel.tsx` 与 `notifications/AdminInboxPanel.tsx`。
import { useCallback, useEffect, useRef, useState } from "react";
import { App as AntdApp, Button, Card } from "antd";
import PageTabs from "../components/PageTabs";
import { DownloadOutlined } from "@ant-design/icons";
import { useSearchParams } from "react-router-dom";

import PageHead from "../components/PageHead";
import PaintPagination from "../components/PaintPagination";
import { usePaintPagination } from "../hooks/usePaintPagination";
import { useTodoCounts } from "../hooks/useTodoCounts";
import {
  apiExportNotifications,
  apiListAdminInbox,
  apiListNotifications,
  apiToggleNotificationRead,
  type AdminInboxItem,
  type AdminNotification,
} from "../api/admin";
import { AdminInboxPanel } from "./notifications/AdminInboxPanel";
import { WechatStatsCard } from "./notifications/WechatStatsCard";
import { ParentNotificationsPanel } from "./notifications/ParentNotificationsPanel";
import { MILESTONE_SCENE } from "./notifications/meta";

export default function Notifications() {
  const { message } = AntdApp.useApp(); // F-L4/T34：App context 化（禁静态 message）
  const [searchParams, setSearchParams] = useSearchParams();
  // T20e #1：默认落管理待办（运营主工作面）；URL 显式 box=parent 时尊重（分享链接不破坏）
  const box = searchParams.get("box") === "parent" ? "parent" : "admin";
  // P2-56：本页两个列表接口后端都是 `page_size ≤ 200`（通知中心独有），显式给上限 200；
  // 其余管理端接口多为 ≤100——别把 200 带过去（带过去首屏就是 422）。
  const { page, setPage, pageSize, setPageSize } = usePaintPagination(
    20,
    Number(searchParams.get("page")) || 1,
    200,
  );
  // URL 五态镜像（WM13 批次二：box/tab/page/keyword/scene，replace 不堆栈）
  // tab 双语义：box=parent 时 all/unread/read；box=admin 时 todo/done
  const initialTab = searchParams.get("tab");
  const [parentTab, setParentTab] = useState<string>(
    initialTab === "unread" || initialTab === "read" ? initialTab : "all",
  );
  // 管理端三视图：todo（待处理）/ done（已处理）/ milestone（里程碑知会，G9 独立视图）
  const [adminTab, setAdminTab] = useState<string>(
    initialTab === "done" ? "done" : initialTab === "milestone" ? "milestone" : "todo",
  );
  const [keyword, setKeyword] = useState<string>(searchParams.get("keyword") ?? "");
  // W6-D9（2026-10-28）：输入框与生效关键词分离 + 300ms 防抖（两个搜索框共用）
  const kwDebounceReady = useRef(false);
  const [kwInput, setKwInput] = useState<string>(searchParams.get("keyword") ?? "");
  const [scene, setScene] = useState<string | undefined>(searchParams.get("scene") ?? undefined);
  // 家长通知（现状平移）
  const [items, setItems] = useState<AdminNotification[]>([]);
  const [total, setTotal] = useState(0);
  const [unreadCount, setUnreadCount] = useState(0);
  // T1（计数同源第 6 案）：loadParent 仅 box=parent 时跑——默认 admin 视角下
  // unreadCount 恒 0（假 0 违 U10）。胶囊兜底用 todo-counts 的 parent_unread
  // 全局数（与视角无关）；loadParent 落地后本地覆盖（筛选口径优先，双源同值）
  const [parentLoaded, setParentLoaded] = useState(false);
  const [allCount, setAllCount] = useState(0);
  const [loading, setLoading] = useState(false);
  // 2026-10-24（A2 收紧后的实测缺口）：本页两个列表（家长通知 / 管理待办）此前只有 toast，
  // 失败会回落成「暂无通知记录」——把接口故障读成"确实没有通知"。逐列表留失败态。
  const [parentListError, setParentListError] = useState("");
  const [inboxListError, setInboxListError] = useState("");
  // 管理待办（WM13）
  const [inbox, setInbox] = useState<AdminInboxItem[]>([]);
  const [inboxTotal, setInboxTotal] = useState(0);
  // P2-2（第七轮）：候选集被窗口截断时如实告知（total_all = 该筛选下历史精确总数）
  const [inboxTruncated, setInboxTruncated] = useState(false);
  const [inboxTotalAll, setInboxTotalAll] = useState(0);
  const [inboxReadOnly, setInboxReadOnly] = useState(false); // T20g：staff 可见只读
  // P3 管理端族（2026-10-22）：窗口上限由后端下发（原先写死「2000 条」）
  const [inboxScanLimit, setInboxScanLimit] = useState<number | null>(null);
  // R3（#5）：staff 待办"查看"=行展开详情（不跨页）——expandedRowKeys 受控
  const [inboxExpanded, setInboxExpanded] = useState<React.Key[]>([]);
  const { counts: todoCounts, failed: todoFailed } = useTodoCounts(); // WM13-F4：与徽标同源
  const [inboxLoading, setInboxLoading] = useState(false);

  useEffect(() => {
    if (!kwDebounceReady.current) {
      kwDebounceReady.current = true;
      return;
    }
    const timer = window.setTimeout(() => {
      setKeyword(kwInput);
      setPage(1);
      mirrorUrl({ box, tab: box === "admin" ? adminTab : parentTab, page: 1, keyword: kwInput, scene });
    }, 300);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kwInput]);

  const mirrorUrl = useCallback(
    (next: { box: string; tab: string; page: number; keyword: string; scene?: string }) => {
      const params: Record<string, string> = {};
      // R1（#6）：box 显式写不再省略——T20e 默认值反转（parent→admin）后，
      // "省略=parent"的旧假设失效：点家长 tab 省略 box → URL 读回 admin → 弹回。
      // URL 已存在的旧链接（无 box）落 admin 属新默认，不迁移。
      if (next.box) params.box = next.box;
      const tabDefault = next.box === "admin" ? "todo" : "all";
      if (next.tab !== tabDefault) params.tab = next.tab;
      if (next.page > 1) params.page = String(next.page);
      if (next.keyword) params.keyword = next.keyword;
      if (next.scene) params.scene = next.scene;
      setSearchParams(params, { replace: true });
    },
    [setSearchParams],
  );

  const loadParent = useCallback(async () => {
    setLoading(true);
    try {
      const data = await apiListNotifications({
        page,
        page_size: pageSize,
        category: undefined,
        scene,
        parent_name: keyword || undefined,
        unread: parentTab === "unread",
        read: parentTab === "read",
      });
      setItems(data.items);
      setTotal(data.total);
      setUnreadCount(data.unread);
      setParentLoaded(true);
      setAllCount(data.all_count);
      setParentListError("");
    } catch (e) {
      setParentListError((e as Error).message || "列表加载失败");
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, scene, keyword, parentTab]);

  const loadInbox = useCallback(async () => {
    setInboxLoading(true);
    // G9：里程碑知会视图 = 固定按该场景取数（知会类已在后端默认名单外）；其余视图走待办口径。
    const milestoneView = adminTab === "milestone";
    try {
      const data = await apiListAdminInbox({
        page,
        page_size: pageSize,
        status_filter: milestoneView ? undefined : adminTab === "todo" ? "pending" : "finished",
        scene: milestoneView ? MILESTONE_SCENE : scene,
        keyword: keyword || undefined,
      });
      setInbox(data.items);
      setInboxTotal(data.total);
      setInboxTruncated(Boolean(data.truncated));
      setInboxTotalAll(data.total_all ?? data.total);
      setInboxReadOnly(Boolean(data.read_only)); // T20g
      setInboxScanLimit(data.scan_limit ?? null);
      setInboxListError("");
    } catch (e) {
      setInboxListError((e as Error).message || "列表加载失败");
    } finally {
      setInboxLoading(false);
    }
  }, [page, pageSize, scene, keyword, adminTab]);

  useEffect(() => {
    if (box === "admin") void loadInbox();
    else void loadParent();
  }, [box, loadParent, loadInbox]);

  // W2：列表 60s 轮询（与 useTodoCounts 同周期）——小程序申请新退款后管理端
  // 列表不刷新看不到（徽标轮询有、列表没有）。页面隐藏时暂停避免后台空转。
  useEffect(() => {
    // X4：不因挂载时隐藏而跳过注册——后台标签页打开本页时，切回后轮询必须已就位
    const id = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      if (box === "admin") void loadInbox();
      else void loadParent();
    }, 60_000);
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        if (box === "admin") void loadInbox();
        else void loadParent();
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [box, loadParent, loadInbox]);

  const changeBox = (next: string) => {
    const b = next === "admin" ? "admin" : "parent";
    const tab = b === "admin" ? "todo" : "all";
    setAdminTab(b === "admin" ? adminTab : "todo");
    setParentTab(b === "parent" ? "all" : parentTab);
    setPage(1);
    mirrorUrl({ box: b, tab, page: 1, keyword: "", scene: undefined });
    setKeyword("");
    setScene(undefined);
  };

  const changeParentTab = (next: string) => {
    setParentTab(next);
    setPage(1);
    mirrorUrl({ box, tab: next, page: 1, keyword, scene });
  };

  const changeAdminTab = (next: string) => {
    setAdminTab(next);
    setPage(1);
    // 切到"里程碑知会"视图时清掉事项类型筛选（该视图固定按里程碑场景取数）
    const nextScene = next === "milestone" ? undefined : scene;
    if (next === "milestone") setScene(undefined);
    mirrorUrl({ box, tab: next, page: 1, keyword, scene: nextScene });
  };

  const toggleRead = useCallback(
    async (r: AdminNotification) => {
      try {
        const resp = await apiToggleNotificationRead(r.id, !r.read, "通知中心协助标记");
        // 未读 Tab 标已读 / 已读 Tab 标未读（C42）→ 该行从列表消失；全部 Tab 行内翻转
        if ((parentTab === "unread" && !r.read) || (parentTab === "read" && r.read)) {
          setItems((prev) => prev.filter((i) => i.id !== r.id));
          setTotal((t) => Math.max(0, t - 1));
        } else {
          setItems((prev) => prev.map((i) => (i.id === r.id ? { ...i, read: !r.read } : i)));
        }
        // Tab 计数以服务端口径为准（F1b/C37）；有筛选时响应为全局口径不适用，本地推算
        if (!scene && !keyword) {
          setUnreadCount(resp.unread_count);
          if (parentTab === "unread") setTotal(resp.unread_count);
          else if (parentTab === "read") setTotal(Math.max(0, allCount - resp.unread_count));
        } else {
          setUnreadCount((c) => (r.read ? c + 1 : Math.max(0, c - 1)));
        }
      } catch (e) {
        message.error((e as Error).message);
      }
    },
    [parentTab, scene, keyword, allCount, message],
  );

  // WM13-F4：tab 标题与徽标同源（admin_total）；失败/未拉到 → 不显数字（U10 禁假 0）
  const todoTabCount = todoFailed || !todoCounts ? null : todoCounts.admin_total;
  // T20e #2：红底白字胶囊（MemberManage 订单 tab D1 同款：M>0 胶囊，M=0/未知原样）
  const adminTabLabel = (
    <>
      管理待办
      {todoTabCount !== null && todoTabCount > 0 && (
        <span
          style={{
            background: "var(--color-danger)",
            color: "var(--color-text-inverse)",
            borderRadius: 10,
            padding: "0 6px",
            marginLeft: 6,
            fontSize: 12,
          }}
        >
          {todoTabCount}
        </span>
      )}
    </>
  );

  return (
    <>
      <PageHead
        title="通知中心"
        desc="家长通知与管理待办；点开某条可跳到对应处理页，处理完会回写已读。"
      />
      {/* B-21：通道状态与近 7 天成绩单（关着就说关着，不做"绿了就是好了"的暗示） */}
      <WechatStatsCard />
      <Card
        title="通知记录"
        extra={
          // 导出按钮：仅家长通知 tab（WM13 裁定：管理待办量小，隐藏导出不做假功能）
          box === "parent" ? (
            <Button
              icon={<DownloadOutlined />}
              onClick={() => apiExportNotifications().catch((e) => message.error((e as Error).message))}
            >
              导出 Excel
            </Button>
          ) : undefined
        }
      >
        <PageTabs
          activeKey={box}
          onChange={changeBox}
          items={[
            {
              key: "parent",
              // S1（计数同源第 5 案·分工表）：侧边栏徽标=管理待办（干活优先级）｜
              // tab 胶囊=各自域内计数（本 tab=家长未读，管理待办 tab=待处理数）——
              // 两个真实数各归各，禁止互相冒充（教训 E-20260901-03 第 5 案）
              label: (
                <>
                  家长通知（未读{" "}
                  {(() => {
                    // R11-d2/A6：计数拉取失败时显示「—」，不退化 0（同页管理待办 tab 已如此）
                    const n = parentLoaded
                      ? unreadCount
                      : todoFailed || !todoCounts
                        ? null
                        : todoCounts.parent_unread;
                    if (n === null) return "—";
                    return n > 0 ? (
                      <span
                        style={{
                          background: "var(--color-danger)",
                          color: "var(--color-text-inverse)",
                          borderRadius: 10,
                          padding: "0 6px",
                        }}
                      >
                        {n}
                      </span>
                    ) : (
                      n
                    );
                  })()}
                  ）
                </>
              ),
              children: (
                <ParentNotificationsPanel
                  parentTab={parentTab}
                  allCount={allCount}
                  unreadCount={unreadCount}
                  scene={scene}
                  kwInput={kwInput}
                  items={items}
                  loading={loading}
                  error={parentListError}
                  onChangeTab={changeParentTab}
                  onSceneChange={(next) => {
                    setScene(next);
                    setPage(1);
                    mirrorUrl({ box, tab: parentTab, page: 1, keyword, scene: next });
                  }}
                  onKwInput={setKwInput}
                  onKwSearch={(v) => {
                    setKwInput(v);
                    setKeyword(v);
                    setPage(1);
                    mirrorUrl({ box, tab: parentTab, page: 1, keyword: v, scene });
                  }}
                  onToggleRead={(r) => void toggleRead(r)}
                  onRetry={() => void loadParent()}
                />
              ),
            },
            {
              key: "admin",
              label: adminTabLabel,
              children: (
                <AdminInboxPanel
                  adminTab={adminTab}
                  scene={scene}
                  kwInput={kwInput}
                  todoTabCount={todoTabCount}
                  inbox={inbox}
                  loading={inboxLoading}
                  readOnly={inboxReadOnly}
                  truncated={inboxTruncated}
                  totalAll={inboxTotalAll}
                  scanLimit={inboxScanLimit}
                  expanded={inboxExpanded}
                  error={inboxListError}
                  onChangeTab={changeAdminTab}
                  onSceneChange={(next) => {
                    setScene(next);
                    setPage(1);
                    mirrorUrl({ box, tab: adminTab, page: 1, keyword, scene: next });
                  }}
                  onKwInput={setKwInput}
                  onKwSearch={(v) => {
                    setKwInput(v);
                    setKeyword(v);
                    setPage(1);
                    mirrorUrl({ box, tab: adminTab, page: 1, keyword: v, scene });
                  }}
                  onExpandedChange={setInboxExpanded}
                  onRetry={() => void loadInbox()}
                  reload={() => void loadInbox()}
                />
              ),
            },
          ]}
        />
        <div style={{ marginTop: 16, textAlign: "right" }}>
          <PaintPagination
            current={page}
            total={box === "admin" ? inboxTotal : total}
            pageSize={pageSize}
            onChange={(p, ps) => {
              setPage(p);
              if (ps && ps !== pageSize) setPageSize(ps);
              mirrorUrl({
                box,
                tab: box === "admin" ? adminTab : parentTab,
                page: p,
                keyword,
                scene,
              });
            }}
            maxPageSize={200}
          />
        </div>
      </Card>
    </>
  );
}
