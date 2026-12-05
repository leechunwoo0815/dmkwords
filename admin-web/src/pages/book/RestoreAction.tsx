// admin-web/src/pages/book/RestoreAction.tsx — 「已删除」Tab 的恢复操作（第两百三十六批抽出）
//
// 为什么单独成组件：BookManage 加恢复分支后越过 800 行红线。这里只放一个动作（确认 + 调接口 + 提示），
// 权限判定由父页传入（`canRestore`），不在这里另读一份 auth。
import { App as AntdApp, Button, Popconfirm, Typography } from "antd";

import { apiRestoreBook, type Book } from "../../api/catalog";

export function RestoreAction({
  book,
  canRestore,
  onDone,
}: {
  book: Book;
  canRestore: boolean;
  onDone: () => void;
}) {
  const { message } = AntdApp.useApp();

  if (!canRestore) {
    return (
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        仅超管可恢复
      </Typography.Text>
    );
  }

  return (
    <Popconfirm
      title="恢复后回到「下架」状态；封面/音频若缺失需重传"
      onConfirm={async () => {
        try {
          const restored = await apiRestoreBook(book.id);
          message.success(
            restored.cover_path === null ? "已恢复（封面缺失，请重传）" : "已恢复"
          );
          onDone();
        } catch (e) {
          message.error(e instanceof Error ? e.message : "恢复失败");
        }
      }}
    >
      <Button type="link" size="small">
        恢复
      </Button>
    </Popconfirm>
  );
}
