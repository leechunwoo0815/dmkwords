// 已删除页批量工具条（批 275）— 恢复 / 永久删除 / 清空（只清可删的）
//
// 为什么单独成组件：BookManage 已 795 行（800 红线），而本批要加"勾选 + 三个批量动作 + 结果明细"。
// 三个动作都**逐本判定**：能给原因的给原因，绝不整批静默失败。
import { App as AntdApp, Button, Input, Modal, Popconfirm, Space, Table, Typography } from "antd";
import { useState } from "react";

import {
  apiBatchPurgeBooks,
  apiBatchRestoreBooks,
  apiPurgeDeletable,
  apiPurgePreview,
  type BatchBookResult,
} from "../../api/catalog";

function ResultModal({ result, onClose }: { result: BatchBookResult | null; onClose: () => void }) {
  return (
    <Modal open={result !== null} title={result?.detail ?? "批量结果"} onCancel={onClose} footer={null} width={640}>
      {result ? (
        <Table
          size="small"
          rowKey={(r) => `${r.id}-${r.reason}`}
          dataSource={result.items}
          pagination={{ pageSize: 10, size: "small" }}
          columns={[
            { title: "ID", dataIndex: "id", width: 70 },
            { title: "书名", dataIndex: "title", ellipsis: true },
            {
              title: "结果",
              dataIndex: "ok",
              width: 70,
              render: (ok: boolean) => (ok ? "成功" : "跳过"),
            },
            { title: "原因", dataIndex: "reason" },
          ]}
        />
      ) : null}
    </Modal>
  );
}

export default function DeletedBatchBar({
  selectedIds,
  canManage,
  onDone,
}: {
  selectedIds: number[];
  /** 恢复/永久删除/清空均与单本入口同为超管权限（后端 require_super_admin） */
  canManage: boolean;
  onDone: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [result, setResult] = useState<BatchBookResult | null>(null);
  const [purgeOpen, setPurgeOpen] = useState(false);
  const [clearOpen, setClearOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [clearText, setClearText] = useState("");
  const [preview, setPreview] = useState<{ total_deleted: number; deletable: number; blocked: number } | null>(null);
  const [busy, setBusy] = useState(false);
  // A2：本组件自带表格（结果明细），失败必须留可见痕迹，不能只弹一次 toast
  const [actionError, setActionError] = useState("");

  const run = async (fn: () => Promise<BatchBookResult>) => {
    setBusy(true);
    try {
      const r = await fn();
      setResult(r);
      setActionError("");
      onDone();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "操作失败");
      message.error(e instanceof Error ? e.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  const openClear = async () => {
    try {
      setPreview(await apiPurgePreview());
      setClearOpen(true);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "预览失败");
      message.error(e instanceof Error ? e.message : "预览失败");
    }
  };

  if (!canManage) return null;

  return (
    <>
      {actionError ? (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 4 }}>
          {actionError} · 本次操作未完成，请重试
        </Typography.Text>
      ) : null}
      <Space size={6} wrap>
        {selectedIds.length > 0 ? (
          <>
            <Button
              size="small"
              loading={busy}
              onClick={() => void run(() => apiBatchRestoreBooks(selectedIds))}
            >
              批量恢复 ({selectedIds.length})
            </Button>
            <Button size="small" danger loading={busy} onClick={() => { setReason(""); setPurgeOpen(true); }}>
              批量永久删除 ({selectedIds.length})
            </Button>
          </>
        ) : null}
        <Popconfirm
          title="清空「可删」书目？"
          description="只清没有任何历史记录的书；有借阅/阅读/测验记录的一律跳过。"
          onConfirm={() => void openClear()}
        >
          <Button size="small" danger>
            清空可删的
          </Button>
        </Popconfirm>
      </Space>

      <Modal
        open={purgeOpen}
        title={`永久删除选中的 ${selectedIds.length} 本（有历史会跳过）`}
        okText="永久删除"
        okButtonProps={{ danger: true, disabled: !reason.trim() }}
        confirmLoading={busy}
        onCancel={() => setPurgeOpen(false)}
        onOk={() => {
          setPurgeOpen(false);
          void run(() => apiBatchPurgeBooks(selectedIds, reason.trim()));
        }}
      >
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          物理删除不可恢复；有借阅/预约/阅读/测验/积分/晒卡记录的书会被跳过并列出原因。
        </Typography.Paragraph>
        <Input.TextArea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="原因（必填，逐本进审计）" />
      </Modal>

      <Modal
        open={clearOpen}
        title="清空已删除页（只清可删的）"
        okText="确认清空"
        okButtonProps={{ danger: true, disabled: clearText.trim() !== "清空" }}
        confirmLoading={busy}
        onCancel={() => setClearOpen(false)}
        onOk={() => {
          setClearOpen(false);
          void run(() => apiPurgeDeletable(reason.trim() || "清空已删除页", clearText.trim()));
        }}
      >
        {preview ? (
          <Typography.Paragraph>
            已删除共 <b>{preview.total_deleted}</b> 本：可删 <b>{preview.deletable}</b> 本，被历史挡住{" "}
            <b>{preview.blocked}</b> 本（会被跳过并列出原因）。
          </Typography.Paragraph>
        ) : null}
        <Input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="原因（必填，进审计）" style={{ marginBottom: 8 }} />
        <Input value={clearText} onChange={(e) => setClearText(e.target.value)} placeholder="输入「清空」确认" />
      </Modal>

      <ResultModal result={result} onClose={() => setResult(null)} />
    </>
  );
}
