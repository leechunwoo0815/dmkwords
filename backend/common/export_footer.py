# backend/common/export_footer.py — 导出文件页脚（Q8；从 admin 下沉到 common，批 272）
"""导出文件本身要能回答"谁导的、什么时候导的"。

放在 common：书目导出在 catalog 域，业务域反向依赖 admin 会被架构关判红（§二百零二同族：
同一能力被多个域使用时应放在 common，而不是让业务域 import admin）。
"""

from __future__ import annotations

from datetime import datetime


def append_export_footer(
    ws,
    *,
    actor_name: str,
    filters: str,
    row_count: int,
    total: int,
    limit: int | None = None,
) -> None:
    """在数据末尾追加四行页脚（每行一个单元格，不改变列结构）。"""
    from backend.common.sheet_safety import safe_row

    limit_note = ""
    if limit is not None:
        limit_note = f"；上限 {limit}"
        if row_count >= limit and total > row_count:
            limit_note += "，已达上限，请缩小筛选后分批导出"

    ws.append([])
    ws.append(safe_row([f"导出人：{actor_name or '—'}"]))
    ws.append(safe_row([f"导出时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}"]))
    ws.append(safe_row([f"筛选条件：{filters or '全部记录'}"]))
    ws.append(safe_row([f"行数：{row_count}（符合条件共 {total} 条{limit_note}）"]))
