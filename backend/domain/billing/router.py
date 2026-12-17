# backend/domain/billing/router.py — 押金 API
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import Field, field_validator
from sqlalchemy.orm import Session

from backend.common.base_schema import BaseSchema, PaginatedResponse
from backend.database import get_db
from backend.domain.billing.schemas import DepositOrderCreatedResponse
from backend.domain.billing.service import DepositService
from backend.middleware.admin_rbac import require_perm

router = APIRouter(tags=["billing"])


class DepositResponse(BaseSchema):
    id: int
    child_id: int
    child_name: str = ""
    amount: str
    available_amount: str
    deducted_amount: str
    supplemented_total: str
    status: str
    unpaid_balance: str


class DepositLedgerResponse(BaseSchema):
    id: int
    entry_type: str
    amount: str
    balance_after: str
    reason: str
    related_copy_id: int | None
    created_at: datetime = Field(alias="create_time")

    @field_validator("amount", "balance_after", mode="before")
    @classmethod
    def _dec_to_str(cls, v):
        return str(v)


class DeductRequest(BaseSchema):
    amount: Decimal = Field(
        ...,
        gt=0,
        max_digits=10,
        decimal_places=2,
        description="赔偿金额（元，正数）",
    )
    reason: str = Field(..., min_length=1, max_length=200, description="事由（关联图书等，留痕）")
    copy_id: int | None = Field(None, description="关联副本ID")
    client_request_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="幂等键（必填，客户端生成；同一键重试不重复扣款，B1-5）",
    )


@router.get("/deposits", response_model=PaginatedResponse[DepositResponse])
def list_deposits(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = Query(None),
    keyword: str | None = Query(None),
    child_id: int | None = Query(None, ge=1),
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    rows, total = DepositService(db).list_deposits(
        page, page_size, status, keyword, child_id=child_id
    )
    items = []
    for dep, child in rows:  # 第八轮 P2-12：查询不再带 Order（详见 service 注释）
        item = DepositResponse(
            id=dep.id,
            child_id=dep.child_id,
            child_name=child.name,
            amount=str(dep.amount),
            available_amount=str(dep.available_amount),
            deducted_amount=str(dep.deducted_amount),
            supplemented_total=str(dep.supplemented_total),
            status=dep.status,
            unpaid_balance=str(dep.unpaid_balance),
        )
        items.append(item)
    return PaginatedResponse[DepositResponse].create(
        items=items, total=total, page=page, page_size=page_size
    )


@router.get("/deposits/children/{child_id}", response_model=DepositResponse | None)
def get_deposit(
    child_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """孩子押金账户摘要。

    第十轮 W2-D5（P3，2026-10-25）：**区分"孩子不存在"与"孩子存在但还没有押金账户"**——
    原先两者都返回 `200 + null`，与同族端点（`/children/{id}` 404、`/children/{id}/growth` 404）
    口径不一：管理端拿 null 无法判断是"ID 打错"还是"这孩子没缴过押金"，
    于是把"打错 ID"当"未缴"处理（典型误操作是照着错号去收第二笔）。
    """
    service = DepositService(db)
    service.ensure_child(child_id)
    dep, child_name = service.get_child_deposit_summary(child_id)
    if not dep:
        return None
    return DepositResponse(
        id=dep.id,
        child_id=dep.child_id,
        child_name=child_name,
        amount=str(dep.amount),
        available_amount=str(dep.available_amount),
        deducted_amount=str(dep.deducted_amount),
        supplemented_total=str(dep.supplemented_total),
        status=dep.status,
        unpaid_balance=str(dep.unpaid_balance),
    )


@router.get("/deposits/ledgers/export")
def export_deposit_ledgers(
    child_id: int | None = Query(None, ge=1),
    keyword: str | None = Query(None),
    status: str | None = Query(None),
    entry_type: str | None = Query(None),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """X-21（批 289）+ 批 290A：押金台账导出（支持 child_id/status/keyword 所见即所导）。"""
    from backend.domain.billing.ledger_export import export_deposit_ledgers_excel
    from backend.domain.catalog.audit_events import record_export

    data = export_deposit_ledgers_excel(
        db,
        admin.display_name or admin.username,
        keyword=keyword,
        child_id=child_id,
        status=status,
        entry_type=entry_type,
        date_from=date_from,
        date_to=date_to,
    )
    record_export(db, admin, "deposit.ledger_export", "deposit", data.content)
    return StreamingResponse(
        iter([data.content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="deposit-ledgers.xlsx"'},
    )


@router.get("/deposits/children/{child_id}/ledgers", response_model=list[DepositLedgerResponse])
def get_deposit_ledgers(
    child_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    service = DepositService(db)
    service.ensure_child(child_id)
    _, ledgers = service.get_by_child(child_id)
    out = []
    for entry in ledgers:
        item = DepositLedgerResponse.model_validate(entry)
        item.amount = str(entry.amount)
        item.balance_after = str(entry.balance_after)
        out.append(item)
    return out


@router.post("/deposits/children/{child_id}/orders", response_model=DepositOrderCreatedResponse)
def create_deposit_order(
    child_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    order = DepositService(db).create_deposit_order(admin, child_id)
    return {
        "order_id": order.id,
        "order_no": order.order_no,
        "amount": str(order.amount),
        "status": order.status,
    }


@router.post(
    "/deposits/children/{child_id}/supplement-orders", response_model=DepositOrderCreatedResponse
)
def create_supplement_order(
    child_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    order = DepositService(db).create_supplement_order(admin, child_id)
    return {
        "order_id": order.id,
        "order_no": order.order_no,
        "amount": str(order.amount),
        "status": order.status,
    }


@router.post("/deposits/children/{child_id}/deduct", response_model=DepositResponse)
def deduct_deposit(
    child_id: int,
    body: DeductRequest,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):

    dep, child_name = DepositService(db).deduct(
        admin, child_id, body.amount, body.reason, body.copy_id, body.client_request_id
    )
    return DepositResponse(
        id=dep.id,
        child_id=dep.child_id,
        child_name=child_name,
        amount=str(dep.amount),
        available_amount=str(dep.available_amount),
        deducted_amount=str(dep.deducted_amount),
        supplemented_total=str(dep.supplemented_total),
        status=dep.status,
        unpaid_balance=str(dep.unpaid_balance),
    )
