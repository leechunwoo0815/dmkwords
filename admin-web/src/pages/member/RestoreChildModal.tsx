// 孩子软删恢复弹窗（批 281，七维质检 P1-2）
//
// 与 ArchiveChildModal 分开：归档是"列表收纳"，这里是"逻辑删除恢复"——语义不同，
// 文案必须说清"历史数据一直都在，恢复只是重新可见"。原因必填并进审计 `child.restore`。
import { App as AntdApp, Input, Modal, Typography } from "antd";
import { useState } from "react";

import { apiRestoreChild, type Child } from "../../api/members";

export default function RestoreChildModal({
  target,
  onClose,
  onDone,
}: {
  target: Child | null;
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
      await apiRestoreChild(target.id, reason.trim());
      message.success("孩子档案已恢复");
      setReason("");
      onDone();
      onClose();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "恢复失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={target !== null}
      title={`恢复孩子 ${target?.name ?? ""}`}
      okText="恢复"
      confirmLoading={saving}
      onCancel={() => {
        setReason("");
        onClose();
      }}
      onOk={() => {
        if (!reason.trim()) {
          message.warning("请填写恢复原因");
          return;
        }
        void submit();
      }}
    >
      <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
        删除只是软删：打卡/词账/积分/阅读圈帖子都还在库里，恢复后原样可见。
        会员状态、订单、押金、借阅不受影响。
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
