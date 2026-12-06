# backend/domain/admin/export_audit.py — 导出留痕（B-15，2026-12-04；X-31 起实现归口审计事件模块）
"""外部审查 P1（B-15）：审计 / 看板 / 通知三个导出端点**零留痕**。

X-31（2026-12-06 终审）：借还记录导出也要留痕，而它在 circulation 域——业务域不许反向
依赖 admin。`record_export` 的实现归口到 `catalog/audit_events.py`（审计事件唯一出口；
catalog 不被任何业务域禁止依赖）；本文件只保留 re-export 与时间解析，既有 import 不变。
"""

from __future__ import annotations

from datetime import datetime

from backend.common.exceptions import ValidationError
from backend.domain.catalog.audit_events import record_export

__all__ = ["parse_iso_datetime", "record_export"]


def parse_iso_datetime(value: str | None) -> datetime | None:
    """ISO 时间串 → datetime（空返回 None；格式错抛 ValidationError → 422）。

    放在 service/domain 层而不是 router：项目有"Router 零异常处理"纪律（架构关实测会判红）。
    """
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError("时间格式不正确（需 ISO 8601）") from None
