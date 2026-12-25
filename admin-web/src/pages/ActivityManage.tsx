import dayjs, { type Dayjs } from "dayjs";
import {
  ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PictureOutlined,
  PlusOutlined, UploadOutlined,
} from "@ant-design/icons";
import PaintEmpty from "../components/PaintEmpty";
import ListCard from "../components/ListCard";
import PageHead from "../components/PageHead";
import PaintPagination from "../components/PaintPagination";
import PreviewImage from "../components/PreviewImage";
// 活动管理（WM9：发布/取消/报名/签到/退款审核）
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert, App as AntdApp, Button, DatePicker, Descriptions, Divider, Drawer, Form, Input,
  InputNumber, Modal, Select, Space, Switch, Table, Tag, Tooltip, Typography, Upload,
} from "antd";
import PageTabs from "../components/PageTabs";

import {
  activityCoverUrl, activityDetailImageUrl, apiCancelActivity, apiCreateActivity,
  apiDeleteActivity,
  apiGetActivityDetail, apiListActivities, apiListEnrollments, apiSaveDetailBlocks,
  apiUpdateActivity, apiUploadActivityCover, apiUploadDetailImage, detailImageName,
  toEditableBlocks,
  type ActivityDetail, type ActivityItem, type ActivitySeriesItem, type DetailBlock,
  type EnrollmentItem,
} from "../api/activities";
import ActivitySeriesTab from "./ActivitySeriesTab";
import ActivityDetailBlocksView from "./activity/ActivityDetailBlocksView";
import VisitorEnrollmentPanel from "./activity/VisitorEnrollmentPanel";
import { usePaintPagination } from "../hooks/usePaintPagination";
import { PaintHScrollbar } from "../components/PaintHScrollbar";
import ScanCheckin from "../components/ScanCheckin";
import {
  activityEditMode, activityEditType, activityStatusColor, activityStatusLabel, canExtendActivityEnd,
} from "../utils/activityEdit";

const TYPE_OPTIONS = [
  { value: "lecture", label: "宣讲会" },
  { value: "book_club", label: "读书会" },
  { value: "experience_sharing", label: "经验交流会" },
  { value: "award_ceremony", label: "颁奖盛典" },
  { value: "theme_reading", label: "主题阅读活动" },
  { value: "parent_child", label: "亲子活动" },
];

// R9（A4 第三犯修正）：筛选用途与表单用途分离——筛选头插「全部」空串选项
// （A4/B7 显式口径，替 allowClear）；表单创建必选真实类型不动
const TYPE_FILTER_OPTIONS = [{ value: "", label: "全部" }, ...TYPE_OPTIONS];
const STATUS_FILTER_OPTIONS = [
  { value: "", label: "全部" },
  { value: "published", label: "报名中 / 进行中" },
  { value: "finished", label: "已结束" },
  { value: "cancelled", label: "已取消" },
];

const STATUS_LABEL: Record<string, string> = {
  pending_payment: "待收款", enrolled: "已报名", checked_in: "已签到",
  cancelled: "已取消", refund_pending: "退款待审", refunded: "已退款",
};
const STATUS_COLOR: Record<string, string> = {
  pending_payment: "orange", enrolled: "blue", checked_in: "green",
  cancelled: "default", refund_pending: "red", refunded: "default",
};


/** 列表里的时间：单行紧凑显示（MM-DD HH:mm），完整时间进 tooltip——列窄也不会断成两行。 */
function TimeText({ value }: { value: string }) {
  const full = value.replace("T", " ").slice(0, 16);
  return <span title={full}>{full.slice(5)}</span>;
}

