// 书目行操作（批 275 从 BookManage 抽出：该页已 824 行，撞 800 红线）
//
// 两个分支的语义保持不变：
// - 已删除页：恢复 / 永久删除（永久删除仍在页面级弹窗填原因）；
// - 在用页：编辑 / 上架下架 / 删除（都带 Popconfirm 与失败提示）。
import { App as AntdApp, Button, Popconfirm, Space } from "antd";

import { apiDeleteBook, apiToggleBookStatus, type Book } from "../../api/catalog";
import { RestoreAction } from "./RestoreAction";

export default function BookRowActions({
  tab,
  book,
  canRestore,
  onDone,
  onPurge,
}: {
  tab: string;
  book: Book;
  canRestore: boolean;
  onDone: () => void;
  onPurge: (b: Book) => void;
}) {
  const { message } = AntdApp.useApp();

  if (tab === "deleted") {
    return (
      <Space size="small">
        <RestoreAction book={book} canRestore={canRestore} onDone={onDone} />
        {canRestore && (
          <Button type="link" size="small" danger onClick={() => onPurge(book)}>
            永久删除
          </Button>
        )}
      </Space>
    );
  }

  return (
    <Space size="small">
      <Button type="link" size="small" onClick={() => window.open(`/books/${book.id}`, "_self")}>
        编辑
      </Button>
      <Popconfirm
        title={
          book.status === 1
            ? "下架后小程序不可见、不可借阅预约，已借出的仍需归还"
            : "确认恢复上架？"
        }
        onConfirm={async () => {
          try {
            await apiToggleBookStatus(book.id);
            message.success(book.status === 1 ? "已下架" : "已上架");
            onDone();
          } catch (e) {
            message.error(e instanceof Error ? e.message : "操作失败");
          }
        }}
      >
        <Button type="link" size="small">
          {book.status === 1 ? "下架" : "上架"}
        </Button>
      </Popconfirm>
      <Popconfirm
        title="确认删除该书目？删除后移入「已删除」，可恢复"
        onConfirm={async () => {
          try {
            await apiDeleteBook(book.id);
            message.success("已删除");
            onDone();
          } catch (e) {
            message.error(e instanceof Error ? e.message : "删除失败");
          }
        }}
      >
        <Button type="link" size="small" danger>
          删除
        </Button>
      </Popconfirm>
    </Space>
  );
}
