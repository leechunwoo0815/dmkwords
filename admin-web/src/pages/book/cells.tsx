// admin-web/src/pages/book/cells.tsx — 图书列表的 AR / 蓝思单元格（第两百二十八批抽出）
//
// 为什么抽出来：BookManage.tsx 加入 Q6/Q7 的跨档标签与「蓝思状态」列后越过 800 行 god-file 红线。
// 这里只放三列展示（无状态、无请求），判据全部来自后端下发的 `ar_band*` / `lexile_status`
// ——前端不重算档位（同一口径只能有一个实现）。
import { Tag, Tooltip, Typography } from "antd";

import type { Book } from "../../api/catalog";
import { arRangeText } from "./meta";

/** AR 列：范围 + 跨档标红（Q6）。 */
export function ArRangeCell({ book }: { book: Book }) {
  return (
    <>
      {arRangeText(book) ?? <Tag color="orange">待配置</Tag>}
      {book.ar_band_irregular ? (
        <Tooltip
          title={
            book.ar_band_outside
              ? "超过 0–6.9 档位表，档位筛选看不到它（仍可按书名/ISBN 搜到）"
              : `跨档，建议归入 ${book.ar_band_suggested ?? "人工确认"}（详情页可一键修）`
          }
        >
          <Tag color="orange" style={{ marginLeft: 4 }}>
            跨档
          </Tag>
        </Tooltip>
      ) : null}
    </>
  );
}

/** 蓝思值列：解析失败显示**原文**（Q7：不显示原文运营没法改）。 */
export function LexileValueCell({ book }: { book: Book }) {
  return book.lexile ? (
    <span title={book.lexile_status === 1 ? "原文无法解析，请核对格式" : undefined}>
      {book.lexile}
      {book.lexile_status === 1 && (
        <Tag color="red" style={{ marginLeft: 4 }}>
          无法解析
        </Tag>
      )}
    </span>
  ) : (
    <Tag color="orange">未填</Tag>
  );
}

/** 蓝思状态列（Q7 的「原因」列）：未填 / 无法解析 / 已配置。 */
export function LexileStateCell({ book }: { book: Book }) {
  if (!book.lexile) return <Typography.Text type="danger">未填</Typography.Text>;
  if (book.lexile_status === 1) return <Typography.Text type="danger">无法解析</Typography.Text>;
  return <Typography.Text type="secondary">已配置</Typography.Text>;
}
