// pages/ActivitySeriesTab.tsx — 线下活动「常驻活动」页签（批 308：常驻 99 元亲子课）
//
// 常驻规则 = 每周固定排期模板 + 自动生成未来 8 周独立场次；场次仍走「活动列表」的
// 报名/签到/退款/内容维护链路。本组件只管规则维护与生成结果回执。
import dayjs, { type Dayjs } from "dayjs";
import { PlusOutlined, UploadOutlined } from "@ant-design/icons";
import {
  Alert,
  App as AntdApp,
  Button,
  DatePicker,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Switch,
  Table,
  TimePicker,
  Tag,
  Tooltip,
  Typography,
  Upload,
} from "antd";
import { useCallback, useEffect, useState } from "react";

import PreviewImage from "../components/PreviewImage";
import PaintEmpty from "../components/PaintEmpty";
import PaintPagination from "../components/PaintPagination";
import { PaintHScrollbar } from "../components/PaintHScrollbar";
import ListCard from "../components/ListCard";
import { usePaintPagination } from "../hooks/usePaintPagination";
import {
  activitySeriesCoverUrl,
  apiCreateActivitySeries,
  apiListActivitySeries,
  apiPauseActivitySeries,
  apiResumeActivitySeries,
  apiUpdateActivitySeries,
  apiUploadActivitySeriesCover,
  type ActivitySeriesBody,
  type ActivitySeriesItem,
  type ActivitySeriesMutation,
} from "../api/activities";

const TYPE_OPTIONS = [
  { value: "lecture", label: "宣讲会" },
  { value: "book_club", label: "读书会" },
  { value: "experience_sharing", label: "经验交流会" },
  { value: "award_ceremony", label: "颁奖盛典" },
  { value: "theme_reading", label: "主题阅读活动" },
  { value: "parent_child", label: "亲子活动" },
];
const WEEKDAY_OPTIONS = [
  { value: 1, label: "周一" },
  { value: 2, label: "周二" },
  { value: 3, label: "周三" },
  { value: 4, label: "周四" },
  { value: 5, label: "周五" },
  { value: 6, label: "周六" },
  { value: 7, label: "周日" },
];
const RULE_OPTIONS = [
  { value: "non_member_once", label: "99 元体验课（仅非会员 · 每孩子限一次）" },
  { value: "standard", label: "普通活动规则（按是否仅限会员）" },
];

interface SeriesFormValues {
  title: string;
  activity_type: string;
  weekday: number;
  start_time: Dayjs;
  duration_minutes: number;
  first_date: Dayjs;
  end_date?: Dayjs | null;
  location?: string;
  max_quota: number;
  fee: number;
  enroll_rule: string;
  member_only?: boolean;
  enroll_deadline_hours_before: number;
  description?: string;
}

function timeToDayjs(t: string): Dayjs {
  const [h, m] = t.split(":");
  return dayjs().hour(Number(h)).minute(Number(m)).second(0);
}

function isoWeekday(d: Dayjs): number {
  const w = d.day();
  return w === 0 ? 7 : w;
}

function statsText(r: ActivitySeriesMutation): string {
  const parts = [`同步 ${r.updated} 场`, `新建 ${r.generated} 场`, `取消 ${r.cancelled} 场`];
  if (r.protected > 0) parts.push(`保留 ${r.protected} 场已有报名`);
  return parts.join("，");
}

