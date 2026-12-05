# backend/domain/admin/export_footer.py — 导出文件页脚（Q8，2026-12-05）
"""外部审查 Q8（专家结论：建议加）——导出文件**本身**要能回答"谁导的、什么时候导的"。

理由原话：审计表里有记录，但文件一旦被发到微信、存本地、打印，就失去上下文，对账时说不清。

口径：
- 页脚写在**数据末尾**（空一行后追加），**不新增列、不动既有列结构**——客户已有的 Excel
  解析习惯不能被破坏；
- 四行：导出人 / 导出时间（精确到分）/ 筛选条件摘要 / 行数与上限；
- **不放敏感信息**（IP、token 一律不写）；
- 写入统一走 `sheet_safety.safe_row`（display_name 是超管可改的文本，防公式注入）；
- 三个导出共用本函数——不许三处各写一份（同一口径只能有一个来源）。
"""

from __future__ import annotations

from datetime import datetime


def filters_summary(
    *,
    action: str | None = None,
    target_type: str | None = None,
    keyword: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> str:
    """筛选条件 → 中文摘要（与导出实际生效的条件同源）。无任何条件 → "全部记录"。"""
    from backend.domain.admin.audit_labels import AUDIT_ACTION_LABEL, AUDIT_TARGET_LABEL

    parts: list[str] = []
    if action:
        parts.append(f"动作={AUDIT_ACTION_LABEL.get(action, action)}")
    if target_type:
        parts.append(f"对象类型={AUDIT_TARGET_LABEL.get(target_type, target_type)}")
    if keyword:
        parts.append(f"关键词={keyword}")
    if start is not None or end is not None:
        left = start.strftime("%Y-%m-%d %H:%M") if start else "不限"
        right = end.strftime("%Y-%m-%d %H:%M") if end else "不限"
        parts.append(f"时间={left} ~ {right}")
    return "；".join(parts) if parts else "全部记录"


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
