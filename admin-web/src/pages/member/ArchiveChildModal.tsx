// 孩子归档 / 恢复弹窗（批 274）— 从 MemberManage 抽出（该页已 827 行，撞 800 红线）
import { App as AntdApp, Input, Modal, Typography } from "antd";
import { useState } from "react";

import { apiArchiveChild, apiUnarchiveChild, type Child } from "../../api/members";

export default function ArchiveChildModal({
  target,
  onClose,
  onDone,
}: {
  target: { child: Child; archived: boolean } | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    if (!target) return;
    setSaving(true);
    try {
      const fn = target.archived ? apiArchiveChild : apiUnarchiveChild;
      await fn(target.child.id, reason.trim());
      message.success(target.archived ? "已归档（列表默认隐藏，可恢复）" : "已恢复");
      setReason("");
      onDone();
      onClose();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "操作失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={target !== null}
      title={
        target?.archived
          ? `归档孩子 ${target.child.name}`
          : `恢复归档 ${target?.child.name ?? ""}`
      }
      okText={target?.archived ? "归档" : "恢复"}
      okButtonProps={{ danger: target?.archived }}
      confirmLoading={saving}
      onCancel={() => {
        setReason("");
        onClose();
      }}
      onOk={() => {
        if (!reason.trim()) {
          message.warning("请填写原因");
          return;
        }
        void submit();
      }}
    >
      <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
        归档只影响管理端列表（默认隐藏、可筛选查看、可恢复）；不删数据，订单/押金/借阅全部保留，
        家长端不受影响。
      </Typography.Paragraph>
      <Input.TextArea
        rows={3}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        placeholder="原因（必填，写入审计）"
      />
    </Modal>
  );
}
