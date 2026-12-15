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

# 批 272：实现下沉到 `backend/common/export_footer.py`（catalog 导出也要用，业务域不能反向依赖 admin）。
# 这里保留同名 re-export，既有 `from backend.domain.admin.export_footer import append_export_footer` 不受影响。
from backend.common.export_footer import append_export_footer  # noqa: F401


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
