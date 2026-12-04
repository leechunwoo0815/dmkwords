import PaintEmpty from "../components/PaintEmpty";
import PaintPagination from "../components/PaintPagination";
import { useEffect, useMemo, useState } from "react";
import {
  App as AntdApp,
  Button,
  Form,
  Input,
  Modal,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";

import { apiListConfigs, apiUpdateConfig, type SystemConfig } from "../api/admin";
import { invalidateConfigsCache } from "../hooks/useConfigs";
import { hasPermission, useAuth } from "../auth";
import { byCategory as configCategory, filterConfigs } from "../utils/configFilter";
import { usePaintPagination } from "../hooks/usePaintPagination";
import { PaintHScrollbar } from "../components/PaintHScrollbar";
import ListCard from "../components/ListCard";
import PageHead from "../components/PageHead";

const TYPE_LABEL: Record<string, string> = {
  int: "整数",
  float: "数值",
  bool: "开关",
  string: "文本",
};

const TYPE_COLOR: Record<string, string> = {
  int: "blue",
  float: "blue",
  bool: "orange",
  string: "default",
};

export default function SystemConfigPage() {
  const { permissions } = useAuth();
  const { message } = AntdApp.useApp();
  const [configs, setConfigs] = useState<SystemConfig[]>([]);
  const [loading, setLoading] = useState(true);
  const { page, pageSize, setPage, onChange: onPageChange } = usePaintPagination();
  const [category, setCategory] = useState<string>("全部");
  // B-18（2026-12-04，外部审查 P1）：60+ 个配置键只能靠滚动找。加搜索（键名/中文名/说明/当前值
  // 全字段命中），并把"当前分类内 0 命中"如实说清（是搜索筛掉的，不是没有这项配置）。
  const [keyword, setKeyword] = useState("");
  const [editing, setEditing] = useState<SystemConfig | null>(null);
  const [saving, setSaving] = useState(false);
  // N-6（第九轮 D 批）：失败不许只弹 toast——配置表空着会被读成「没有这些配置项」
  const [listError, setListError] = useState("");
  const [form] = Form.useForm<{ value: string; reason: string }>();

  const canEdit = hasPermission(permissions, "config.update");

  const load = () => {
    setLoading(true);
    apiListConfigs()
      .then((rows) => { setConfigs(rows); setListError(""); })
      .catch((e: Error) => setListError(e.message || "配置列表加载失败"))
      .finally(() => setLoading(false));
  };

  useEffect(load, []); // eslint-disable-line react-hooks/exhaustive-deps

  const categories = useMemo(
    () => ["全部", ...new Set(configs.map((c) => c.category))],
    [configs]
  );

  // 口径在 `utils/configFilter.ts`（纯函数，直测）：先分类再关键字，两个数都可解释
  const byCategory = configCategory(configs, category);
  const filtered = filterConfigs(configs, category, keyword);
  const kw = keyword.trim();

  const openEdit = (config: SystemConfig) => {
    setEditing(config);
    form.setFieldsValue({ value: config.config_value, reason: "" });
  };

  const saveEdit = async () => {
    if (!editing) return;
    const values = await form.validateFields();
    setSaving(true);
    try {
      await apiUpdateConfig(editing.config_key, values);
      // P2-55：**改完立刻让其他页面的配置缓存失效**——否则会员/押金页仍显示旧价格文案，
      // 直到整页刷新才跟上（"改价后文案不跟随"）。
      invalidateConfigsCache();
      message.success(`「${editing.display_name || editing.description}」已更新`);
      setEditing(null);
      load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <PageHead
        title="系统配置"
        desc="全部业务数值集中管理；修改立即生效并自动记录审计日志。"
      />
      <ListCard
        title="配置项"
        count={kw ? `匹配 ${filtered.length} / 共 ${byCategory.length} 项` : `共 ${filtered.length} 项`}
        filter={
          <Input.Search
            allowClear
            placeholder="搜配置键 / 中文名 / 说明 / 当前值"
            style={{ width: 320 }}
            value={keyword}
            onChange={(e) => {
              setKeyword(e.target.value);
              setPage(1);
            }}
            onSearch={() => setPage(1)}
          />
        }
        tabs={
          <Tabs
            activeKey={category}
            onChange={(c) => { setCategory(c); setPage(1); }}
            items={categories.map((c) => ({ key: c, label: c }))}
          />
        }
      >
      {listError && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {listError} · 本次刷新失败：列表可能不是最新的（请重试）
          <Typography.Link onClick={load} style={{ marginLeft: 8 }}>重试</Typography.Link>
        </Typography.Text>
      )}
      <Table<SystemConfig> locale={{ emptyText: listError ? null : <PaintEmpty character="default" /> }}
        rowKey="config_key"
        loading={loading}
        dataSource={filtered.slice((page - 1) * pageSize, page * pageSize)}
        size="middle"
        pagination={false}
        columns={[
          {
            title: "配置项",
            key: "name",
            width: 220,
            render: (_, r) => (
              <div>
                <div>{r.display_name || r.description || r.config_key}</div>
                <Typography.Text
                  type="secondary"
                  style={{ fontSize: 12 }}
                  code
                >
                  {r.config_key}
                </Typography.Text>
              </div>
            ),
          },
          {
            title: "类型",
            dataIndex: "value_type",
            width: 64,
            render: (t: string) => (
              <Tag color={TYPE_COLOR[t] ?? "default"}>{TYPE_LABEL[t] ?? t}</Tag>
            ),
          },
          {
            title: "当前值",
            dataIndex: "config_value",
            width: 110,
            ellipsis: true,
            render: (v: string, record) =>
              record.value_type === "bool" ? (
                <Tag color={v === "true" ? "green" : "default"}>
                  {v === "true" ? "已开启" : "已关闭"}
                </Tag>
              ) : (
                <Typography.Text strong>{v}</Typography.Text>
              ),
          },
          {
            title: "默认值",
            dataIndex: "default_value",
            width: 96,
            ellipsis: true,
            render: (v: string, record) =>
              record.value_type === "bool" ? (
                <Typography.Text type="secondary">
                  {v === "true" ? "开启" : "关闭"}
                </Typography.Text>
              ) : (
                <Typography.Text type="secondary">{v}</Typography.Text>
              ),
          },
          { title: "说明", dataIndex: "description", width: 240, ellipsis: true },
          {
            title: "操作",
            fixed: "right" as const,
            key: "action",
            width: 72,
            render: (_, record) =>
              canEdit ? (
                <Button type="link" size="small" onClick={() => openEdit(record)}>
                  修改
                </Button>
              ) : null,
          },
        ]}
       scroll={{ x: "100%" }}/>
          <PaintHScrollbar auto />
        <PaintPagination current={page} pageSize={pageSize} total={filtered.length} onChange={onPageChange} />
      </ListCard>
      <Modal
        title={`修改：${editing?.display_name || editing?.description || ""}`}
        open={editing !== null}
        onOk={saveEdit}
        onCancel={() => setEditing(null)}
        confirmLoading={saving}
        okText="保存"
        cancelText="取消"
        destroyOnHidden
      >
        {editing && (
          <Typography.Paragraph type="secondary" style={{ marginBottom: 12 }}>
            当前值：
            <Typography.Text strong>
              {editing.value_type === "bool"
                ? editing.config_value === "true"
                  ? "已开启"
                  : "已关闭"
                : editing.config_value}
            </Typography.Text>
            <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 12 }}>
              （系统标识 {editing.config_key}）
            </Typography.Text>
          </Typography.Paragraph>
        )}
        <Form form={form} layout="vertical">
          <Form.Item
            name="value"
            label="新值"
            rules={[{ required: true, message: "请输入新值" }]}
            extra={
              editing?.value_type === "bool"
                ? "填写 true（开启）或 false（关闭）"
                : editing?.value_type === "int"
                  ? "请输入整数"
                  : undefined
            }
          >
            <Input placeholder={editing?.value_type === "bool" ? "true / false" : "新值"} />
          </Form.Item>
          <Form.Item
            name="reason"
            label="变更原因（必填，写入审计日志）"
            rules={[{ required: true, message: "请填写变更原因" }]}
          >
            <Input.TextArea rows={2} placeholder="例如：开业促销临时调整" />
          </Form.Item>
        </Form>
      </Modal>
    </>
  );
}
