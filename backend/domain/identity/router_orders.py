# backend/domain/identity/router_orders.py — 订单列表/计数/导出（批 274）
"""从 `identity/router.py`（795 行）拆出：订单列表要加 8 个筛选维度 + 快捷视图 + 导出，
留在原文件必撞 800 行红线。路径不变（仍挂 `/api/admin` 前缀），前端无感。

筛选口径见 `order_query`；导出见 `order_export`（两者与列表共用同一份 `apply_filters`）。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.common.base_schema import PaginatedResponse
from backend.database import get_db
from backend.domain.identity.order_export import export_orders_excel
from backend.domain.identity.schemas import OrderCountsResponse, OrderResponse
from backend.domain.identity.service import OrderService
from backend.middleware.admin_rbac import require_perm

router = APIRouter(tags=["identity"])


@router.get("/orders", response_model=PaginatedResponse[OrderResponse])
def list_orders(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = Query(None),
    keyword: str | None = Query(None, description="订单号 / 备注"),
    order_by: str | None = Query(None, description="amount/created_at × asc/desc"),
    # 批 274：定位到人、对账常用维度（与导出同参数同名）
    child_id: int | None = Query(None, description="只看某个孩子的订单"),
    parent_id: int | None = Query(None, description="只看某个家长的订单"),
    order_type: str | None = Query(None),
    pay_method: str | None = Query(None),
    refund_status: str | None = Query(
        None, description="in_flight = 退款在途（pending/approved/processing）"
    ),
    date_from: date | None = Query(None, description="下单日期起（含，自然日）"),
    date_to: date | None = Query(None, description="下单日期止（含，自然日）"),
    paid_from: date | None = Query(None, description="收款日期起（含，自然日）"),
    paid_to: date | None = Query(None, description="收款日期止（含，自然日）"),
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    rows, total, enrollment_map, deposit_map = OrderService(db).list_orders(
        page,
        page_size,
        status,
        keyword,
        order_by,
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
    items = []
    for order, child_name, parent_name in rows:
        item = OrderResponse.model_validate(order)
        item.amount = str(order.amount)
        item.child_name = child_name
        item.parent_name = parent_name
        item.enrollment_id = enrollment_map.get(order.id)
        if order.order_type in ("deposit", "deposit_supplement"):
            info = deposit_map.get(order.child_id) or {}
            item.deposit_refunded_amount = info.get("deposit_refunded_amount", "0.00")
            item.deposit_status = info.get("deposit_status", "")
        items.append(item)
    return PaginatedResponse[OrderResponse].create(
        items=items, total=total, page=page, page_size=page_size
    )


@router.get("/orders/counts", response_model=OrderCountsResponse)
def order_counts(
    keyword: str | None = Query(None),
    child_id: int | None = Query(None),
    parent_id: int | None = Query(None),
    order_type: str | None = Query(None),
    pay_method: str | None = Query(None),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    paid_from: date | None = Query(None),
    paid_to: date | None = Query(None),
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """订单各状态计数 + 快捷视图计数（跟随孩子/关键词/类型/收款方式/日期筛选）。"""
    return OrderService(db).counts(
        keyword=keyword,
        child_id=child_id,
        parent_id=parent_id,
        order_type=order_type,
        pay_method=pay_method,
        date_from=date_from,
        date_to=date_to,
        paid_from=paid_from,
        paid_to=paid_to,
    )


@router.get("/orders/export")
def export_orders(
    status: str | None = Query(None),
    keyword: str | None = Query(None),
    child_id: int | None = Query(None),
    parent_id: int | None = Query(None),
    order_type: str | None = Query(None),
    pay_method: str | None = Query(None),
    refund_status: str | None = Query(None),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    paid_from: date | None = Query(None),
    paid_to: date | None = Query(None),
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """按当前筛选导出订单 Excel（上限 1 万行；页脚 + `order.export` 审计）。"""
    from backend.domain.catalog.audit_events import record_export

    data = export_orders_excel(
        db,
        admin.display_name or admin.username,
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
    record_export(db, admin, "order.export", "order", data.content)
    return StreamingResponse(
        iter([data.content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="orders.xlsx"'},
    )
