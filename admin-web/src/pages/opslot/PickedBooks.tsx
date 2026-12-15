// 运营位已选书目：拖拽排序 + 移除（批 278）
//
// 为什么不用第三方拖拽库：只需"竖直列表重排"，HTML5 draggable 足够；少一个依赖就少一处升级债。
// 顺序即小程序首页展示顺序，所以这里显示序号，并提供 ↑/↓ 按钮（键盘/触屏也能改顺序）。
import { Button, Typography } from "antd";
import { useState } from "react";

export default function PickedBooks({
  ids,
  titleOf,
  onChange,
}: {
  ids: number[];
  /** 已知书名的取书名；未知（未搜索过）显示 #id */
  titleOf: (id: number) => string;
  onChange: (next: number[]) => void;
}) {
  const [dragIndex, setDragIndex] = useState<number | null>(null);

  const move = (from: number, to: number) => {
    if (to < 0 || to >= ids.length || from === to) return;
    const next = [...ids];
    const [item] = next.splice(from, 1);
    if (item === undefined) return;
    next.splice(to, 0, item);
    onChange(next);
  };

  if (ids.length === 0) {
    return (
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        还没有手动置顶的书目——自动补足会按孩子 AR 推荐。
      </Typography.Text>
    );
  }

  return (
    <div className="picked-list">
      {ids.map((id, index) => (
        <div
          key={id}
          className="picked-row"
          draggable
          onDragStart={() => setDragIndex(index)}
          onDragOver={(e) => {
            e.preventDefault();
            if (dragIndex !== null && dragIndex !== index) {
              move(dragIndex, index);
              setDragIndex(index);
            }
          }}
          onDragEnd={() => setDragIndex(null)}
        >
          <span className="picked-handle" title="拖动排序">
            ⋮⋮
          </span>
          <span className="picked-index">{index + 1}</span>
          <span className="picked-title" title={titleOf(id)}>
            {titleOf(id)}
          </span>
          <span className="picked-actions">
            <Button size="small" type="text" disabled={index === 0} onClick={() => move(index, index - 1)}>
              ↑
            </Button>
            <Button
              size="small"
              type="text"
              disabled={index === ids.length - 1}
              onClick={() => move(index, index + 1)}
            >
              ↓
            </Button>
            <Button size="small" type="link" danger onClick={() => onChange(ids.filter((x) => x !== id))}>
              移除
            </Button>
          </span>
        </div>
      ))}
    </div>
  );
}
