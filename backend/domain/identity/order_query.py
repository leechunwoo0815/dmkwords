# backend/domain/identity/order_query.py — 订单列表筛选与快捷视图（批 274）
"""甲方 2026-12-10 现场：订单 tab 只能按订单号/备注 + 状态筛，想看"某个孩子的单"只能肉眼翻页。

本模块只做**只读查询**（无锁、无事务、无写审计），对外仍是 `OrderService.list_orders`
（内部委托到这里）——原实现留在 `order_service.py` 会撞 800 行红线（745 + 8 个筛选维度）。

筛选口径（与前端快捷视图一一对应）：
- `child_id` / `parent_id`：按孩子/家长精确定位；
- `order_type` / `pay_method`：对账常用；
- `refund_status=in_flight`：退款在途 = `pending/approved/processing`（与 S2 订单行按钮同源）；
- `date_from/date_to`：**下单日期**自然日闭区间；`paid_from/paid_to`：**收款日期**自然日闭区间
  （两者分开，是因为"今天收的钱"和"今天下的单"在对账时不是一回事）。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Query, Session

from backend.common.exceptions import ValidationError
from backend.common.sql_utils import escape_like
from backend.domain.identity.models import Order
from backend.domain.identity.order_views import deposit_refund_map, name_maps

#: 受控排序白名单（非法值 422 暴露前端 bug，禁静默回退；X-39 一律补 id 第二键）
ORDER_SORTS = {
    "amount_asc": (Order.amount.asc(), Order.id.asc()),
    "amount_desc": (Order.amount.desc(), Order.id.desc()),
    "created_at_asc": (Order.create_time.asc(), Order.id.asc()),
    "created_at_desc": (Order.create_time.desc(), Order.id.desc()),
}

#: "退款在途"= 已申请但未终态（终态 refunded / 无退款 none）
REFUND_IN_FLIGHT = ("pending", "approved", "processing")


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time.min)


def _day_end_exclusive(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time.min)


def apply_filters(
    q: Query,
    *,
    status: str | None = None,
    keyword: str | None = None,
    child_id: int | None = None,
    parent_id: int | None = None,
    order_type: str | None = None,
    pay_method: str | None = None,
    refund_status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    paid_from: date | None = None,
    paid_to: date | None = None,
) -> Query:
    """把筛选条件套到订单查询上（列表与计数/导出共用这一份）。"""
    if status:
        q = q.filter(Order.status == status)
    if keyword:
        like = f"%{escape_like(keyword)}%"
        q = q.filter(
            or_(Order.order_no.like(like, escape="\\"), Order.remark.like(like, escape="\\"))
        )
    if child_id:
        q = q.filter(Order.child_id == child_id)
    if parent_id:
        q = q.filter(Order.parent_id == parent_id)
    if order_type:
        q = q.filter(Order.order_type == order_type)
    if pay_method:
        q = q.filter(Order.pay_method == pay_method)
    if refund_status == "in_flight":
        q = q.filter(Order.refund_status.in_(REFUND_IN_FLIGHT))
    elif refund_status:
        q = q.filter(Order.refund_status == refund_status)
    if date_from is not None:
        q = q.filter(Order.create_time >= _day_start(date_from))
    if date_to is not None:
        q = q.filter(Order.create_time < _day_end_exclusive(date_to))
    if paid_from is not None:
        q = q.filter(Order.paid_at.isnot(None), Order.paid_at >= _day_start(paid_from))
    if paid_to is not None:
        q = q.filter(Order.paid_at.isnot(None), Order.paid_at < _day_end_exclusive(paid_to))
    return q


def list_orders(
    db: Session,
    page: int,
    page_size: int,
    *,
    status: str | None = None,
    keyword: str | None = None,
    order_by: str | None = None,
    child_id: int | None = None,
    parent_id: int | None = None,
    order_type: str | None = None,
    pay_method: str | None = None,
    refund_status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    paid_from: date | None = None,
    paid_to: date | None = None,
) -> tuple[list[Any], int, dict[int, int], dict[int, dict]]:
    """分页查询 → (rows 含 child/parent 名, total, enrollment_map, deposit_map)。"""
    q = apply_filters(
        db.query(Order).filter(Order.is_deleted == 0),
        status=status,
        keyword=keyword,
        child_id=child_id,
        parent_id=parent_id,
        order_type=order_type,
        pay_method=pay_method,
        refund_status=refund_status,
        date_from=date_from,
        date_to=date_to,
        paid_from=paid_from,
        paid_to=paid_to,
    )
    order_clause = None
    if order_by:
        order_clause = ORDER_SORTS.get(order_by)
        if order_clause is None:
            raise ValidationError(
                f"order_by 取值非法：{order_by}（白名单：amount/created_at × asc/desc）"
            )
    total = q.count()
    q = q.order_by(*order_clause) if order_clause is not None else q.order_by(Order.id.desc())
    orders = q.offset((page - 1) * page_size).limit(page_size).all()
    cmap, pmap = name_maps(db, orders)
    out = [(o, cmap.get(o.child_id), pmap.get(o.parent_id)) for o in orders]
    # 活动报名高亮锚点（批量一次查映射，零 N+1）
    order_ids = [o.id for o in orders]
    enrollment_map: dict[int, int] = {}
    if order_ids:
        from backend.domain.activity.models import ActivityEnrollment

        erows = (
            db.query(ActivityEnrollment.order_id, ActivityEnrollment.id)
            .filter(
                ActivityEnrollment.order_id.in_(order_ids),
                ActivityEnrollment.is_deleted == 0,
            )
            .all()
        )
        enrollment_map = {oid: eid for oid, eid in erows}
    deposit_map = deposit_refund_map(db, list({o.child_id for o, _, _ in out}))
    return out, total, enrollment_map, deposit_map


def quick_view_counts(db: Session) -> dict[str, int]:
    """快捷视图计数（与列表同一筛选实现，避免"徽标 3 条、点开 5 条"）。"""
    today = date.today()
    return {
        "today_new": apply_filters(
            db.query(Order).filter(Order.is_deleted == 0), date_from=today, date_to=today
        ).count(),
        "refund_in_flight": apply_filters(
            db.query(Order).filter(Order.is_deleted == 0), refund_status="in_flight"
        ).count(),
    }
