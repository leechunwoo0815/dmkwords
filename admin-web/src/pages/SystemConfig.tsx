import PaintEmpty from "../components/PaintEmpty";
import PaintPagination from "../components/PaintPagination";
import { useEffect, useMemo, useState } from "react";
import {
  App as AntdApp,
  Button,
  Form,
  Input,
  InputNumber,
  Modal,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import PageTabs from "../components/PageTabs";

import { apiListConfigs, apiResetConfig, apiUpdateConfig, type SystemConfig } from "../api/admin";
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

/** 值域文案（B-02）：两侧都可空 → 空串；只在提示里用，最终判据仍看服务端。 */
function boundsText(config: SystemConfig): string {
  if (config.min_value === null && config.max_value === null) return "";
  return `${config.min_value ?? ""}–${config.max_value ?? ""}`;
}

export default function SystemConfigPage() {
  const { permissions } = useAuth();
  const { message, modal } = AntdApp.useApp();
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
  const [form] = Form.useForm<{ value: string | number | boolean; reason: string }>();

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
    // B-02：按类型回填控件值——bool 用开关（不再手打 true/false），数值用 InputNumber
    const value =
      config.value_type === "bool"
        ? config.config_value === "true"
        : config.value_type === "int" || config.value_type === "float"
          ? Number(config.config_value)
          : config.config_value;
    form.setFieldsValue({ value, reason: "" });
  };

  const commit = async (value: string, reason: string) => {
    if (!editing) return;
    setSaving(true);
    try {
      await apiUpdateConfig(editing.config_key, { value, reason });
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

  const saveEdit = async () => {
    if (!editing) return;
    const values = await form.validateFields();
    const raw = values.value;
    const payloadValue = typeof raw === "boolean" ? String(raw) : String(raw).trim();
    // B-02：危险键二次确认。**判据来自后端 `dangerous` 字段**，前端不硬编码清单
    if (editing.dangerous) {
      modal.confirm({
        title: "确认修改危险配置？",
        content: (
          <div>
            <div>
              {editing.display_name || editing.config_key}（{editing.config_key}）
            </div>
            <div style={{ marginTop: 6 }}>
              旧值 <Typography.Text strong>{editing.config_value}</Typography.Text> → 新值{" "}
              <Typography.Text strong type="danger">
                {payloadValue}
              </Typography.Text>
            </div>
            <div style={{ marginTop: 6 }}>该配置立即生效，可能影响借阅、收款或后台登录。</div>
          </div>
        ),
        okText: "确认修改",
        okButtonProps: { danger: true },
        cancelText: "取消",
        onOk: () => commit(payloadValue, values.reason),
      });
      return;
    }
    await commit(payloadValue, values.reason);
  };

  const resetToDefault = () => {
    if (!editing) return;
    modal.confirm({
      title: "恢复默认值？",
      content: `${editing.config_key}：${editing.config_value} → ${editing.default_value}`,
      okText: "恢复",
      cancelText: "取消",
      onOk: async () => {
        try {
          await apiResetConfig(editing.config_key);
          invalidateConfigsCache();
          message.success("已恢复默认值");
          setEditing(null);
          load();
        } catch (e) {
          message.error(e instanceof Error ? e.message : "恢复失败");
        }
      },
    });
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
          <PageTabs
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
                <div>
                  {r.display_name || r.description || r.config_key}
                  {r.dangerous ? (
                    <Tag color="red" style={{ marginLeft: 6 }}>
                      危险
                    </Tag>
                  ) : null}
                </div>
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
          {
            title: "范围",
            key: "bounds",
            width: 90,
            render: (_, r) => {
              if (r.value_type !== "int" && r.value_type !== "float") {
                return <Typography.Text type="secondary">—</Typography.Text>;
              }
              if (r.min_value === null && r.max_value === null) {
                return <Typography.Text type="secondary">—</Typography.Text>;
              }
              return (
                <Typography.Text type="secondary">
                  {r.min_value ?? ""}–{r.max_value ?? ""}
                </Typography.Text>
              );
            },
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
          {editing?.value_type === "bool" ? (
            <Form.Item
              name="value"
              label="新值"
              valuePropName="checked"
              extra="开关立即生效；保存后写入审计"
            >
              <Switch checkedChildren="开启" unCheckedChildren="关闭" />
            </Form.Item>
          ) : editing?.value_type === "int" || editing?.value_type === "float" ? (
            <Form.Item
              name="value"
              label="新值"
              extra={
                boundsText(editing)
                  ? `允许范围 ${boundsText(editing)}${editing?.dangerous ? "（危险配置，保存前需二次确认）" : ""}`
                  : undefined
              }
              rules={[
                { required: true, message: "请输入新值" },
                {
                  validator: (_, v: number | null) => {
                    if (v === undefined || v === null) {
                      return Promise.reject(new Error("请输入新值"));
                    }
                    const n = Number(v);
                    if (!Number.isFinite(n)) return Promise.reject(new Error("请输入数字"));
                    if (editing?.min_value != null && n < editing.min_value) {
                      return Promise.reject(new Error(`不能小于 ${editing.min_value}`));
                    }
                    if (editing?.max_value != null && n > editing.max_value) {
                      return Promise.reject(new Error(`不能大于 ${editing.max_value}`));
                    }
                    return Promise.resolve();
                  },
                },
              ]}
            >
              <InputNumber
                style={{ width: "100%" }}
                min={editing?.min_value ?? undefined}
                max={editing?.max_value ?? undefined}
                precision={editing?.value_type === "int" ? 0 : undefined}
              />
            </Form.Item>
          ) : (
            <Form.Item
              name="value"
              label="新值"
              rules={[{ required: true, message: "请输入新值" }]}
              extra="文本配置（如逗号分隔的节点列表），原样保存"
            >
              <Input placeholder="新值" />
            </Form.Item>
          )}
          <Form.Item
            name="reason"
            label="变更原因（必填，写入审计日志）"
            rules={[{ required: true, message: "请填写变更原因" }]}
          >
            <Input.TextArea rows={2} placeholder="例如：开业促销临时调整" />
          </Form.Item>
          {editing && editing.config_value !== editing.default_value ? (
            <Button size="small" onClick={resetToDefault}>
              恢复默认值（{editing.default_value}）
            </Button>
          ) : (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              当前值已是默认值
            </Typography.Text>
          )}
        </Form>
      </Modal>
    </>
  );
}
