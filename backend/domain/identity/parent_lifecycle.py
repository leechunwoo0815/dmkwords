# backend/domain/identity/parent_lifecycle.py — 家长软删（级联孩子）与同号复活的恢复语义
"""从 `identity/service.py` 抽出（批 281：service.py 贴 800 行红线）。

三条口径（都容易被"只改一处"改坏）：

1. **删家长要求名下无订单**（任意状态含 cancelled）——资金历史存在就不能删档案；
2. 删家长会**级联软删**名下未删孩子，并打 `deleted_with_parent=1`；
   同号重建家长（既有"同号=同一个人"复活口径）只恢复带这个标记的孩子——
   管理员单独删档的孩子保持删除，避免"复活家长把不想复活的数据一起带回来"；
3. 删除/复活都要换 token 代数、释放 openid（B0-5：否则删档前签发的 token 会随复活活过来）。
"""

from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, NotFoundError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.identity.models import Child, Order, Parent


def parent_has_orders(db: Session, parent_id: int) -> bool:
    """名下任一孩子存在未删订单（任意状态含 cancelled）→ 守卫口径（用户拍板）。"""
    return (
        db.query(func.count(Order.id))
        .filter(Order.parent_id == parent_id, Order.is_deleted == 0)
        .scalar()
    ) > 0


def delete_parent(db: Session, admin, parent_id: int) -> None:
    """软删家长 + 级联软删孩子（订单守卫 409）。"""
    if parent_has_orders(db, parent_id):
        raise ConflictError("该家长名下已创建订单，禁止删除")
    parent = db.query(Parent).filter(Parent.id == parent_id, Parent.is_deleted == 0).first()
    if parent is None:
        raise NotFoundError("家长不存在")
    parent.is_deleted = 1
    # B0-5（2026-11-26 双审查）：删档即撤销登录态——否则删档前签发的 token 会随"同号复活"
    # 一起活过来（见 `ParentService.create` 的复活分支）。+1 是永久的：即便反复删除/复活也不会回到旧代数。
    parent.token_generation = int(parent.token_generation or 0) + 1
    # openid 是全局唯一索引：留在已删档案上会让该微信再也绑不了新账号
    # （`_bind_openid_to_parent` 实测拦成"请联系馆员处理"），删档即释放。
    parent.wechat_openid = None
    # 批 281（P1-2）：打级联标记——同号重建家长时据此只恢复这批孩子；
    # 审计里记下被带走的孩子，管理员事后能回答"删家长时删掉了谁"。
    cascaded_children = (
        db.query(Child.id, Child.name)
        .filter(Child.parent_id == parent_id, Child.is_deleted == 0)
        .order_by(Child.id)
        .all()
    )
    db.query(Child).filter(Child.parent_id == parent_id, Child.is_deleted == 0).update(
        {"is_deleted": 1, "deleted_with_parent": 1}
    )
    publish_audit(
        db,
        admin=admin,
        action="parent.delete",
        target_type="parent",
        target_id=str(parent.id),
        detail={
            "name": parent.name,
            "phone": parent.phone,
            "cascaded_children": [{"id": cid, "name": cname} for cid, cname in cascaded_children],
        },
    )
    db.commit()


def restore_cascaded_children(db: Session, parent_id: int) -> list[tuple[int, str]]:
    """同号复活家长时恢复被级联删的孩子；返回 `[(id, name)]` 供审计。

    **只恢复** `deleted_with_parent=1` 的行：单独删档（管理员误删/家长要求删）不在复活语义内。
    """
    restored = (
        db.query(Child.id, Child.name)
        .filter(
            Child.parent_id == parent_id,
            Child.is_deleted != 0,
            Child.deleted_with_parent == 1,
        )
        .order_by(Child.id)
        .all()
    )
    if restored:
        db.query(Child).filter(Child.id.in_([cid for cid, _ in restored])).update(
            {"is_deleted": 0, "deleted_with_parent": 0},
            synchronize_session=False,
        )
    return [(cid, cname) for cid, cname in restored]
