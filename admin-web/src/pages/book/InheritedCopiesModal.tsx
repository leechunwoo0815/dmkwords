// admin-web/src/pages/book/InheritedCopiesModal.tsx — B-47 继承副本强制核对（第两百六十七批）
//
// 背景：软删只隐藏书目、不动实体副本；用同 ISBN 新建或恢复旧书目时，旧副本会原样回来
// （其中 available 的会立刻出现在借阅库存里）。专家口径：返回值列清单 + UI 强制核对 +
// 「一键标维护」，但**不自动改状态**——实体书还在不在馆只有运营知道。
import { Alert, App as AntdApp, Button, Modal, Space, Table, Tag, Typography } from "antd";
import { useState } from "react";

import { apiUpdateCopyStatus, type Book } from "../../api/catalog";

type InheritedCopy = NonNullable<Book["inherited_copies"]>[number];

const STATUS_LABEL: Record<string, string> = {
  available: "在馆可借",
  reserved: "预约锁定",
  borrowed: "已借出",
  maintenance: "维护中",
  lost: "遗失",
};

const STATUS_COLOR: Record<string, string> = {
  available: "green",
  reserved: "blue",
  borrowed: "orange",
  maintenance: "default",
  lost: "red",
};

const HANDLE_HINT: Record<string, string> = {
  available: "可一键标维护",
  borrowed: "在借：先走还书流程",
  reserved: "预约锁定：先核销或释放",
  maintenance: "已退场：核对实体书",
  lost: "已遗失：核对赔偿记录",
};

export function InheritedCopiesModal({
  copies,
  onClose,
  onDone,
}: {
  copies: InheritedCopy[];
  onClose: () => void;
  onDone: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [items, setItems] = useState<InheritedCopy[]>(copies);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const targets = items.filter((c) => c.status === "available");

  const markMaintenance = async () => {
    if (!targets.length) return;
    setActionError("");
    setBusy(true);
    const settled = await Promise.allSettled(
      targets.map((c) =>
        apiUpdateCopyStatus(c.id, {
          status: "maintenance",
          reason: "复活核对：旧副本标记维护",
        })
      )
    );
    setBusy(false);
    const okIds = new Set(
      targets.filter((_, i) => settled[i]?.status === "fulfilled").map((c) => c.id)
    );
    setItems((prev) =>
      prev.map((c) => (okIds.has(c.id) ? { ...c, status: "maintenance" } : c))
    );
    const failed = settled.filter((r) => r.status === "rejected").length;
    if (failed === 0) {
      message.success(`已把 ${okIds.size} 本继承副本标为维护中`);
      setActionError("");
    } else {
      const first = settled.find((r) => r.status === "rejected") as
        | PromiseRejectedResult
        | undefined;
      const reason = first?.reason instanceof Error ? first.reason.message : "请重试";
      const text = `成功 ${okIds.size} 本、失败 ${failed} 本：${reason}`;
      message.warning(text);
      setActionError(text);
    }
    onDone();
  };

  return (
    <Modal
      open
      width={640}
      title="发现继承副本，请核对实体书"
      onCancel={onClose}
      footer={
        <Space>
          <Button onClick={onClose}>稍后核对</Button>
          <Button
            type="primary"
            danger
            loading={busy}
            disabled={targets.length === 0}
            onClick={markMaintenance}
          >
            一键标维护（{targets.length} 本可借）
          </Button>
        </Space>
      }
    >
      <Typography.Paragraph type="warning">
        这本书之前被删除过。删除只隐藏书目，不会处理实体副本；旧副本仍在册，其中「在馆可借」
        的会直接进入借阅库存。请核对实体书是否还在馆，把丢失/报废的标为维护。
      </Typography.Paragraph>
      {actionError && (
        <Alert
          type="warning"
          showIcon
          message="部分副本未能标维护"
          description={actionError}
          style={{ marginBottom: 12 }}
        />
      )}
      <Table
        size="small"
        rowKey="id"
        pagination={false}
        dataSource={items}
        columns={[
          { title: "副本码", dataIndex: "copy_code", width: 180 },
          {
            title: "当前状态",
            dataIndex: "status",
            width: 110,
            render: (s: string) => (
              <Tag color={STATUS_COLOR[s] ?? "default"}>{STATUS_LABEL[s] ?? s}</Tag>
            ),
          },
          {
            title: "处理建议",
            key: "hint",
            render: (_, r) => HANDLE_HINT[r.status] ?? "人工核对",
          },
        ]}
      />
    </Modal>
  );
}
