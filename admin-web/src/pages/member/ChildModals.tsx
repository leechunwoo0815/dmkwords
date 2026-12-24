// 孩子相关的四件 UI（第两百一十一批：从 MemberManage.tsx 抽出）
//
//  · ChildCreateModal    为孩子建档（含"找不到家长就地建档"）
//  · ChildEditModal      编辑孩子资料（有订单时锁姓名/性别与已填写的生日；未填生日可补录；AR 只升不降）
//  · ObservationModal    评估报告（上传 + 历史查看）
//  · ReadingProfileDrawer 阅读档案（只读）
//
// 取数、校验、脏数据挽留都收在组件内；父页只传"打开的是哪个孩子"和成功后要刷新的回调。
import { App as AntdApp, Button, DatePicker, Descriptions, Divider, Drawer, Form, Image, Input, List, Modal, Radio, Select, Space, Typography, Upload } from "antd";
import type { UploadFile } from "antd";
import dayjs from "dayjs";
import { useEffect, useRef, useState } from "react";

import {
  apiCreateChild,
  apiCreateParent,
  apiSearchParents,
  apiUpdateChild,
  type Child,
  type Parent,
} from "../../api/members";
import {
  apiListObservation,
  apiObservationImageUrl,
  apiUploadObservation,
  type ObservationReportRow,
} from "../../api/observation";
import { apiGetChildReading, type ChildReadingProfile } from "../../api/reservations";
import AvatarPicker from "../../components/AvatarPicker";
import PaintEmpty from "../../components/PaintEmpty";
import { CHILD_GRADE_OPTIONS, childGradeOptionsWith } from "../../constants/child-grade";
import { useDiscardGuard } from "./useDiscardGuard";
import { createLatestRequest } from "../../utils/latestRequest";

/** 全屏干净预览的打开回调（父页持有唯一 viewer 实例） */
export type OpenImage = (url: string, onClose?: () => void) => void;