export default function ActivitySeriesTab({
  onViewSessions,
}: {
  onViewSessions: (s: ActivitySeriesItem) => void;
}) {
  const { message, modal } = AntdApp.useApp();
  const [rows, setRows] = useState<ActivitySeriesItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState("");
  const [listLimit, setListLimit] = useState<number | null>(null);
  const pg = usePaintPagination();
  const [form] = Form.useForm<SeriesFormValues>();
  const enrollRule = Form.useWatch("enroll_rule", form);

  const [open, setOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<ActivitySeriesItem | null>(null);
  const [saving, setSaving] = useState(false);
  const [coverFile, setCoverFile] = useState<File | null>(null);
  const [coverBust, setCoverBust] = useState(0);

  const load = useCallback(() => {
    setLoading(true);
    apiListActivitySeries()
      .then((r) => {
        setRows(r.items);
        setListLimit(r.limit);
        setListError("");
      })
      .catch((e: Error) => setListError(e.message || "常驻活动加载失败"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { load(); }, [load]);

  const openCreate = () => {
    const first = dayjs().add(2, "day");
    setEditTarget(null);
    setCoverFile(null);
    form.resetFields();
    form.setFieldsValue({
      activity_type: "parent_child",
      weekday: isoWeekday(first),
      start_time: timeToDayjs("10:00"),
      duration_minutes: 90,
      first_date: first,
      end_date: null,
      location: "",
      max_quota: 12,
      fee: 99,
      enroll_rule: "non_member_once",
      member_only: false,
      enroll_deadline_hours_before: 0,
      description: "",
    });
    setOpen(true);
  };

  const openEdit = (s: ActivitySeriesItem) => {
    setEditTarget(s);
    setCoverFile(null);
    setCoverBust((n) => n + 1);
    form.resetFields();
    form.setFieldsValue({
      title: s.title,
      activity_type: s.activity_type,
      weekday: s.weekday,
      start_time: timeToDayjs(s.start_time),
      duration_minutes: s.duration_minutes,
      first_date: dayjs(s.first_date),
      end_date: s.end_date ? dayjs(s.end_date) : null,
      location: s.location,
      max_quota: s.max_quota,
      fee: Number(s.fee),
      enroll_rule: s.enroll_rule,
      member_only: s.member_only,
      enroll_deadline_hours_before: s.enroll_deadline_hours_before,
      description: s.description || "",
    });
    setOpen(true);
  };

  const onSave = async () => {
    const v = await form.validateFields();
    const body: ActivitySeriesBody = {
      title: v.title.trim(),
      activity_type: v.activity_type,
      weekday: v.weekday,
      start_time: v.start_time.format("HH:mm"),
      duration_minutes: v.duration_minutes,
      first_date: v.first_date.format("YYYY-MM-DD"),
      end_date: v.end_date ? v.end_date.format("YYYY-MM-DD") : null,
      location: v.location || "",
      max_quota: v.max_quota,
      fee: v.fee ?? 0,
      enroll_rule: v.enroll_rule,
      member_only: v.enroll_rule === "non_member_once" ? false : (v.member_only ?? false),
      enroll_deadline_hours_before: v.enroll_deadline_hours_before ?? 0,
      description: v.description || undefined,
    };
    setSaving(true);
    try {
      const res = editTarget
        ? await apiUpdateActivitySeries(editTarget.id, body)
        : await apiCreateActivitySeries(body);
      const sid = res.series.id;
      if (coverFile) {
        try {
          await apiUploadActivitySeriesCover(sid, coverFile);
        } catch (e) {
          message.warning(`规则已保存，但封面上传失败：${(e as Error).message}`);
        }
      }
      message.success(
        editTarget
          ? `规则已保存（${statsText(res)}）`
          : `常驻活动已创建，已生成 ${res.generated} 场未来场次`,
      );
      setOpen(false);
      setEditTarget(null);
      setCoverFile(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const onTogglePause = (s: ActivitySeriesItem) => {
    if (s.status === "active") {
      modal.confirm({
        title: "暂停生成新场次",
        content: "暂停后不再自动生成新场次；已生成的场次保留，仍可正常报名。恢复后自动补满未来 8 周。",
        okText: "暂停生成",
        onOk: async () => {
          try {
            await apiPauseActivitySeries(s.id);
            message.success("已暂停生成新场次");
            load();
          } catch (e) {
            message.error((e as Error).message);
          }
        },
      });
      return;
    }
    apiResumeActivitySeries(s.id)
      .then((r) => {
        message.success(`已恢复，补生成 ${r.generated} 场`);
        load();
      })
      .catch((e: Error) => message.error(e.message));
  };

  return (
    <>
      <ListCard
        title="常驻活动规则"
        count={`共 ${rows.length} 条`}
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
            新建常驻活动
          </Button>
        }
      >
        {listError && (
          <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
            {listError} · 本次刷新失败：列表可能不是最新的（请重试）
            <Typography.Link onClick={load} style={{ marginLeft: 8 }}>重试</Typography.Link>
          </Typography.Text>
        )}
        <Table<ActivitySeriesItem>
          rowKey="id"
          loading={loading}
          dataSource={rows.slice((pg.page - 1) * pg.pageSize, pg.page * pg.pageSize)}
          size="middle"
          pagination={false}
          locale={{ emptyText: listError ? null : <PaintEmpty character="star" /> }}
          columns={[
            {
              title: "活动名称",
              dataIndex: "title",
              width: 180,
              ellipsis: true,
              render: (t: string, r) => (
                <Space size={4}>
                  <span title={t}>{t}</span>
                  {r.enroll_rule === "non_member_once" && <Tag color="purple">99 元体验课</Tag>}
                </Space>
              ),
            },
            {
              title: "类型",
              dataIndex: "activity_type",
              width: 90,
              render: (t: string) => TYPE_OPTIONS.find((o) => o.value === t)?.label ?? t,
            },
            {
              title: "每周时间",
              key: "weekly",
              width: 170,
              render: (_, r) => `${r.weekly_text} · ${r.duration_minutes} 分钟`,
            },
            {
              title: "首期 / 结束",
              key: "dates",
              width: 190,
              render: (_, r) => `${r.first_date} ~ ${r.end_date || "长期"}`,
            },
            { title: "地点", dataIndex: "location", width: 120, ellipsis: true },
            {
              title: "名额",
              dataIndex: "max_quota",
              width: 70,
            },
            { title: "费用", dataIndex: "fee_display", width: 84 },
            {
              title: "报名规则",
              dataIndex: "enroll_rule_label",
              width: 160,
              ellipsis: true,
            },
            {
              title: "状态",
              dataIndex: "status",
              width: 80,
              render: (v: string) => (
                <Tag color={v === "active" ? "green" : "default"}>
                  {v === "active" ? "启用" : "暂停"}
                </Tag>
              ),
            },
            {
              title: "未来场次",
              dataIndex: "future_sessions",
              width: 90,
              render: (v: number) => `${v} 场`,
            },
            {
              title: "操作",
              key: "op",
              width: 200,
              fixed: "right" as const,
              render: (_, r) => (
                <Space>
                  <Button type="link" size="small" onClick={() => openEdit(r)}>编辑</Button>
                  <Button type="link" size="small" onClick={() => onTogglePause(r)}>
                    {r.status === "active" ? "暂停" : "恢复"}
                  </Button>
                  <Tooltip title="在活动列表中查看该规则生成的全部场次">
                    <Button type="link" size="small" onClick={() => onViewSessions(r)}>
                      查看场次
                    </Button>
                  </Tooltip>
                </Space>
              ),
            },
          ]}
          scroll={{ x: "100%" }}
        />
        <PaintHScrollbar auto />
        <PaintPagination
          current={pg.page}
          pageSize={pg.pageSize}
          total={rows.length}
          onChange={pg.onChange}
          listLimit={listLimit}
        />
      </ListCard>

      <Modal
        title={editTarget ? "编辑常驻活动" : "新建常驻活动"}
        open={open}
        okText={editTarget ? "保存" : "创建并生成场次"}
        cancelText="取消"
        confirmLoading={saving}
        onOk={onSave}
        onCancel={() => { setOpen(false); setEditTarget(null); }}
        width={760}
        destroyOnHidden
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="保存后自动生成「今天起未来 8 周」的每周场次"
          description="修改名称/费用/地点/名额时只同步未开始且无报名的未来场次，已有报名的场次保持原条件不改。改星期/时间/首次日期/结束日期时，空闲的未来场次按新排期取消并重建。"
        />
        {editTarget && (
          <div style={{ marginBottom: 12 }}>
            {editTarget.cover_path && !coverFile && (
              <PreviewImage
                src={`${activitySeriesCoverUrl(editTarget.id)}&t=${coverBust}`}
                alt="常驻活动封面"
                width={120}
                height={68}
                style={{ marginRight: 12 }}
              />
            )}
            {coverFile && (
              <Typography.Text style={{ marginRight: 12 }}>
                已选封面：{coverFile.name}（保存后上传）
              </Typography.Text>
            )}
            <Upload
              accept="image/*"
              showUploadList={false}
              beforeUpload={(file) => { setCoverFile(file as File); return false; }}
            >
              <Button icon={<UploadOutlined />}>选择封面</Button>
            </Upload>
          </div>
        )}
        {!editTarget && (
          <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
            封面可在创建后点「编辑」上传；保存为横图（建议 1200×675）。
          </Typography.Paragraph>
        )}
        <Form form={form} layout="vertical">
          <Form.Item name="title" label="活动名称" rules={[{ required: true, message: "请输入活动名称" }]}>
            <Input placeholder="如：99 元亲子体验课" maxLength={120} />
          </Form.Item>
          <Space size="middle" wrap>
            <Form.Item name="activity_type" label="类型" rules={[{ required: true }]}>
              <Select options={TYPE_OPTIONS} style={{ width: 160 }} />
            </Form.Item>
            <Form.Item name="weekday" label="每周几" rules={[{ required: true }]}>
              <Select options={WEEKDAY_OPTIONS} style={{ width: 110 }} />
            </Form.Item>
            <Form.Item name="start_time" label="开始时间" rules={[{ required: true }]}>
              <TimePicker format="HH:mm" minuteStep={5} style={{ width: 130 }} />
            </Form.Item>
            <Form.Item name="duration_minutes" label="单场时长（分钟）" rules={[{ required: true }]}>
              <InputNumber min={15} max={480} style={{ width: 140 }} />
            </Form.Item>
          </Space>
          <Space size="middle" wrap>
            <Form.Item
              name="first_date"
              label="首次开课日期"
              rules={[{ required: true, message: "请选择首次开课日期" }]}
              extra="选择日期后自动匹配该日期的星期"
            >
              <DatePicker
                format="YYYY-MM-DD"
                onChange={(d) => { if (d) form.setFieldValue("weekday", isoWeekday(d)); }}
              />
            </Form.Item>
            <Form.Item name="end_date" label="结束日期（可选，留空长期）">
              <DatePicker format="YYYY-MM-DD" />
            </Form.Item>
            <Form.Item name="enroll_deadline_hours_before" label="开课前截止报名（小时，0=不限）">
              <InputNumber min={0} max={720} style={{ width: 200 }} />
            </Form.Item>
          </Space>
          <Form.Item name="location" label="地点">
            <Input placeholder="馆内一层阅读区" maxLength={200} />
          </Form.Item>
          <Space size="middle" wrap>
            <Form.Item name="max_quota" label="每场名额" rules={[{ required: true }]}>
              <InputNumber min={1} max={1000} style={{ width: 120 }} />
            </Form.Item>
            <Form.Item name="fee" label="每场费用（元）" rules={[{ required: true }]}>
              <InputNumber min={0} precision={2} style={{ width: 130 }} />
            </Form.Item>
            <Form.Item name="enroll_rule" label="报名资格规则" rules={[{ required: true }]}>
              <Select options={RULE_OPTIONS} style={{ width: 320 }} />
            </Form.Item>
            <Form.Item name="member_only" label="仅限会员" valuePropName="checked">
              <Switch disabled={enrollRule === "non_member_once"} />
            </Form.Item>
          </Space>
          {enrollRule === "non_member_once" && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message="仅非会员可报名；每个孩子终身只能实际参加一次"
              description="观察期/待评估/正式会员不可报名；孩子已有其它场次的有效报名时也不可再报；已签到永久锁定，取消或退款且未签到可恢复资格。"
            />
          )}
          <Form.Item name="description" label="活动介绍">
            <Input.TextArea rows={3} maxLength={2000} placeholder="每场都会复制这段介绍，可在单场继续编辑" />
          </Form.Item>
        </Form>
      </Modal>
    </>
  );
}
