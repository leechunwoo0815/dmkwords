# backend/domain/admin/export_audit.py — 导出留痕（B-15，2026-12-04）
"""外部审查 P1（B-15）：审计 / 看板 / 通知三个导出端点**零留痕**。

为什么必须记："谁在什么时候导出了全量审计"事后无法回答，而导出恰是最容易把数据带走的动作。
只记动作与体量（bytes），**不记导出内容**——避免把家长手机号之类的东西二次写进审计表。

为什么单独成模块：`admin/service.py` 已贴 800 行红线（架构关），导出留痕只有两个小函数，
放进新建的小模块比继续挤 service 更合适；`service.py` 反过来 import 时间解析（同一口径）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from backend.common.exceptions import ValidationError
from backend.domain.catalog.audit_events import publish_audit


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


def record_export(db: Session, admin, action: str, target_type: str, content: bytes) -> None:
    """导出留痕：记动作 + 体量，并**显式收尾事务**。

    审计订阅器是"只 add、跟随发布方事务"（业务写入与审计同事务，这是有意的）；而导出端点
    自身没有其它写入，不在这里 commit 就等于"事件发了、行没落库"（首轮 4 条用例全红的根因）。
    """
    publish_audit(
        db,
        admin=admin,
        action=action,
        target_type=target_type,
        target_id="export",
        detail={"bytes": len(content)},
        reason="导出报表",
    )
    db.commit()