export function ChildCreateModal({
  open,
  presetParent,
  onClose,
  onCreated,
}: {
  open: boolean;
  /** 从"家长"行点「添加孩子」或刚新建完家长时带进来：预选该家长 */
  presetParent: Parent | null;
  onClose: () => void;
  /** 建档成功：父页回到第 1 页刷新列表 */
  onCreated: (childName: string) => void;
}) {
  const { message } = AntdApp.useApp();
  const [form] = Form.useForm();
  const guard = useDiscardGuard();
  // W1 建档家长远程搜索
  const [parentOptions, setParentOptions] = useState<Parent[]>([]);
  const [parentSearching, setParentSearching] = useState(false);
  const parentSearchTimer = useRef<number>();
  const parentSearchSeq = useRef(createLatestRequest());
  useEffect(() => () => window.clearTimeout(parentSearchTimer.current), []);
  // 手机号一键建档（内联新建家长）
  const [newParentOpen, setNewParentOpen] = useState(false);
  const [newParentName, setNewParentName] = useState("");
  const [newParentPhone, setNewParentPhone] = useState("");
  const [newParentSaving, setNewParentSaving] = useState(false);

  const searchParents = (kw: string) => {
    window.clearTimeout(parentSearchTimer.current);
    if (!kw.trim()) {
      // WM3-B4：空关键字=默认展示最新 5 位（后端 ParentService.search(None) id 倒序）
      // 建档选择器的远程搜索下拉：空列表 = 本次无候选（重输关键词即重试），不是"没有家长"的结论
      const token = parentSearchSeq.current.begin();
      apiSearchParents("")
        .then((list) => {
          if (parentSearchSeq.current.isLatest(token)) setParentOptions(list.slice(0, 5));
        })
        // A1-ok: 搜索下拉兜底，非列表结论（重输关键词即重试）
        .catch(() => {
          if (parentSearchSeq.current.isLatest(token)) setParentOptions([]);
        });
      return;
    }
    parentSearchTimer.current = window.setTimeout(() => {
      const token = parentSearchSeq.current.begin();
      setParentSearching(true);
      apiSearchParents(kw.trim())
        .then((list) => {
          if (parentSearchSeq.current.isLatest(token)) setParentOptions(list);
        })
        // A1-ok: 建档搜索下拉兜底，非列表结论（重输关键词即重试；与空关键字分支同口径）
        .catch(() => {
          // A1-ok: 建档搜索下拉兜底，非列表结论（重输关键词即重试；与空关键字分支同口径）
          if (parentSearchSeq.current.isLatest(token)) setParentOptions([]);
        })
        .finally(() => {
          if (parentSearchSeq.current.isLatest(token)) setParentSearching(false);
        });
    }, 300);
  };

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    setNewParentOpen(false);
    if (presetParent) {
      setParentOptions([presetParent]);
      form.setFieldsValue({ parent_id: presetParent.id });
      return;
    }
    // WM3-B4：建档弹窗打开即拉最新家长前 5 位，预选第一位（仍可改选/搜索）
    let alive = true;
    apiSearchParents("")
      .then((list) => {
        if (!alive) return;
        setParentOptions(list.slice(0, 5));
        const latest = list[0];
        if (latest) form.setFieldsValue({ parent_id: latest.id });
      })
      // A1-ok: 建档家长预选兜底——预选失败不阻塞建档，家长选择器仍可手选/搜索
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [open, presetParent, form]);

  // 第一百九十五批：查不到家长 → 就地新建并选中（一个弹窗完成建档）
  const onCreateParentInline = async () => {
    const name = newParentName.trim();
    const phone = newParentPhone.trim();
    if (!name || !/^\d{11}$/.test(phone)) {
      message.error("请填写家长姓名与 11 位手机号");
      return;
    }
    setNewParentSaving(true);
    try {
      const parent = await apiCreateParent({ name, phone });
      setParentOptions((prev) => [parent, ...prev.filter((x) => x.id !== parent.id)]);
      form.setFieldValue("parent_id", parent.id);
      message.success(`家长 ${parent.name} 已建档并选中`);
      setNewParentOpen(false);
      setNewParentName("");
      setNewParentPhone("");
    } catch (e) {
      message.error(e instanceof Error ? e.message : "新建家长失败");
    } finally {
      setNewParentSaving(false);
    }
  };

  return (
    <Modal
      title="为孩子建档"
      open={open}
      okText="创建"
      cancelText="取消"
      destroyOnHidden
      onOk={async () => {
        const v = await form.validateFields();
        try {
          await apiCreateChild(v.parent_id, {
            name: v.name,
            english_name: v.english_name || undefined,
            gender: v.gender,
            // 批 310：生日原先漏传（选了也不落库）→ 传 YYYY-MM-DD；未选不传
            birthday: v.birthday ? dayjs(v.birthday).format("YYYY-MM-DD") : undefined,
            grade: v.grade ?? "",
            ar_level: v.ar_level || undefined,
            avatar: v.avatar || undefined,
          });
          message.success(`孩子 ${v.name} 建档成功（会员状态：未入会）`);
          onCreated(v.name);
          onClose();
        } catch (e) {
          message.error(e instanceof Error ? e.message : "创建失败");
        }
      }}
      onCancel={() =>
        guard(form.isFieldsTouched(), () => {
          onClose();
          form.resetFields();
        })
      }
    >
      <Form form={form} layout="vertical">
        <Form.Item name="parent_id" label="所属家长" rules={[{ required: true }]} extra="输入家长手机号或姓名搜索选择">
          <Select
            showSearch
            placeholder="搜索家长（姓名 / 手机号）"
            filterOption={false}
            options={parentOptions.map((p) => ({ value: p.id, label: `${p.name}（${p.phone}）` }))}
            onSearch={searchParents}
            loading={parentSearching}
            notFoundContent={null}
          />
        </Form.Item>
        {/* 第一百九十五批：手机号一键建档——查不到家长就地新建，不必先切到家长页 */}
        <Form.Item label=" " colon={false} style={{ marginTop: -16, marginBottom: 8 }}>
          {newParentOpen ? (
            <Space wrap>
              <Input
                placeholder="家长姓名"
                value={newParentName}
                onChange={(e) => setNewParentName(e.target.value)}
                style={{ width: 120 }}
              />
              <Input
                placeholder="11 位手机号"
                value={newParentPhone}
                onChange={(e) => setNewParentPhone(e.target.value)}
                maxLength={11}
                style={{ width: 150 }}
              />
              <Button size="small" type="primary" loading={newParentSaving} onClick={() => void onCreateParentInline()}>
                新建并选中
              </Button>
              <Button size="small" type="link" onClick={() => setNewParentOpen(false)}>
                取消
              </Button>
            </Space>
          ) : (
            <Button size="small" type="link" onClick={() => setNewParentOpen(true)}>
              找不到家长？输入手机号直接新建
            </Button>
          )}
        </Form.Item>
        <Form.Item name="name" label="孩子姓名" rules={[{ required: true }]}>
          <Input />
        </Form.Item>
        <Form.Item name="english_name" label="英文名（榜单展示用）">
          <Input />
        </Form.Item>
        <Form.Item name="gender" label="性别" rules={[{ required: true, message: "请选择性别（必填）" }]}>
          <Radio.Group options={[{ value: 1, label: "男" }, { value: 2, label: "女" }]} />
        </Form.Item>
        <Form.Item name="birthday" label="生日（选填，可后补）">
          <DatePicker
            style={{ width: "100%" }}
            placeholder="点击选择日期"
            format="YYYY-MM-DD"
            disabledDate={(d) => d && (d.isAfter(dayjs(), "day") || d.isBefore(dayjs("2000-01-01"), "day"))}
          />
        </Form.Item>
        <Form.Item name="grade" label="年级（上海五四制）">
          <Select showSearch allowClear placeholder="选择在读年级" options={CHILD_GRADE_OPTIONS} />
        </Form.Item>
        <Form.Item
          name="ar_level"
          label="AR 值（老师评估，只升不降）"
          extra="可不填；首次填写任意非负数字（如 3.5），建档后仍可在编辑里调整"
        >
          <Input maxLength={10} placeholder="如 3.5" />
        </Form.Item>
        <Form.Item name="avatar" label="头像（系统内置，可后改）">
          <AvatarPicker />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export function ChildEditModal({
  child,
  onClose,
  onSaved,
}: {
  child: Child | null;
  onClose: () => void;
  /** 保存成功：父页刷新当前页列表 */
  onSaved: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [form] = Form.useForm();
  const guard = useDiscardGuard();
  // 有订单：姓名/性别锁定；生日**只在已填过时锁定**，从未填过的老会员允许补录一次
  const birthdayLocked = Boolean(child?.has_orders && child?.birthday);

  useEffect(() => {
    if (!child) return;
    form.setFieldsValue({
      name: child.name,
      english_name: child.english_name || "",
      gender: child.gender ?? undefined,
      birthday: child.birthday ? dayjs(child.birthday) : undefined,
      grade: child.grade || "",
      ar_level: child.ar_level || "",
      avatar: child.avatar || "",
    });
  }, [child, form]);

  return (
    <Modal
      title={`编辑孩子资料 — ${child?.name ?? ""}`}
      open={!!child}
      okText="保存"
      cancelText="取消"
      destroyOnHidden
      onOk={async () => {
        if (!child) return;
        try {
          const v = await form.validateFields();
          // P2-60（第八轮）：**`|| undefined` 表达不了"清空"**——字段被省略 = 后端视为"不改"，
          // 于是英文名/年级/生日**永远清不掉**（表单里删掉、保存后原值还在）。
          // 口径：文本字段送**空串**（后端 `english_name or None` 落 NULL）；日期字段送 **null**
          // （后端按"显式传 null"清空，见 `update_profile(clear_birthday=...)`）。
          // R11-d2/A10：AR 只升不降——清空不能被静默吞掉（`|| undefined` 丢键后仍提示"已保存"）
          if (child.ar_level && !v.ar_level) {
            message.warning("AR 值只升不降，不能清空；如需修正请联系技术");
            return;
          }
          await apiUpdateChild(child.id, {
            name: v.name || undefined,
            gender: v.gender ?? undefined,
            // P1-5（第九轮审查）：控件是 `<Input>`（值恒为字符串），原写法 `v.birthday.format(...)`
            // 打在字符串上必抛 `TypeError: v.birthday.format is not a function` → **保存整体失败**
            // （姓名/英文名/年级一起存不进去，且只弹一句报错）。统一按字符串送；空串 = 清空
            // （后端 schema `birthday: date | None` 会把非法格式挡成 422，错误文案走上面的 catch）。
            // 第一百九十五批：控件已换成 DatePicker（值是 dayjs）→ 统一格式化成 YYYY-MM-DD 字符串；
            // 空值送 null 表示**清空**（后端按"显式传 null"处理）
            birthday: v.birthday ? dayjs(v.birthday).format("YYYY-MM-DD") : null,
            english_name: v.english_name ?? "",
            grade: v.grade ?? "",
            ar_level: v.ar_level || undefined,
            avatar: v.avatar ?? "",
          });
          message.success("已保存");
          onSaved();
          onClose();
        } catch (e) {
          if ((e as Error).message) message.error((e as Error).message);
        }
      }}
      onCancel={() =>
        guard(form.isFieldsTouched(), () => {
          onClose();
          form.resetFields();
        })
      }
    >
      <Form form={form} layout="vertical">
        {child?.has_orders && (
          <Typography.Paragraph type="warning">
            {child.birthday
              ? "该孩子已创建订单：姓名/性别/生日锁定，英文名/年级/AR 仍可修改"
              : "该孩子已创建订单：姓名/性别锁定；生日尚未填写，可补录一次；英文名/年级/AR 仍可修改"}
          </Typography.Paragraph>
        )}
        <Form.Item name="name" label="孩子姓名" rules={[{ required: true }]}>
          <Input maxLength={64} disabled={child?.has_orders} />
        </Form.Item>
        <Form.Item name="gender" label="性别">
          <Radio.Group options={[{ value: 1, label: "男" }, { value: 2, label: "女" }]} disabled={child?.has_orders} />
        </Form.Item>
        <Form.Item name="birthday" label="生日">
          <DatePicker
            style={{ width: "100%" }}
            placeholder="点击选择日期"
            format="YYYY-MM-DD"
            disabled={birthdayLocked}
            disabledDate={(d) => d && (d.isAfter(dayjs(), "day") || d.isBefore(dayjs("2000-01-01"), "day"))}
          />
        </Form.Item>
        {/* F7：学籍动态字段（英文名/年级/AR）放开（有订单也可改） */}
        <Form.Item name="english_name" label="英文名（榜单展示用）">
          <Input maxLength={64} />
        </Form.Item>
        <Form.Item name="grade" label="年级（上海五四制）">
          <Select showSearch allowClear placeholder="选择在读年级" options={childGradeOptionsWith(child?.grade)} />
        </Form.Item>
        <Form.Item name="avatar" label="头像（系统内置）">
          <AvatarPicker />
        </Form.Item>
        <Form.Item
          name="ar_level"
          label="AR 值（老师评估，只升不降）"
          extra="首次填写任意值；可保持不变或升高，降级将被拒绝（相等 = 未变更）"
        >
          <Input maxLength={10} placeholder="如 3.5" />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export function ObservationModal({
  child,
  openImage,
  onClose,
}: {
  child: Child | null;
  openImage: OpenImage;
  onClose: () => void;
}) {
  const { message } = AntdApp.useApp();
  const guard = useDiscardGuard();
  const [fileList, setFileList] = useState<UploadFile[]>([]);
  const [remark, setRemark] = useState("");
  // 2026-11-03：管理端此前只有上传、没有查看入口；打开弹窗即拉已上传报告
  const [reports, setReports] = useState<ObservationReportRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const load = async (target: Child) => {
    setReports([]);
    setError("");
    setLoading(true);
    try {
      setReports(await apiListObservation(target.id));
    } catch (e) {
      setError((e as Error).message || "已上传报告加载失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!child) return;
    setFileList([]);
    setRemark("");
    void load(child);
    // 仅在"换成另一个孩子"时重拉
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [child]);

  const onUpload = async () => {
    if (!fileList.length) {
      message.warning("请先选择图片（≤9 张）");
      return;
    }
    if (!child) return;
    const fd = new FormData();
    fileList.forEach((f) => {
      if (f.originFileObj) fd.append("files", f.originFileObj);
    });
    fd.append("remark", remark);
    try {
      const r = await apiUploadObservation(child.id, fd);
      message.success(`已上传 ${r.images.length} 张，家长端可见`);
      setFileList([]);
      setRemark("");
      // 上传成功但列表刷新失败不能误报"上传失败"——保留弹窗，下次打开会重拉
      try {
        setReports(await apiListObservation(child.id));
        setError("");
      } catch {
        /* 上传已成功，忽略刷新失败 */
      }
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  return (
    <Modal
      title={child ? `评估报告 — ${child.name}` : ""}
      open={!!child}
      okText="上传新报告"
      cancelText="取消"
      destroyOnHidden
      onOk={onUpload}
      onCancel={() =>
        guard(fileList.length > 0 || remark.trim() !== "", () => {
          onClose();
          setFileList([]);
          setRemark("");
        })
      }
    >
      <Typography.Title level={5} style={{ marginTop: 0 }}>
        已上传报告
      </Typography.Title>
      {loading && <Typography.Text type="secondary">加载中…</Typography.Text>}
      {error && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {error} · 历史报告未加载（不代表没有）——请重试
          {child && (
            <Typography.Link onClick={() => void load(child)} style={{ marginLeft: 8 }}>
              重试
            </Typography.Link>
          )}
        </Typography.Text>
      )}
      {!loading && !error && reports.length === 0 && (
        <Typography.Text type="secondary">还没有上传过评估报告</Typography.Text>
      )}
      {reports.map((r) => (
        <div key={r.id} style={{ marginBottom: 12 }}>
          <Typography.Text type="secondary">
            {r.created_at.slice(0, 16).replace("T", " ")} · {r.remark || "无备注"} · {r.images.length} 张
          </Typography.Text>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 6 }}>
            {r.images.map((img) => (
              <Image
                key={img}
                width={88}
                height={88}
                style={{ objectFit: "cover", borderRadius: 6 }}
                src={child ? apiObservationImageUrl(child.id, img) : ""}
              />
            ))}
          </div>
        </div>
      ))}
      <Divider style={{ margin: "16px 0 12px" }}>上传新报告</Divider>
      <Upload
        listType="picture-card"
        fileList={fileList}
        beforeUpload={() => false}
        onChange={({ fileList: fl }) => setFileList(fl.slice(0, 9))}
        onPreview={(file) => {
          // 同上：评估报告图也走全屏干净预览，禁 antd 默认 window.open
          if (file.originFileObj) {
            const url = URL.createObjectURL(file.originFileObj);
            openImage(url, () => URL.revokeObjectURL(url));
          }
        }}
        accept=".png,.jpg,.jpeg"
      >
        {fileList.length < 9 ? "+ 图片" : null}
      </Upload>
      <Input.TextArea
        rows={2}
        style={{ marginTop: 12 }}
        value={remark}
        onChange={(e) => setRemark(e.target.value)}
        placeholder="评估备注（如：第一阶段听力优秀）"
      />
    </Modal>
  );
}

export function ReadingProfileDrawer({ child, onClose }: { child: Child | null; onClose: () => void }) {
  const { message } = AntdApp.useApp();
  const [profile, setProfile] = useState<ChildReadingProfile | null>(null);
  const [loading, setLoading] = useState(false);
  // W6-D3（第十轮 P2，2026-10-24）：阅读档案抽屉取数失败原先只有 toast → 抽屉里**只剩标题**
  // （与 GrowthManage 的成长档案同族）。改为抽屉内失败态 + 重试。
  const [error, setError] = useState("");

  const load = (target: Child) => {
    setProfile(null);
    setError("");
    setLoading(true);
    apiGetChildReading(target.id)
      .then((d) => {
        setProfile(d);
        setError("");
      })
      .catch((e: Error) => {
        message.error(e.message);
        setError(e.message || "阅读档案加载失败");
      })
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    if (child) load(child);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [child]);

  return (
    <Drawer
      title={child ? `${child.name} 的阅读档案` : "阅读档案"}
      width={520}
      open={!!child}
      onClose={() => {
        onClose();
        setProfile(null);
        setError("");
      }}
    >
      {loading && <Typography.Text type="secondary">加载中…</Typography.Text>}
      {!loading && error && (
        <Typography.Text type="warning" style={{ display: "block" }}>
          {error} · 阅读档案未加载（不代表这个孩子没有阅读数据）——请重试
          {child && (
            <Typography.Link onClick={() => load(child)} style={{ marginLeft: 8 }}>
              重试
            </Typography.Link>
          )}
        </Typography.Text>
      )}
      {profile && (
        <>
          <Descriptions column={2} size="small" bordered style={{ marginBottom: 16 }}>
            <Descriptions.Item label="已读完">{profile.total_finished} 本</Descriptions.Item>
            <Descriptions.Item label="阅读时长">{profile.total_reading_minutes} 分钟</Descriptions.Item>
            <Descriptions.Item label="打卡天数">{profile.total_checkin_days} 天</Descriptions.Item>
            <Descriptions.Item label="当前连续">{profile.current_streak} 天</Descriptions.Item>
          </Descriptions>
          <Typography.Title level={5}>完播书单</Typography.Title>
          <List
            size="small"
            dataSource={profile.finished_books}
            locale={{ emptyText: <PaintEmpty character="bookworm" message="还没有听完的书" /> }}
            renderItem={(b) => (
              <List.Item>
                <List.Item.Meta
                  title={`${b.title}（${b.word_count ?? "?"} 词）`}
                  description={`${b.finished_at.slice(0, 16).replace("T", " ")} · 时长 ${b.reading_minutes} 分钟`}
                />
              </List.Item>
            )}
          />
        </>
      )}
    </Drawer>
  );
}
