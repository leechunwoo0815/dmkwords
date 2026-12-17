// 我的筛选视图（批 279）— 按账号保存列表筛选组合
//
// 为什么存后端而不是 localStorage：换电脑/换浏览器还在（馆里共用一台机器也会换人登录）。
// 只存参数不存结果；应用视图 = 把参数填回控件并重新取数，数据永远最新。
import { App as AntdApp, Button, Dropdown, Input, Modal, Space, Switch, Tag, Typography } from "antd";
import { useEffect, useRef, useState } from "react";

import { useAuth } from "../auth";
import { claimDefaultViewApplication } from "../utils/savedViewState";

import {
  apiCreateSavedView,
  apiDeleteSavedView,
  apiListSavedViews,
  apiUpdateSavedView,
  type SavedView,
} from "../api/admin";

export type ViewParams = Record<string, string | number | boolean | undefined>;

export default function SavedViews({
  pageKey,
  current,
  onApply,
}: {
  pageKey: string;
  /** 当前筛选参数（点保存时原样存下来） */
  current: ViewParams;
  /** 点某个视图：把参数交回页面，由页面填控件并重新取数 */
  onApply: (params: ViewParams) => void;
}) {
  const { message } = AntdApp.useApp();
  const { user } = useAuth();
  const [views, setViews] = useState<SavedView[]>([]);
  const [error, setError] = useState("");
  const [saveOpen, setSaveOpen] = useState(false);
  const [name, setName] = useState("");
  const [makeDefault, setMakeDefault] = useState(false);
  const [saving, setSaving] = useState(false);
  // 批 279b：文案承诺“进入该页面时自动应用”，原实现只加 ★ 从未调用 onApply。
  // 批 285：会员页按 tab 条件渲染会重挂组件——已应用状态按 账号:pageKey 记在模块级，
  // 切 tab 不再重复套用默认视图；整页刷新/换账号重新应用一次。
  const applyRef = useRef(onApply);
  useEffect(() => {
    applyRef.current = onApply;
  }, [onApply]);

  const load = () => {
    apiListSavedViews(pageKey)
      .then((rows) => {
        setViews(rows);
        setError("");
        // 批 290C（P1-04 / S644）：只有真的找到并应用了默认视图才消耗"本次只应用一次"标记；
        // 原先没有默认视图也先 claim → 之后新建默认视图切页回来不再自动应用。
        const def = rows.find((v) => v.is_default);
        if (def && claimDefaultViewApplication(user?.id, pageKey)) {
          applyRef.current(def.params as ViewParams);
        }
      })
      .catch((e: Error) => setError(e.message || "视图加载失败"));
  };

  useEffect(load, [pageKey, user?.id]);

  const save = async () => {
    if (!name.trim()) {
      message.warning("请填写视图名称");
      return;
    }
    setSaving(true);
    try {
      await apiCreateSavedView({
        page_key: pageKey,
        name: name.trim(),
        params: current as Record<string, unknown>,
        is_default: makeDefault,
      });
      message.success("已保存为视图");
      setSaveOpen(false);
      setName("");
      setMakeDefault(false);
      load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const setDefault = async (view: SavedView) => {
    try {
      await apiUpdateSavedView(view.id, { is_default: !view.is_default });
      load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "操作失败");
    }
  };

  const remove = async (view: SavedView) => {
    try {
      await apiDeleteSavedView(view.id);
      message.success("已删除视图");
      load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "删除失败");
    }
  };

  return (
    <Space wrap size={6} style={{ marginBottom: 8 }}>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        我的视图：
      </Typography.Text>
      {error ? (
        <Typography.Text type="warning" style={{ fontSize: 12 }}>
          {error} ·{" "}
          <Typography.Link onClick={load}>重试</Typography.Link>
        </Typography.Text>
      ) : null}
      {views.map((view) => (
        <Dropdown
          key={view.id}
          trigger={["contextMenu"]}
          menu={{
            items: [
              { key: "apply", label: "应用此视图" },
              { key: "default", label: view.is_default ? "取消默认" : "设为默认" },
              { key: "delete", label: "删除", danger: true },
            ],
            onClick: ({ key }) => {
              if (key === "apply") onApply(view.params as ViewParams);
              if (key === "default") void setDefault(view);
              if (key === "delete") void remove(view);
            },
          }}
        >
          <Tag
            color={view.is_default ? "blue" : undefined}
            style={{ cursor: "pointer" }}
            onClick={() => onApply(view.params as ViewParams)}
            closable
            onClose={(e) => {
              e.preventDefault();
              void remove(view);
            }}
            title="点击应用；右键可设默认/删除"
          >
            {view.is_default ? "★ " : ""}
            {view.name}
          </Tag>
        </Dropdown>
      ))}
      <Button size="small" onClick={() => setSaveOpen(true)}>
        保存当前筛选
      </Button>

      <Modal
        open={saveOpen}
        title="保存为我的视图"
        okText="保存"
        confirmLoading={saving}
        onCancel={() => setSaveOpen(false)}
        onOk={() => void save()}
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <Input
            placeholder="视图名称（如：本周待确认收款）"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={32}
          />
          <Space>
            <Switch checked={makeDefault} onChange={setMakeDefault} />
            <Typography.Text type="secondary">进入该页面时自动应用</Typography.Text>
          </Space>
        </Space>
      </Modal>
    </Space>
  );
}