export default function ActivityManage() {
  const { message, modal } = AntdApp.useApp();
  const [activities, setActivities] = useState<ActivityItem[]>([]);
  // T3：列表三件套——搜索 + 类型/状态筛选（用户泛化纪律：列表清单逻辑全项目一致）
  const [keyword, setKeyword] = useState("");
  const [filterType, setFilterType] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  // 批 308：常驻活动页签与「仅看某条常驻规则的场次」筛选
  const [activeTab, setActiveTab] = useState("activities");
  const [seriesFilter, setSeriesFilter] = useState<{ id: number; title: string } | null>(null);
  const [loading, setLoading] = useState(true);
  const activityPg = usePaintPagination();
  // P2-44：后端硬上限（200）——已达上限时提示"可能还有更多未显示"
  const [listLimit, setListLimit] = useState<number | null>(null);
  // N-6（第九轮 D 批）：失败不许只弹 toast——活动表空着会被读成「没有活动」
  const [listError, setListError] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [enrollActivity, setEnrollActivity] = useState<ActivityItem | null>(null);
  const [enrollments, setEnrollments] = useState<EnrollmentItem[]>([]);
  // W6-D11（2026-10-28）：报名抽屉失败态（原先只有 toast，表格落成"无人报名"）
  const [enrollError, setEnrollError] = useState("");
  const [form] = Form.useForm();

  const load = useCallback(() => {
    setLoading(true);
    apiListActivities({
      status: filterStatus || undefined,
      keyword: keyword.trim() || undefined,
      activity_type: filterType || undefined,
      series_id: seriesFilter?.id,
    })
      .then((r) => { setActivities(r.items); setListLimit(r.limit); setListError(""); })
      .catch((e: Error) => setListError(e.message || "活动列表加载失败"))
      .finally(() => setLoading(false));
  }, [message, keyword, filterType, filterStatus, seriesFilter]);

  useEffect(() => { load(); }, [load]);

  const onCreate = async () => {
    const v = await form.validateFields();
    try {
      await apiCreateActivity({
        title: v.title, activity_type: v.activity_type,
        start_at: v.start_at.toISOString(), end_at: v.end_at.toISOString(), location: v.location,
        max_quota: v.max_quota, fee: v.fee ?? 0,
        description: v.description, member_only: v.member_only ?? true,
        // P2-60：清空报名截止要送**显式 null**（后端 `model_dump(exclude_unset=True)` 会把
        // 出现在 payload 里的 null 应用到字段上）；送 `undefined` 会被当成"不改"，永远清不掉。
        enroll_deadline: v.enroll_deadline ? v.enroll_deadline.toISOString() : null,
      });
      message.success("活动已发布");
      setCreateOpen(false);
      form.resetFields();
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  // T45（FEAT-082）：编辑（复用创建表单；activity_type 禁改 disabled——Q8 批复）
  const [editTarget, setEditTarget] = useState<ActivityItem | null>(null);
  const [editCover, setEditCover] = useState<string | null>(null);
  const editMode = editTarget ? activityEditMode(editTarget) : "full";
  const contentOnly = editMode === "content";
  const canExtendEnd = !!editTarget && contentOnly && canExtendActivityEnd(editTarget);
  // 批 310：图文详情与主表单共用底部保存（不再有独立保存图文按钮，避免运营漏点）。
  // 打开编辑时记下详情基线，底部保存时只在详情有变更时覆盖写。
  const [detailBlocks, setDetailBlocks] = useState<DetailBlock[]>([]);
  const detailBaselineRef = useRef("");
  const openEdit = async (a: ActivityItem) => {
    try {
      const d = await apiGetActivityDetail(a.id);
      setEditTarget(d);
      // W6-D6（2026-10-28）：图文详情与主表单**同一次**详情请求返回——原先这里清空后又发
      // 第二次 GET，失败只弹 warning，编辑器留空而仍可提交 → 一次点击用空数组覆盖掉后端已有图文。
      // 现在详情取不到就不开弹窗，成功则直接填编辑器并记录基线。
      const loadedBlocks = toEditableBlocks(d.detail_blocks || []);
      setDetailBlocks(loadedBlocks);
      detailBaselineRef.current = JSON.stringify(loadedBlocks);
      setEditCover(d.cover_url ? activityCoverUrl(a.id) : null);
      form.setFieldsValue({
        // 批 313：之前漏回填 activity_type，禁用下拉框就一律显示 Form 默认值「读书会」。
        activity_type: activityEditType(d),
        title: d.title, start_at: d.start_at ? dayjs(d.start_at) : undefined,
        end_at: d.end_at ? dayjs(d.end_at) : undefined,
        location: d.location, max_quota: d.max_quota, fee: Number(d.fee),
        description: d.description, member_only: d.member_only,
        enroll_deadline: d.enroll_deadline ? dayjs(d.enroll_deadline) : undefined,
      });
      setCreateOpen(true);
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const onCoverUpload = async (file: File) => {
    if (!editTarget) return false;
    try {
      await apiUploadActivityCover(editTarget.id, file);
      setEditCover(activityCoverUrl(editTarget.id) + `&t=${Date.now()}`);
      message.success("封面已上传");
    } catch (e) {
      message.error((e as Error).message);
    }
    return false;
  };

  // ---------- 图文详情编辑器（随底部保存一并提交，见 onEditSave） ----------
  const moveBlock = (idx: number, delta: number) => {
    const t = idx + delta;
    if (t < 0 || t >= detailBlocks.length) return;
    // 用 map 重排而非下标互写：本项目开了 noUncheckedIndexedAccess，`next[i]` 是可选类型
    setDetailBlocks(detailBlocks.map((b, k) => {
      if (k === idx) return detailBlocks[t] as DetailBlock;
      if (k === t) return detailBlocks[idx] as DetailBlock;
      return b;
    }));
  };

  const onDetailImageUpload = async (file: File) => {
    if (!editTarget) return false;
    try {
      const r = await apiUploadDetailImage(editTarget.id, file);
      // 上传即插到末尾（运营的直觉：加上去的图在最后，再用箭头调序）
      setDetailBlocks((prev) => [...prev, { type: "image", path: r.path, caption: "" }]);
      message.success("配图已上传");
    } catch (e) {
      message.error((e as Error).message);
    }
    return false;
  };

  const onEditSave = async () => {
    if (!editTarget) return;
    const currentMode = activityEditMode(editTarget);
    const isContentOnly = currentMode === "content";
    const extendEnd = isContentOnly && canExtendActivityEnd(editTarget);
    const v = isContentOnly
      ? await form.validateFields(extendEnd ? ["title", "description", "end_at"] : ["title", "description"])
      : await form.validateFields();
    try {
      // 批 310：图文详情随底部保存一并提交（不再单独点图文保存按钮）；无变更不重复写。
      if (JSON.stringify(detailBlocks) !== detailBaselineRef.current) {
        const r = await apiSaveDetailBlocks(editTarget.id, detailBlocks);
        const savedBlocks = toEditableBlocks(r.blocks || []);
        setDetailBlocks(savedBlocks);
        detailBaselineRef.current = JSON.stringify(savedBlocks);
      }
      if (isContentOnly) {
        // 批 307：开始/结束后维护展示内容；进行中可延长结束时间（只能向后延）。
        // 其余基础信息由后端继续锁定；未改结束时间时不上送 end_at，避免历史已超时的活动被误校验。
        const payload: {
          title: string;
          description?: string;
          end_at?: string;
        } = { title: v.title, description: v.description };
        if (
          extendEnd
          && v.end_at
          && (!editTarget.end_at || !dayjs(v.end_at).isSame(dayjs(editTarget.end_at)))
        ) {
          payload.end_at = v.end_at.toISOString();
        }
        await apiUpdateActivity(editTarget.id, payload);
        message.success("活动内容已更新");
      } else {
        await apiUpdateActivity(editTarget.id, {
          title: v.title, start_at: v.start_at.toISOString(), end_at: v.end_at.toISOString(),
          location: v.location,
          max_quota: v.max_quota, fee: v.fee ?? 0, description: v.description,
          member_only: v.member_only ?? true,
          // W6-D5（第十轮 P2，2026-10-24）：与创建路径（`:96`，P2-60 口径）**完全一致**送显式 null。
          // 原先送 `undefined` → `JSON.stringify` 丢键 → 后端 `model_dump(exclude_unset=True)`
          // 视为"不改" → 旧报名截止继续生效（运营以为已取消，家长端仍在旧时间点关闭报名）。
          enroll_deadline: v.enroll_deadline ? v.enroll_deadline.toISOString() : null,
        });
        message.success(editTarget.status === "draft" ? "活动已更新" : "活动已更新（member_only/fee 仅影响新报名）");
      }
      setCreateOpen(false);
      setEditTarget(null);
      form.resetFields();
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const onDeleteActivity = (a: ActivityItem) => {
    modal.confirm({
      title: "删除活动",
      content: `确认删除《${a.title}》？删除后不可恢复，活动封面与图文配图会一并删除。已有报名记录的活动不能删除（请先取消并按流程处理退款）。`,
      okText: "确认删除",
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          const r = await apiDeleteActivity(a.id);
          message.success(r.cover_removed ? "活动已删除（封面与配图已清理）" : "活动已删除");
          load();
        } catch (e) {
          message.error((e as Error).message);
        }
      },
    });
  };

  const onCancelActivity = (a: ActivityItem) => {
    modal.confirm({
      title: "取消整场活动",
      content: "已付款且未签到的家庭将转为「退款待审」，由管理员逐单审核。",
      okText: "确认取消活动", okButtonProps: { danger: true },
      onOk: async () => {
        try {
          const r = await apiCancelActivity(a.id);
          message.success(`已取消：${r.refund_pending} 笔转退款待审，${r.cancelled} 笔待支付作废`);
          load();
        } catch (e) {
          message.error((e as Error).message);
        }
      },
    });
  };

  const openEnrollments = (a: ActivityItem) => {
    setEnrollActivity(a);
    setEnrollments([]);
    setEnrollError("");
    apiListEnrollments(a.id)
      .then(setEnrollments)
      .catch((e: Error) => {
        // W6-D11（2026-10-28）：失败不许渲染成"无人报名"——抽屉里给可见失败态
        setEnrollError(e.message || "报名名单加载失败");
      });
  };

  // 只读活动详情（2026-09-15 用户需求）：点活动名称看封面/内容/报名与签到人数。
  // 领导视角 = 只看不改——编辑仍走「编辑」按钮（另有权限与状态门禁）。
  const [detailView, setDetailView] = useState<ActivityDetail | null>(null);
  const openDetail = (a: ActivityItem) => {
    apiGetActivityDetail(a.id)
      .then(setDetailView)
      .catch((e: Error) => message.error(e.message));
  };

  return (
    <div>
      <PageHead
        title="线下活动"
        desc="发布活动、确认报名、扫码签到与批量退款；报名默认仅会员，费用到店缴纳。"
        extra={
          <Button
            type="primary"
            onClick={() => {
              // RA（插修 17）：编辑过一次后 editTarget/表单残留→弹窗还是编辑模式；
              // 置 null 回创建模式（title/onOk 三元切换）+表单回 initialValues
              form.resetFields();
              setEditTarget(null);
              setEditCover(null);
              setCreateOpen(true);
            }}
          >
            发布活动
          </Button>
        }
      />
      <ListCard
        title="活动与报名"
        count={`共 ${activities.length} 场`}
        filter={
          <Space wrap>
            {/* T3：活动列表三件套——搜索+类型/状态筛选（B7 预约先例同款） */}
            <Input.Search
              placeholder="按活动标题搜索" style={{ width: 220 }} allowClear
              onSearch={(v) => { setKeyword(v); activityPg.setPage(1); }}
            />
            {/* R9：显式「全部」选项（A4/B7 口径），替 allowClear */}
            <Select
              style={{ width: 140 }} value={filterType}
              onChange={(v) => { setFilterType(v); activityPg.setPage(1); }} options={TYPE_FILTER_OPTIONS}
            />
            <Select
              style={{ width: 120 }} value={filterStatus}
              onChange={(v) => { setFilterStatus(v); activityPg.setPage(1); }} options={STATUS_FILTER_OPTIONS}
            />
            {seriesFilter && (
              <Tag
                color="cyan"
                closable
                onClose={() => { setSeriesFilter(null); activityPg.setPage(1); }}
              >
                仅看常驻：{seriesFilter.title}
              </Tag>
            )}
          </Space>
        }
      >

      <PageTabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: "activities", label: `活动列表（${activities.length}）`,
            children: (
              <>
      {listError && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {listError} · 本次刷新失败：列表可能不是最新的（请重试）
          <Typography.Link onClick={load} style={{ marginLeft: 8 }}>重试</Typography.Link>
        </Typography.Text>
      )}
                <Table<ActivityItem> locale={{ emptyText: listError ? null : <PaintEmpty character="star" /> }}
                  rowKey="id" loading={loading} dataSource={activities.slice((activityPg.page - 1) * activityPg.pageSize, activityPg.page * activityPg.pageSize)} size="middle"
                  pagination={false}
                  columns={[
                    {
                      title: "活动", dataIndex: "title", width: 140, ellipsis: true,
                      // 用户需求：点活动名称看只读详情（领导看封面/内容/人数），不弹编辑
                      render: (t: string, r) => (
                        <span>
                          <Typography.Link onClick={() => openDetail(r)}>{t}</Typography.Link>
                          {r.series_id && (
                            <Tooltip title={r.series_weekly_text || "常驻活动"}>
                              <Tag color="cyan" style={{ marginLeft: 6 }}>常驻</Tag>
                            </Tooltip>
                          )}
                        </span>
                      ),
                    },
                    { title: "类型", dataIndex: "activity_type", width: 76, render: (t) => TYPE_OPTIONS.find((o) => o.value === t)?.label ?? t },
                    { title: "开始时间", dataIndex: "start_at", width: 120, render: (v) => <TimeText value={v} /> },
                    { title: "结束时间", dataIndex: "end_at", width: 120, render: (v) => (v ? <TimeText value={v} /> : "—") },
                    { title: "地点", dataIndex: "location", width: 100, ellipsis: true },
                    { title: "费用", dataIndex: "fee_display", width: 76 },
                    {
                      title: "名额", key: "quota", width: 74, render: (_, r) => (
                        <span>
                          {r.quota_used}/{r.max_quota}
                          {r.full ? <Tag color="red" style={{ marginLeft: 6 }}>满</Tag> : null}
                        </span>
                      ),
                    },
                    {
                      title: "状态", dataIndex: "status", width: 84, render: (s, r) => {
                        const label = activityStatusLabel({ status: s, start_at: r.start_at });
                        return <Tag color={activityStatusColor(label)}>{label}</Tag>;
                      },
                    },
                    {
                      title: "操作", key: "op", width: 280, fixed: "right" as const, render: (_, r) => {
                        const mode = activityEditMode(r);
                        return (
                        <Space>
                          <Tooltip title={mode === "none" ? "已取消的活动不可编辑" : ""}>
                            <Button
                              type="link"
                              size="small"
                              disabled={mode === "none"}
                              onClick={() => openEdit(r)}
                            >
                              {mode === "content" ? "编辑内容" : "编辑"}
                            </Button>
                          </Tooltip>
                          <Button type="link" size="small" onClick={() => openEnrollments(r)}>报名名单</Button>
                          {r.status === "published" && (
                            <Button type="link" size="small" danger onClick={() => onCancelActivity(r)}>取消活动</Button>
                          )}
                          <Button type="link" size="small" danger onClick={() => onDeleteActivity(r)}>删除</Button>
                        </Space>
                        );
                      },
                    },
                  ]}
                 scroll={{ x: "100%" }}/>
          <PaintHScrollbar auto />
                <PaintPagination current={activityPg.page} pageSize={activityPg.pageSize} total={activities.length} onChange={activityPg.onChange} listLimit={listLimit} />
              </>
            ),
          },
          {
            key: "series",
            label: "常驻活动",
            children: (
              <ActivitySeriesTab
                onViewSessions={(s: ActivitySeriesItem) => {
                  setSeriesFilter({ id: s.id, title: s.title });
                  activityPg.setPage(1);
                  setActiveTab("activities");
                }}
              />
            ),
          },
          ]}
        />
      </ListCard>

      <Drawer
        title={enrollActivity ? `《${enrollActivity.title}》报名名单` : ""}
        width={640} open={!!enrollActivity}
        onClose={() => setEnrollActivity(null)}
      >
        {/* PRD §9.2.1：扫码签到面板放报名抽屉顶部——馆员"先打开这场活动、再连着扫"，
            抽屉限制焦点范围（工具栏旁就是发布表单/搜索/筛选，自动聚焦会互相抢） */}
        <ScanCheckin
          open={!!enrollActivity}
          activityTitle={enrollActivity?.title}
          onSignedIn={() => { if (enrollActivity) openEnrollments(enrollActivity); }}
        />
        {enrollError && (
          <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
            {enrollError} · 名单未加载，不代表无人报名
            <Typography.Link onClick={() => { if (enrollActivity) openEnrollments(enrollActivity); }}
              style={{ marginLeft: 8 }}>重试</Typography.Link>
          </Typography.Text>
        )}
        <Table<EnrollmentItem> locale={{ emptyText: enrollError ? null : <PaintEmpty character="star" /> }}
          rowKey="id" dataSource={enrollments} size="small" pagination={false}
          columns={[
            { title: "孩子", dataIndex: "child_name", width: 90 },
            { title: "券码", dataIndex: "ticket_code", width: 160, render: (v) => <Typography.Text code style={{ fontSize: 12 }}>{v}</Typography.Text> },
            { title: "状态", dataIndex: "status", width: 100, render: (s) => <Tag color={STATUS_COLOR[s]}>{STATUS_LABEL[s] ?? s}</Tag> },
            { title: "签到时间", dataIndex: "checked_in_at", width: 160, render: (v) => v ? v.replace("T", " ").slice(0, 19) : "—" },
            { title: "报名时间", dataIndex: "created_at", render: (v) => v.replace("T", " ").slice(0, 19) },
          ]}
         scroll={{ x: "max-content" }}/>
          <PaintHScrollbar auto />
        {enrollActivity && <VisitorEnrollmentPanel activityId={enrollActivity.id} />}
      </Drawer>

      {/* 只读活动详情（2026-09-15）：领导视角——封面/内容/人数一眼看全，不改任何东西 */}
      <Drawer
        title={detailView ? `活动详情：${detailView.title}` : "活动详情"}
        width={720} open={!!detailView}
        onClose={() => setDetailView(null)}
        extra={detailView && (
          <Space>
            <Button size="small" onClick={() => { const d = detailView; setDetailView(null); openEnrollments(d); }}>
              报名名单
            </Button>
            <Tooltip title={activityEditMode(detailView) === "none" ? "已取消的活动不可编辑" : ""}>
              <Button
                size="small"
                disabled={activityEditMode(detailView) === "none"}
                onClick={() => { const d = detailView; setDetailView(null); openEdit(d); }}
              >
                {activityEditMode(detailView) === "content" ? "编辑内容" : "编辑"}
              </Button>
            </Tooltip>
          </Space>
        )}
      >
        {detailView && (
          <>
            {detailView.cover_url ? (
              <PreviewImage
                src={activityCoverUrl(detailView.id)}
                alt="活动封面"
                width="100%"
                height={200}
                radius={12}
                style={{ marginBottom: 12, border: "2px solid var(--color-border)" }}
              />
            ) : (
              <div style={{
                width: "100%", height: 90, display: "flex", alignItems: "center",
                justifyContent: "center", marginBottom: 12, color: "var(--color-text-secondary)",
                background: "var(--color-bg-subtle)", borderRadius: "var(--radius-base)",
                border: "2px dashed var(--color-border)",
              }}>
                未上传封面
              </div>
            )}

            <Space style={{ marginBottom: 12 }} wrap>
              <Tag color={activityStatusColor(activityStatusLabel(detailView))}>
                {activityStatusLabel(detailView)}
              </Tag>
              <Tag>{TYPE_OPTIONS.find((o) => o.value === detailView.activity_type)?.label ?? detailView.activity_type}</Tag>
              {detailView.series_id && <Tag color="cyan">常驻</Tag>}
              {detailView.enroll_rule === "non_member_once" && <Tag color="purple">仅非会员 · 每孩子限一次</Tag>}
              {detailView.member_only && <Tag color="purple">仅限会员</Tag>}
              {detailView.full && <Tag color="red">名额已满</Tag>}
            </Space>

            <Descriptions column={2} size="small" bordered style={{ marginBottom: 16 }}>
              <Descriptions.Item label="开始时间">{detailView.start_at.replace("T", " ").slice(0, 16)}</Descriptions.Item>
              <Descriptions.Item label="结束时间">
                {detailView.end_at ? detailView.end_at.replace("T", " ").slice(0, 16) : "未设置"}
              </Descriptions.Item>
              <Descriptions.Item label="报名截止">
                {detailView.enroll_deadline ? detailView.enroll_deadline.replace("T", " ").slice(0, 16) : "未设置"}
              </Descriptions.Item>
              <Descriptions.Item label="地点">{detailView.location || "—"}</Descriptions.Item>
              <Descriptions.Item label="费用">{detailView.fee_display}</Descriptions.Item>
              <Descriptions.Item label="名额">
                {detailView.max_quota} 人（已占 {detailView.quota_used}，剩余 {detailView.quota_left}）
              </Descriptions.Item>
              <Descriptions.Item label="创建时间">
                {detailView.created_at ? detailView.created_at.replace("T", " ").slice(0, 16) : "—"}
              </Descriptions.Item>
              {detailView.series_weekly_text && (
                <Descriptions.Item label="常驻排期">{detailView.series_weekly_text}</Descriptions.Item>
              )}
            </Descriptions>

            {/* 人数口径写清楚，避免"报名人数"三种算法各说各话 */}
            <Descriptions column={3} size="small" bordered style={{ marginBottom: 16 }}>
              <Descriptions.Item label="已缴费待参加">{detailView.enrolled_count} 人</Descriptions.Item>
              <Descriptions.Item label="已签到">{detailView.checked_in_count} 人</Descriptions.Item>
              <Descriptions.Item label="待收款">{detailView.pending_count} 人</Descriptions.Item>
            </Descriptions>

            <Typography.Title level={5} style={{ fontFamily: "var(--font-heading)" }}>活动介绍</Typography.Title>
            <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>
              {detailView.description || "（未填写活动介绍）"}
            </Typography.Paragraph>

            <Typography.Title level={5} style={{ fontFamily: "var(--font-heading)" }}>图文详情</Typography.Title>
            <ActivityDetailBlocksView activityId={detailView.id} blocks={detailView.detail_blocks} />
          </>
        )}
      </Drawer>

      <Modal
        title={editTarget ? (contentOnly ? "编辑活动内容" : "编辑活动") : "发布活动"} open={createOpen}
        okText={editTarget ? (contentOnly ? "保存内容" : "保存") : "发布"} cancelText="取消" destroyOnHidden
        onOk={editTarget ? onEditSave : onCreate}
        onCancel={() => { setCreateOpen(false); setEditTarget(null); }} width={720}
      >
        {contentOnly && (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 12 }}
            message={editTarget?.status === "finished" ? "活动已结束，可维护历史回顾内容" : "活动已开始，基础信息已锁定"}
            description={
              editTarget?.status === "finished"
                ? "时间、地点、名额、费用与报名设置不可修改；仍可编辑活动名称、活动介绍、封面和图文详情，用于持续补充历史回顾。标题/介绍/封面和图文详情点底部「保存内容」一并保存。"
                : "开始时间、地点、名额、费用与报名设置不可修改；可延长结束时间（只能向后延且晚于当前时间），并可编辑活动名称、活动介绍、封面和图文详情。标题/介绍/新结束时间/封面和图文详情点底部「保存内容」一并保存。"
            }
          />
        )}
        {editTarget && (
          <div style={{ marginBottom: 12 }}>
            {/* T45：封面上传/预览（Q8 批复编辑白名单内） */}
            {editCover && (
              <PreviewImage
                src={editCover}
                alt="封面"
                width={120}
                height={68}
                style={{ marginRight: 12 }}
              />
            )}
            <Upload accept="image/*" showUploadList={false} beforeUpload={onCoverUpload}>
              <Button icon={<UploadOutlined />}>上传封面</Button>
            </Upload>
          </div>
        )}
        <Form form={form} layout="vertical" initialValues={{ activity_type: "book_club", fee: 0, member_only: true }}>
          <Form.Item name="title" label="活动名称" rules={[{ required: true }]}>
            <Input placeholder="如：周六英文绘本读书会" />
          </Form.Item>
          <Space size="middle">
            <Form.Item name="activity_type" label="类型" rules={[{ required: true }]}
              extra={editTarget ? "类型创建后不可修改（Q8 批复）" : undefined}>
              <Select options={TYPE_OPTIONS} style={{ width: 150 }} disabled={!!editTarget} />
            </Form.Item>
            <Form.Item name="start_at" label="开始时间" rules={[{ required: true }]}>
              <DatePicker showTime style={{ width: 200 }} disabled={contentOnly} />
            </Form.Item>
            <Form.Item
              name="end_at"
              label="结束时间"
              rules={[
                { required: true, message: "结束时间必填（签到窗=开始前60分钟~结束后30分钟）" },
                ...(canExtendEnd
                  ? [
                      {
                        validator: (_: unknown, value: Dayjs | null) => {
                          if (!value) return Promise.resolve();
                          const oldEnd = editTarget?.end_at ? dayjs(editTarget.end_at) : null;
                          if (oldEnd && value.isSame(oldEnd)) return Promise.resolve();
                          if (oldEnd && value.isBefore(oldEnd)) {
                            return Promise.reject(new Error("活动已开始，只能延长结束时间，不能缩短"));
                          }
                          if (!value.isAfter(dayjs())) {
                            return Promise.reject(new Error("延长后的结束时间必须晚于当前时间"));
                          }
                          return Promise.resolve();
                        },
                      },
                    ]
                  : []),
              ]}
              extra={canExtendEnd ? "活动进行中：只能把结束时间往后延长，不能缩短" : undefined}
            >
              <DatePicker showTime style={{ width: 200 }} disabled={contentOnly && !canExtendEnd} />
            </Form.Item>
          </Space>
          <Form.Item name="location" label="地点">
            <Input placeholder="馆内一层阅读区" disabled={contentOnly} />
          </Form.Item>
          <Space size="middle">
            <Form.Item name="max_quota" label="最大报名人数" rules={[{ required: true }]}>
              <InputNumber min={1} style={{ width: 130 }} disabled={contentOnly} />
            </Form.Item>
            <Form.Item name="fee" label="费用（0=免费）">
              <InputNumber min={0} style={{ width: 130 }} disabled={contentOnly} />
            </Form.Item>
            <Form.Item name="member_only" label="仅限会员（默认开启）" valuePropName="checked">
              <Switch disabled={contentOnly} />
            </Form.Item>
          </Space>
          <Form.Item name="enroll_deadline" label="报名截止（可选）">
            <DatePicker showTime style={{ width: 200 }} disabled={contentOnly} />
          </Form.Item>
          <Form.Item name="description" label="活动介绍">
            <Input.TextArea rows={3} />
          </Form.Item>
        </Form>

        {/* 图文详情（2026-09-20 客户需求「像公众号一样，吸引人参加」）：活动开始后仍可编辑。
            批 310：与主表单共用底部「保存 / 保存内容」，不再有独立保存按钮，避免运营漏点。 */}
        {editTarget && (
          <>
            <Divider style={{ margin: "8px 0 12px" }}>图文详情（活动详情页展示）</Divider>
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              message="照片合规：只放不含可辨识孩子的图（场景 / 物品 / 背影，或做马赛克）"
              description="段落用来写活动亮点、往期回顾；图片建议横图，上传后自动压成 JPEG（长边 1200）。"
            />
            <div className="detail-block-editor">
              {detailBlocks.length === 0 && (
                <div className="detail-empty">还没有图文内容——加一段介绍或几张现场图，家长端会更有吸引力。</div>
              )}
              {detailBlocks.map((b, i) => (
                <div key={`${b.type}-${i}`} className="detail-block-row">
                  <div className="detail-block-body">
                    {b.type === "paragraph" ? (
                      <Input.TextArea
                        rows={3}
                        value={b.text || ""}
                        placeholder="段落文字（活动亮点 / 内容安排 / 往期回顾…）"
                        onChange={(e) => setDetailBlocks(detailBlocks.map((b, k) => (
                          k === i ? { ...b, text: e.target.value } : b
                        )))}
                      />
                    ) : (
                      <Space align="start" size={12}>
                        <PreviewImage
                          src={activityDetailImageUrl(editTarget.id, detailImageName(b.path || ""))}
                          alt="配图"
                          width={120}
                          height={80}
                        />
                        <Input
                          style={{ width: 260 }}
                          value={b.caption || ""}
                          placeholder="图注（可选，如「上次活动现场」）"
                          onChange={(e) => setDetailBlocks(detailBlocks.map((b, k) => (
                            k === i ? { ...b, caption: e.target.value } : b
                          )))}
                        />
                      </Space>
                    )}
                  </div>
                  <Space direction="vertical" size={4}>
                    <Button size="small" icon={<ArrowUpOutlined />} disabled={i === 0}
                      onClick={() => moveBlock(i, -1)} />
                    <Button size="small" icon={<ArrowDownOutlined />} disabled={i === detailBlocks.length - 1}
                      onClick={() => moveBlock(i, 1)} />
                    <Button size="small" danger icon={<DeleteOutlined />}
                      onClick={() => setDetailBlocks(detailBlocks.filter((_, k) => k !== i))} />
                  </Space>
                </div>
              ))}
            </div>
            <Space style={{ marginTop: 8 }} wrap>
              <Button icon={<PlusOutlined />}
                onClick={() => setDetailBlocks([...detailBlocks, { type: "paragraph", text: "" }])}>
                添加段落
              </Button>
              <Upload accept="image/*" showUploadList={false} beforeUpload={onDetailImageUpload}>
                <Button icon={<PictureOutlined />}>添加图片</Button>
              </Upload>
              <Typography.Text type="secondary">
                共 {detailBlocks.length} 块（图片 {detailBlocks.filter((b) => b.type === "image").length}/30）· 图文详情随底部保存一并保存
              </Typography.Text>
            </Space>
          </>
        )}
      </Modal>
    </div>
  );
}
