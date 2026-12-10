# backend/domain/identity/child_archive.py — 孩子档案归档（批 274）
"""甲方 2026-12-10 现场：临期孩有订单 → 物理删永远 409，管理端又没有"已删除孩子"视图。

口径（甲方拍板）：**加归档，不硬删**。
- 归档 = **只影响管理端列表展示**（默认隐藏、可筛出、可恢复）；
- 不删数据、不改 `member_status`、不拦家长端任何操作、订单/押金/借阅全部原样保留；
- 因此它不是"逻辑删除"，也不该被当作退会/停用使用——退会仍走既有退会流程。

为什么单独一个模块：`identity/service.py` 已 799 行（800 红线），归档逻辑不再往里加。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from backend.common.exceptions import NotFoundError, ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.identity.models import Child

#: 审计动作（与 `admin/audit_labels.py` / 前端标签表成对维护）
ACTION_ARCHIVE = "child.archive"
ACTION_UNARCHIVE = "child.unarchive"


def set_archived(db: Session, admin, child_id: int, archived: bool, reason: str) -> Child:
    """归档 / 恢复（幂等：状态相同不重复写审计）。

    - 冻结中（转让/退会审核）→ 422：与删除守卫同口径，避免"归档中被流程改状态"；
    - 有订单**不影响归档**——这正是本功能存在的理由。
    """
    text = (reason or "").strip()
    if not text:
        raise ValidationError("请填写归档原因" if archived else "请填写恢复原因")
    child = db.query(Child).filter(Child.id == child_id, Child.is_deleted == 0).first()
    if child is None:
        raise NotFoundError("孩子不存在")
    if child.operation_locked:
        raise ValidationError("孩子正在转让/退会审核流程中，不能归档/恢复")

    if bool(child.is_archived) == archived:
        return child

    child.is_archived = 1 if archived else 0
    child.archived_at = datetime.now() if archived else None
    publish_audit(
        db,
        admin=admin,
        action=ACTION_ARCHIVE if archived else ACTION_UNARCHIVE,
        target_type="child",
        target_id=str(child.id),
        detail={"name": child.name, "member_status": child.member_status},
        reason=text,
    )
    db.commit()
    return child
