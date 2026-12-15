# backend/domain/reading/router.py — 管理端预约管理 + 孩子阅读档案（WM6）
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from backend.common.base_schema import BaseSchema
from backend.common.list_meta import LIST_META_RESPONSES, stamp_list_meta
from backend.database import get_db
from backend.domain.reading.service import ReservationAdminService
from backend.middleware.admin_rbac import require_perm

router = APIRouter(tags=["reading-admin"])


class ReservationItemResponse(BaseSchema):
    id: int
    child_id: int
    child_name: str
    parent_name: str
    parent_phone: str
    book_id: int
    book_title: str
    copy_id: int
    status: str
    created_at: datetime
    expires_at: datetime
    expired: bool


class CheckOutResponse(BaseSchema):
    reservation_id: int
    borrow_record_id: int
    due_at: datetime


class FinishedBookItem(BaseSchema):
    book_id: int
    title: str
    author: str | None
    word_count: int | None
    finished_at: datetime
    reading_minutes: int


class ChildReadingProfileResponse(BaseSchema):
    child_id: int
    child_name: str
    member_status: str
    total_finished: int
    total_reading_minutes: int
    total_checkin_days: int
    current_streak: int
    finished_books: list[FinishedBookItem]


@router.get(
    "/reservations",
    response_model=list[ReservationItemResponse],
    responses=LIST_META_RESPONSES,
)
def list_reservations(
    response: Response,
    status: str | None = None,
    keyword: str | None = Query(None),
    page: int = Query(1, ge=1, description="页码（服务端分页，B-14）"),
    page_size: int = Query(200, ge=1, le=200, description="每页条数（上限 200）"),
    admin: Any = Depends(require_perm("borrow.operate")),
    db: Session = Depends(get_db),
):
    """预约管理列表（默认全部；status=active 看锁定中；keyword 模糊搜索）。

    B-14：改**服务端分页**（原先硬截断 200 条，历史预约被静默挤掉、运营以为没有老单）。
    响应体形状不变，总数与"还有没有下一页"经响应头如实告知（`X-Total-Count` /
    `X-List-Truncated`，与退会/转让台账同口径）。
    """
    svc = ReservationAdminService(db)
    rows, total = svc.list_reservations(status, keyword, page, page_size)
    stamp_list_meta(
        response,
        loaded=len(rows),
        limit=svc.ADMIN_LIST_LIMIT,
        total=total,
        offset=(page - 1) * page_size,
    )
    return rows


@router.post("/reservations/{reservation_id}/checkout", response_model=CheckOutResponse)
def checkout_reservation(
    reservation_id: int,
    admin: Any = Depends(require_perm("borrow.operate")),
    db: Session = Depends(get_db),
):
    """核销预约转借阅（到店取书）。"""
    record, res = ReservationAdminService(db).checkout(admin, reservation_id)
    return CheckOutResponse(reservation_id=res.id, borrow_record_id=record.id, due_at=record.due_at)


class ReservationCancelOPSRequest(BaseSchema):
    reason: str = ""


class ReservationCancelOPSResponse(BaseSchema):
    reservation_id: int
    status: str


@router.post("/reservations/{reservation_id}/cancel", response_model=ReservationCancelOPSResponse)
def cancel_reservation_by_admin(
    reservation_id: int,
    body: ReservationCancelOPSRequest,
    admin: Any = Depends(require_perm("borrow.operate")),
    db: Session = Depends(get_db),
):
    """馆员代客取消预约（2026-12-07）：只允许锁定中；原因必填、通知家长、写审计。"""
    res = ReservationAdminService(db).cancel_by_admin(admin, reservation_id, body.reason)
    return {"reservation_id": res.id, "status": res.status}


@router.get("/children/{child_id}/reading", response_model=ChildReadingProfileResponse)
def child_reading_profile(
    child_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """孩子档案的阅读数据（WM6 手册步骤 14）。"""
    return ReservationAdminService(db).child_reading_profile(child_id)
