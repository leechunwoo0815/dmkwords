# backend/domain/identity/child_lifecycle.py — 孩子软删/恢复（批 281，七维质检 P1-2）
"""从 `identity/service.py` 抽出：该文件已贴架构关 800 行红线，而软删/恢复是一组完整语义。

为什么单独成模块：删除与恢复必须共用同一套守卫口径（订单守卫 409 / 冻结守卫 422 / 家长未删），
写在 service 里会和档案编辑混在一起，后续任何一处加闸都容易只改一边。这里放**写路径**，
只读查询仍在 `member_reads`。

口径：
- 删除是**软删**（`is_deleted=1`）：不动会员状态/订单/押金/借阅/打卡/词账；
- 单独删除的孩子 `deleted_with_parent=0`——同号重建家长**不**自动恢复它（见 `parent_lifecycle`）；
- 恢复只清 `is_deleted` 与级联标记；家长已删时拒绝（否则恢复出来的孩子无人可见）。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.identity.lock_order import lock_child
from backend.domain.identity.models import Child, Parent


def _get_active_child(db: Session, child_id: int) -> Child:
    child = db.query(Child).filter(Child.id == child_id, Child.is_deleted == 0).first()
    if not child:
        raise NotFoundError("孩子不存在")
    return child


def delete_child(db: Session, admin, child_id: int) -> None:
    """软删孩子档案（WM3-B1；订单守卫 409 + 冻结守卫 422）。"""
    child = _get_active_child(db, child_id)
    # 2026-10-13（第五十一轮·BDD 转让解封亲验）：**冻结期禁删档案**。原实现只靠订单守卫，
    # 而**受让方**（none/withdrawn 状态）没有订单 → 冻结期间可被删档，转让单随即指向已删孩子
    # （PRD §3.5 第 3 条"两个孩子的相关操作暂时冻结"）。转出方本来就被订单守卫拦住，
    # 这里补上冻结判据，把"双方"都收口。
    if child.operation_locked:
        raise ValidationError("孩子正在转让/退会审核流程中，不能删除档案")
    from backend.domain.identity.member_reads import child_has_orders

    if child_has_orders(db, child_id):
        raise ConflictError("该孩子已创建订单，禁止删除")
    child.is_deleted = 1
    # 批 281（P1-2）：单独删档不是"随家长删除"，不能在同号重建家长时被自动恢复
    child.deleted_with_parent = 0
    publish_audit(
        db,
        admin=admin,
        action="child.delete",
        target_type="child",
        target_id=str(child.id),
        detail={"name": child.name, "parent_id": child.parent_id},
    )
    db.commit()


def restore_child(db: Session, admin, child_id: int, reason: str) -> Child:
    """恢复**软删**的孩子档案（批 281 / 七维质检 P1-2）。

    为什么需要：原有链路只有"删"，没有"恢复"——误删无订单孩子后，打卡/词账/积分/阅读圈帖子
    都还在库，但管理端界面再也访问不到，家长也无法自助恢复。这里只清软删标记，不动会员状态、
    订单、押金、借阅（删档本来就没删这些）。

    守卫：
    - 原因必填（进审计 `child.restore`）；
    - 家长必须**未删**：家长已删时恢复出来的孩子挂在已删家长下，列表/家长端都看不见，
      等于假恢复。正确出口是先用同一手机号重建家长（会自动恢复被级联的孩子）。
    """
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("请填写恢复原因")
    # 锁序原语（`lock_order.lock_child` 自带 populate_existing）：手工 with_for_update 会被
    # `check_lock_order` 判红，而且容易漏刷新身份映射。
    child = lock_child(db, child_id)
    if child is None or child.is_deleted == 0:
        raise NotFoundError("孩子档案不存在或未删除")
    parent = db.query(Parent).filter(Parent.id == child.parent_id).first()
    if parent is None or parent.is_deleted:
        raise ConflictError(
            "该孩子的家长档案已删除，请先用同一手机号重新建档家长（会一并恢复被级联删除的孩子）"
        )
    child.is_deleted = 0
    child.deleted_with_parent = 0
    publish_audit(
        db,
        admin=admin,
        action="child.restore",
        target_type="child",
        target_id=str(child.id),
        detail={"name": child.name, "parent_id": child.parent_id},
        reason=reason,
    )
    db.commit()
    return child
