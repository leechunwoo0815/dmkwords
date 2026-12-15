// admin-web/src/pages/book/PurgeModal.tsx — 永久删除「已删除」书目（批 272）
import { App as AntdApp, Input, Modal, Typography } from "antd";
import { useState } from "react";

import { apiPurgeBook, type Book } from "../../api/catalog";

export function PurgeModal({
  book,
  onClose,
  onDone,
}: {
  book: Book | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  const confirm = async () => {
    if (!book) return;
    const text = reason.trim();
    if (text.length < 2) {
      message.warning("请填写永久删除原因（至少 2 个字，进审计）");
      return;
    }
    setBusy(true);
    try {
      await apiPurgeBook(book.id, text);
      message.success(`《${book.title}》已永久删除`);
      setReason("");
      onDone();
      onClose();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "永久删除失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="永久删除书目"
      open={book !== null}
      okText="确认永久删除"
      cancelText="取消"
      okButtonProps={{ danger: true, loading: busy }}
      onOk={() => void confirm()}
      onCancel={() => {
        setReason("");
        onClose();
      }}
      destroyOnHidden
    >
      <Typography.Paragraph type="danger">
        永久删除不可恢复：书目、副本、测验题将从库中移除（媒体文件留给媒体体检清理）。
        有借阅/预约/阅读/测验/积分/晒卡记录的书目会被拒绝，请保留在「已删除」。
      </Typography.Paragraph>
      {book && (
        <Typography.Paragraph>
          {book.title} · {book.isbn ?? book.internal_code}
        </Typography.Paragraph>
      )}
      <Input.TextArea
        rows={3}
        maxLength={200}
        showCount
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        placeholder="填写永久删除原因（至少 2 个字，进审计）"
      />
    </Modal>
  );
}
