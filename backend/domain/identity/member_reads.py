# backend/domain/identity/member_reads.py — 会员列表类只读查询（第一百九十五批拆出）
"""为什么单独成模块：`identity/service.py` 已贴 god-file 上限（799/800），而会员列表在
2026-11-30 又要加两个筛选维度（N 天内到期 / 资料缺失）与一个待办计数接口。

拆出的是**只读查询**（无锁、无事务、无写审计），不改变任何调用口径：
`ChildService.list_children` 仍是对外入口，内部委托到这里；`attention_counts` 同理。
两个查询共用同一套筛选语义，保证「徽标数字」与「列表结果」不会对不上。
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Query, Session

from backend.common.sql_utils import escape_like
from backend.domain.identity.models import Child, Parent


def children_query(
    db: Session,
    *,
    keyword: str | None = None,
    status: str | None = None,
    expiring_days: int | None = None,
    missing_profile: bool = False,
    archived: str = "exclude",
    deleted: str = "exclude",
) -> Query:
    """会员列表的统一筛选条件（列表与计数共用）。

    归档（批 274）：默认 `exclude`（首页/待办/计数都不含归档）；
    `only` = 只看归档；`include` = 全部（导出/排障用）。
    已删除（批 281，七维质检 P1-2）：默认 `exclude`；`only` = 只看软删孩子（恢复入口）。
    两个视图互斥：`deleted=only` 时不叠加归档条件（已删行不再关心归档状态）。
    """
    if deleted == "only":
        q = db.query(Child).filter(Child.is_deleted != 0)
    else:
        q = db.query(Child).filter(Child.is_deleted == 0)
        if archived == "exclude":
            q = q.filter(Child.is_archived == 0)
        elif archived == "only":
            q = q.filter(Child.is_archived == 1)
    if keyword:
        like = f"%{escape_like(keyword)}%"
        q = q.join(Parent, Child.parent_id == Parent.id).filter(
            or_(
                Child.name.like(like, escape="\\"),
                Child.english_name.like(like, escape="\\"),
                Parent.phone.like(like, escape="\\"),
                Parent.name.like(like, escape="\\"),
            )
        )
    else:
        q = q.join(Parent, Child.parent_id == Parent.id)
    if status:
        q = q.filter(Child.member_status == status)
    if expiring_days is not None:
        # 「N 天内到期」只算**未过期**的正式会员：已过期的自己去 expired 筛，
        # 混进来会让"还剩几天"变成误导（第一百九十五批甲方口径）。
        today = date.today()
        q = q.filter(
            Child.member_status == Child.MEMBER_FORMAL,
            Child.member_expire.isnot(None),
            Child.member_expire >= today,
            Child.member_expire <= today + timedelta(days=expiring_days),
        )
    if missing_profile:
        # 资料缺失：生日或性别没填（性别 2026-11-30 起建档必填，老数据仍可能有空洞）
        q = q.filter(or_(Child.birthday.is_(None), Child.gender.is_(None)))
    return q


def list_children_page(
    db: Session,
    page: int,
    page_size: int,
    keyword: str | None,
    status: str | None,
    *,
    expiring_days: int | None = None,
    missing_profile: bool = False,
    archived: str = "exclude",
    deleted: str = "exclude",
) -> tuple[list[Any], int]:
    """会员分页列表 → (rows 含 parent_name/parent_phone, total)。"""
    q = children_query(
        db,
        keyword=keyword,
        status=status,
        expiring_days=expiring_days,
        missing_profile=missing_profile,
        archived=archived,
        deleted=deleted,
    )
    total = q.count()
    rows = (
        q.add_columns(Parent.name, Parent.phone)
        .order_by(Child.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return rows, total


def attention_counts(db: Session, *, expiring_days: int = 7) -> dict[str, int]:
    """会员待办徽标计数（第一百九十五批：运营先看这三类，不必自己筛状态）。

    - `pending_evaluation`：待评估（观察期到点，等馆员定去留）
    - `expiring_7d`：N 天内到期（只算未过期正式会员）
    - `missing_profile`：生日或性别没填（建档质量）
    - `archived`：已归档（批 276：归档 chip 也要显示数字，否则运营不知道点进去有没有东西）
    - `deleted`：已删除（批 281：恢复入口的 chip 计数；与 `deleted=only` 列表同口径）
    """
    pending = children_query(db, status=Child.MEMBER_PENDING_EVALUATION).count()
    expiring = children_query(db, expiring_days=expiring_days).count()
    missing = children_query(db, missing_profile=True).count()
    archived = children_query(db, archived="only").count()
    deleted = children_query(db, deleted="only").count()
    return {
        "pending_evaluation": pending,
        "expiring_7d": expiring,
        "missing_profile": missing,
        "archived": archived,
        "deleted": deleted,
    }


def has_orders_map(db: Session, child_ids: list[int]) -> dict[int, bool]:
    """批量判定"是否存在未删订单"（批 274：列表原先是每行一次 count，N+1）。

    与 `ChildService.has_orders` **同一口径**（任意状态含 cancelled）；只改查询形状。
    """
    from backend.domain.identity.models import Order

    if not child_ids:
        return {}
    rows = (
        db.query(Order.child_id)
        .filter(Order.child_id.in_(child_ids), Order.is_deleted == 0)
        .distinct()
        .all()
    )
    return {cid: True for (cid,) in rows if cid is not None}


def child_has_orders(db: Session, child_id: int) -> bool:
    """单个孩子的"存在未删订单"判定（批 274：实现从 service 下沉，列表/守卫共用）。"""
    from backend.domain.identity.models import Order

    return (
        db.query(Order.id).filter(Order.child_id == child_id, Order.is_deleted == 0).first()
        is not None
    )


def child_with_parent(db: Session, child_id: int) -> tuple[Any, str, str] | None:
    """孩子详情 + 家长姓名/手机号（批 277）。

    为什么在这里：前端详情接口一直只返回 `ChildResponse`，抽屉里"家长"渲染成空的「 · 」
    （2026-12-10 甲方现场：「弹出的家长都没有显示，就显示一个点」）。列表接口早已返回
    `ChildWithParentResponse`，详情接口补同一份字段；Router 不许 ORM，所以查询放这里。
    """
    from backend.domain.identity.models import Child, Parent

    row = (
        db.query(Child, Parent.name, Parent.phone)
        .join(Parent, Parent.id == Child.parent_id)
        .filter(Child.id == child_id, Child.is_deleted == 0)
        .first()
    )
    if row is None:
        return None
    return row
