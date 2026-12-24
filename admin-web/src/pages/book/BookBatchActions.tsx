// 图书管理批量操作条（批 312）：手动勾选 / 全选当前筛选结果后的批量上下架与删除。
// 为什么单独成组件：BookManage 已逼近 800 行红线；且全选筛选后需要独立 loading/确认交互。
import { App as AntdApp, Button, Popconfirm, Space, Typography } from "antd";
import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  DeleteOutlined,
} from "@ant-design/icons";
import { useState } from "react";

import {
  apiBatchDeleteBooks,
  apiBatchToggleBookStatus,
  apiBatchToggleBookStatusByFilter,
  type BookBulkFilter,
} from "../../api/catalog";

export default function BookBatchActions({
  total,
  selectedRowKeys,
  selectAllFiltered,
  filters,
  onSelectedChange,
  onSelectAllChange,
  onErrors,
  onDone,
}: {
  total: number;
  selectedRowKeys: number[];
  selectAllFiltered: boolean;
  filters: BookBulkFilter;
  onSelectedChange: (keys: number[]) => void;
  onSelectAllChange: (next: boolean) => void;
  onErrors: (errors: string[] | null) => void;
  onDone: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [busy, setBusy] = useState(false);
  const targetCount = selectAllFiltered ? total : selectedRowKeys.length;

  const clearAll = () => {
    onSelectedChange([]);
    onSelectAllChange(false);
  };

  const handleBatchToggle = async (status: 0 | 1) => {
    if (targetCount === 0 || busy) return;
    const action = status === 1 ? "上架" : "下架";
    setBusy(true);
    try {
      const result = selectAllFiltered
        ? await apiBatchToggleBookStatusByFilter(filters, status)
        : await apiBatchToggleBookStatus(selectedRowKeys, status);
      onErrors(result.failed > 0 ? result.errors : null);
      message.success(`批量${action}完成：成功 ${result.success}，失败 ${result.failed}`);
      clearAll();
      onDone();
    } catch (e) {
      message.error(e instanceof Error ? e.message : `批量${action}失败`);
    } finally {
      setBusy(false);
    }
  };

  const handleBatchDelete = async () => {
    if (selectAllFiltered || selectedRowKeys.length === 0 || busy) return;
    setBusy(true);
    try {
      const result = await apiBatchDeleteBooks(selectedRowKeys);
      onErrors(result.failed > 0 ? result.errors : null);
      message.success(`批量删除完成：成功 ${result.success}，失败 ${result.failed}`);
      clearAll();
      onDone();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "批量删除失败");
    } finally {
      setBusy(false);
    }
  };

  if (selectAllFiltered) {
    return (
      <Space size="small" wrap>
        <Typography.Text type="secondary">已全选当前筛选 {total} 条</Typography.Text>
        <Popconfirm
          title={`确认批量上架当前筛选的 ${total} 条？`}
          description="逐本校验上架完整性；不完整的会跳过并列入失败明细。"
          onConfirm={() => handleBatchToggle(1)}
          disabled={busy || total === 0}
        >
          <Button size="small" icon={<ArrowUpOutlined />} loading={busy} disabled={total === 0}>
            批量上架 (全部 {total} 条)
          </Button>
        </Popconfirm>
        <Popconfirm
          title={`确认批量下架当前筛选的 ${total} 条？`}
          description="下架后小程序不可见、不可借阅预约，已借出的仍需归还。"
          onConfirm={() => handleBatchToggle(0)}
          disabled={busy || total === 0}
        >
          <Button size="small" icon={<ArrowDownOutlined />} loading={busy} disabled={total === 0}>
            批量下架 (全部 {total} 条)
          </Button>
        </Popconfirm>
        <Button size="small" disabled={busy} onClick={() => onSelectAllChange(false)}>
          取消全选
        </Button>
      </Space>
    );
  }

  return (
    <Space size="small" wrap>
      {selectedRowKeys.length > 0 ? (
        <>
          <Button size="small" icon={<ArrowUpOutlined />} loading={busy} onClick={() => handleBatchToggle(1)}>
            批量上架 ({selectedRowKeys.length})
          </Button>
          <Button size="small" icon={<ArrowDownOutlined />} loading={busy} onClick={() => handleBatchToggle(0)}>
            批量下架 ({selectedRowKeys.length})
          </Button>
          <Popconfirm
            title={`确认删除选中的 ${selectedRowKeys.length} 条书目？`}
            description="移入「已删除」（可在该标签页恢复），已借出副本会阻止删除。"
            onConfirm={handleBatchDelete}
            disabled={busy}
          >
            <Button size="small" danger icon={<DeleteOutlined />} loading={busy}>
              批量删除 ({selectedRowKeys.length})
            </Button>
          </Popconfirm>
        </>
      ) : null}
      {total > selectedRowKeys.length ? (
        <Button
          size="small"
          onClick={() => {
            onSelectedChange([]);
            onSelectAllChange(true);
          }}
        >
          全选筛选结果 ({total})
        </Button>
      ) : null}
    </Space>
  );
}
