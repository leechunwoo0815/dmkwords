// admin-web/src/pages/Brand.tsx — 门店与品牌（B-11，2026-12-05）
//
// 为什么单独成页：这 6 个值原来硬编码在代码里（换店/改电话要改代码再发版，小程序还要重新提审）。
// 现在统一走配置中心（分类「品牌」），本页只是把它做成一个"看得懂的表单"：
// · 保存逐键 PUT /api/admin/configs/{key} → 复用既有审计 `config.update`（谁改了什么一目了然）；
// · 底部只读展示"小程序实际读到的值"（调公开接口），运营能分清"我改了"与"已生效"。
import { useCallback, useEffect, useState } from "react";
import { App as AntdApp, Alert, Button, Form, Input, Space, Typography } from "antd";

import {
  apiGetBrand,
  apiListConfigs,
  apiResetConfig,
  apiUpdateConfig,
  type Brand,
  type SystemConfig,
} from "../api/admin";
import { hasPermission, useAuth } from "../auth";
import { invalidateConfigsCache } from "../hooks/useConfigs";
import ListCard from "../components/ListCard";
import PageHead from "../components/PageHead";
import PaintLoading from "../components/PaintLoading";

/** 可编辑的 6 个键（顺序即表单顺序；与后端 seeds 的「品牌」分类一一对应） */
const FIELDS: { key: string; label: string; placeholder: string; required?: boolean }[] = [
  { key: "brand_name", label: "品牌名", placeholder: "如 DmkWords", required: true },
  { key: "brand_subtitle", label: "侧栏副标题", placeholder: "如 少儿英语分级阅读 · 馆内管理" },
  { key: "store_name", label: "门店全称", placeholder: "如 DmkWords 少儿英语分级阅读馆" },
  { key: "store_address", label: "门店地址", placeholder: "留空 = 不展示（小程序不显示占位符）" },
  { key: "store_phone", label: "门店电话", placeholder: "留空 = 不展示" },
  { key: "store_hours", label: "营业时间", placeholder: "如 周二至周日 09:00–20:00" },
];

export default function BrandPage() {
  const { message } = AntdApp.useApp();
  const { permissions } = useAuth();
  const canEdit = hasPermission(permissions, "config.update");
  const [form] = Form.useForm<Record<string, string>>();
  const [configs, setConfigs] = useState<SystemConfig[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [live, setLive] = useState<Brand | null>(null);

  const load = useCallback(() => {
    setLoading(true);
    Promise.all([apiListConfigs(), apiGetBrand()])
      .then(([rows, brand]) => {
        setConfigs(rows);
        const byKey = new Map(rows.map((row) => [row.config_key, row.config_value]));
        form.setFieldsValue(
          Object.fromEntries(FIELDS.map((f) => [f.key, byKey.get(f.key) ?? ""])),
        );
        setLive(brand);
        setError("");
      })
      .catch((e: Error) => setError(e.message || "门店与品牌加载失败"))
      .finally(() => setLoading(false));
  }, [form]);

  useEffect(() => {
    load();
  }, [load]);

  const save = async () => {
    const values = await form.validateFields();
    setSaving(true);
    try {
      // 逐键写入：只提交**改过的**（审计里不该出现没动的键）
      const changed = FIELDS.filter((f) => {
        const old = configs.find((c) => c.config_key === f.key)?.config_value ?? "";
        return (values[f.key] ?? "") !== old;
      });
      if (changed.length === 0) {
        message.info("没有改动");
        return;
      }
      for (const field of changed) {
        const next = values[field.key] ?? "";
        if (next.trim() === "") {
          // 清空可选文本 = 恢复默认值（默认即空串）：配置接口不接受空串（全局 min_length=1），
          // 不为"清空一个地址"去放宽全局校验——走既有的 reset（独立审计 config.reset）。
          await apiResetConfig(field.key);
        } else {
          await apiUpdateConfig(field.key, { value: next, reason: "门店与品牌" });
        }
      }
      invalidateConfigsCache();
      message.success(`已保存 ${changed.length} 项（小程序最多 1 分钟生效）`);
      load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  if (loading) return <PaintLoading character="bear" />;

  return (
    <div>
      <PageHead
        title="门店与品牌"
        desc="品牌名/门店信息集中在配置中心；小程序通过公开接口读取（改完 ≤1 分钟生效，不用发版）。"
      />
      {error && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message={`${error} · 下面的值可能不是最新的——这不是"未配置"`}
          action={<Button size="small" onClick={load}>重试</Button>}
        />
      )}
      <ListCard padded title="品牌与门店信息">
        <Form form={form} layout="vertical" disabled={!canEdit} style={{ maxWidth: 560 }}>
          {FIELDS.map((field) => (
            <Form.Item
              key={field.key}
              name={field.key}
              label={field.label}
              rules={field.required ? [{ required: true, message: `${field.label}不能为空` }] : undefined}
            >
              <Input placeholder={field.placeholder} allowClear />
            </Form.Item>
          ))}
          <Space>
            <Button type="primary" onClick={save} loading={saving} disabled={!canEdit}>
              保存
            </Button>
            {!canEdit && (
              <Typography.Text type="secondary">只读：需要「配置修改」权限</Typography.Text>
            )}
          </Space>
        </Form>
      </ListCard>

      <ListCard padded title="小程序当前读到的值（只读）">
        {live === null ? (
          <Typography.Text type="secondary">公开接口取数失败——不代表没配置，请稍后重试</Typography.Text>
        ) : (
          <Space direction="vertical" size={4}>
            <Typography.Text>馆名：{live.name || "—"}</Typography.Text>
            <Typography.Text>
              到店信息：{live.configured ? "已填写" : "未填写（小程序不显示到店区块）"}
            </Typography.Text>
            {live.configured && (
              <Typography.Text type="secondary">
                {[live.address, live.phone, live.hours].filter(Boolean).join(" · ")}
              </Typography.Text>
            )}
          </Space>
        )}
      </ListCard>
    </div>
  );
}
