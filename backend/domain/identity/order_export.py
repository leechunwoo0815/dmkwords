# backend/domain/identity/order_export.py — 订单导出 Excel（批 274）
"""甲方现场：对账要"把当前筛选的订单导给老板"，原先只能一页页截图。

口径与图书/借还导出一致：按**当前筛选**导出（不是本页）、上限 1 万行且如实写明、
页脚四行（导出人/时间/筛选/行数）、留痕由路由层 `record_export` 写 `order.export`。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from io import BytesIO
from typing import Any

from sqlalchemy.orm import Session

ORDER_EXPORT_LIMIT = 10000

STATUS_TEXT = {
    "pending_payment": "待支付",
    "pending_manual_confirm": "待确认收款",
    "paid": "已收款",
    "cancelled": "已取消",
    "refunded": "已退款",
}

TYPE_TEXT = {
    "first_activity_fee": "首次活动费",
    "observation_fee": "观察期费",
    "formal_fee": "正式会员费",
    "activity_fee": "活动费",
    "deposit": "押金",
    "deposit_supplement": "押金补缴",
    "custom": "自定义单",
}


@dataclass
class OrderExportResult:
    content: bytes
    row_count: int
    total: int


def _filters_text(**kw: Any) -> str:
    parts: list[str] = []
    if kw.get("keyword"):
        parts.append(f"关键词={kw['keyword']}")
    if kw.get("child_id"):
        parts.append(f"孩子ID={kw['child_id']}")
    if kw.get("parent_id"):
        parts.append(f"家长ID={kw['parent_id']}")
    if kw.get("order_type"):
        parts.append(f"类型={TYPE_TEXT.get(kw['order_type'], kw['order_type'])}")
    if kw.get("status"):
        parts.append(f"状态={STATUS_TEXT.get(kw['status'], kw['status'])}")
    if kw.get("pay_method"):
        parts.append(f"收款方式={kw['pay_method']}")
    if kw.get("refund_status") == "in_flight":
        parts.append("退款在途")
    elif kw.get("refund_status"):
        parts.append(f"退款状态={kw['refund_status']}")
    for label, frm, to in (
        ("下单", "date_from", "date_to"),
        ("收款", "paid_from", "paid_to"),
    ):
        if kw.get(frm) or kw.get(to):
            parts.append(f"{label}={kw.get(frm) or '不限'}~{kw.get(to) or '不限'}")
    return "；".join(parts) if parts else "全部订单"


def export_orders_excel(
    db: Session,
    operator: str,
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
) -> OrderExportResult:
    """导出订单（筛选参数与列表同名同义）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    from backend.common.export_footer import append_export_footer
    from backend.common.sheet_safety import safe_row
    from backend.domain.identity import order_query
    from backend.domain.identity.models import Order
    from backend.domain.identity.order_views import name_maps

    q = order_query.apply_filters(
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
    total = q.count()
    rows = q.order_by(Order.id.desc()).limit(ORDER_EXPORT_LIMIT).all()
    cmap, pmap = name_maps(db, rows)

    wb = Workbook()
    ws = wb.active
    ws.title = "订单"
    header = [
        "订单号",
        "孩子",
        "家长",
        "类型",
        "金额",
        "状态",
        "收款方式",
        "退款状态",
        "下单时间",
        "收款时间",
        "备注",
    ]
    # 批 290C（P1-03 / S630）：超出 1 万行时首行如实写明（与图书导出口径一致）
    if total > len(rows):
        ws.append(
            [
                f"注意：符合条件的订单共 {total} 条，本表仅导出最新 {len(rows)} 条"
                f"（上限 {ORDER_EXPORT_LIMIT}）——请缩小筛选范围后分批导出。"
            ]
        )
    ws.append(header)
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for o in rows:
        ws.append(
            safe_row(
                [
                    o.order_no,
                    cmap.get(o.child_id, ""),
                    pmap.get(o.parent_id, ""),
                    TYPE_TEXT.get(o.order_type, o.order_type),
                    str(o.amount),
                    STATUS_TEXT.get(o.status, o.status),
                    o.pay_method or "",
                    o.refund_status or "none",
                    o.create_time.strftime("%Y-%m-%d %H:%M") if o.create_time else "",
                    o.paid_at.strftime("%Y-%m-%d %H:%M") if o.paid_at else "",
                    o.remark or "",
                ]
            )
        )
    append_export_footer(
        ws,
        actor_name=operator,
        filters=_filters_text(
            keyword=keyword,
            child_id=child_id,
            parent_id=parent_id,
            order_type=order_type,
            status=status,
            pay_method=pay_method,
            refund_status=refund_status,
            date_from=date_from,
            date_to=date_to,
            paid_from=paid_from,
            paid_to=paid_to,
        ),
        row_count=len(rows),
        total=total,
        limit=ORDER_EXPORT_LIMIT,
    )
    buf = BytesIO()
    wb.save(buf)
    return OrderExportResult(content=buf.getvalue(), row_count=len(rows), total=total)
