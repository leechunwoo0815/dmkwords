# backend/domain/activity/miniapp_router.py — 小程序活动 API（/api/miniapp）
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy.orm import Session

from backend.common.base_schema import BaseSchema
from backend.common.exceptions import ForbiddenError, ValidationError
from backend.common.list_meta import LIST_META_RESPONSES, stamp_list_meta
from backend.common.media_paths import is_within
from backend.database import get_db
from backend.domain.activity.admin_service import AdminActivityService
from backend.domain.activity.past_service import PastActivityService
from backend.domain.activity.schemas import ActivityVisitorEnrollResponse
from backend.domain.activity.service import ActivityService
from backend.domain.activity.visitor_service import ActivityVisitorService
from backend.domain.identity.auth import child_of_parent, get_current_parent, get_visitor_ctx
from backend.domain.identity.media_ticket import visitor_from_media_auth
from backend.middleware.rate_limit import rate_limit

router = APIRouter(tags=["activity-miniapp"])


@router.get(
    "/activities",
    responses=LIST_META_RESPONSES,
)
def list_activities(
    response: Response, child_id: int | None = None, auth: Any = Depends(get_visitor_ctx)
):
    """家长端近期活动（P2-44：50 条硬上限经响应头如实告知）；批 311 访客可只读。"""
    parent, db, _payload = auth
    if parent is None:
        child = None
    else:
        if child_id is None:
            raise ValidationError("缺少 child_id")
        child = child_of_parent(db, parent.id, child_id)
    svc = ActivityService(db)
    rows = svc.list_upcoming(child)
    stamp_list_meta(response, loaded=len(rows), limit=svc.UPCOMING_LIMIT)
    return rows


@router.get(
    "/activities/past",
    responses=LIST_META_RESPONSES,
)
def activities_past(
    response: Response,
    # P2-8（第九轮审查）：原先无上下界——`limit=-1` 直落 MySQL `.limit(-1)` 报错（实测 500）；
    # `limit=10**9` 一次拉全量、`offset=-1` 翻出负数偏移。钉在 1..100（与 `UPCOMING_LIMIT=50`
    # 同量级），偏移上限 10000（往期总量远小于此）。照 `checkins` 的 `days` 先例。
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0, le=10000),
    auth: Any = Depends(get_visitor_ctx),
):
    """往期活动回顾（2026-09-20 C 批）——**按时间已过取数**（见 service.list_past 的口径说明）。

    不需要 child_id：往期是**只读回顾**，不涉及报名资格/名额，也就没有 R-313 可见性矩阵的适用面
    （会员专属的**往期**内容对退会家长同样可见——它不产生任何权益）。返回里**不含任何孩子信息**，
    只有活动本身的标题/封面/时间与参与人数聚合。批 311 起访客也可只读。
    """
    _parent, db, _payload = auth
    rows = PastActivityService(db).list_past(limit=limit, offset=offset)
    # P2-44：本页上限经响应头如实告知（与 `/activities` 同口径；无 total，语义是"可能还有更多"）
    stamp_list_meta(response, loaded=len(rows), limit=limit)
    return {"items": rows}


@router.get("/activities/{activity_id}/detail-image")
def activity_detail_image(
    activity_id: int,
    name: str = "",
    token: str = "",
    ticket: str = "",
    authorization: str | None = Header(None, alias="Authorization"),
    db: Session = Depends(get_db),
):
    """活动图文配图（2026-09-20）：家长端取图。

    校验全部交给 `detail_blocks.resolve_image_file`（与**管理端预览端点同一套**）：
    只接受 basename + 文件名前缀必须等于活动 id + 目录服务端写死 → 路径穿越与越权同时封死。
    """
    import os

    from fastapi.responses import FileResponse

    from backend.common.file_utils import IMAGE_MEDIA_TYPES
    from backend.domain.activity import detail_blocks

    effective_token = token or (authorization or "").replace("Bearer ", "").strip()
    visitor_from_media_auth(db, token=effective_token, ticket=ticket)
    full = detail_blocks.resolve_image_file(activity_id, name)
    ext = os.path.splitext(full)[1].lower()
    return FileResponse(full, media_type=IMAGE_MEDIA_TYPES.get(ext, "image/jpeg"))


@router.get("/activities/carousel")
def activity_carousel():
    """T45（FEAT-082）：首页轮播位（有封面+PUBLISHED+未开始，≤5 条；公开端点——
    活动信息家长可见，无需 child 上下文）。"""
    from backend.database import get_session

    with get_session() as db:
        return {"items": AdminActivityService(db).carousel()}


@router.get("/activities/{activity_id}/cover")
def activity_cover(
    activity_id: int,
    token: str = "",
    ticket: str = "",
    authorization: str | None = Header(None, alias="Authorization"),
    db: Session = Depends(get_db),
):
    """T45：活动封面（query token 双通道——照书目 covers 先例；封面公开给家长端）。"""
    import os

    from fastapi.responses import FileResponse

    from backend.config import get_settings

    # 优先 query 短票/令牌，其次 Authorization 头（照书目 covers 端点同款鉴权）
    effective_token = token or (authorization or "").replace("Bearer ", "").strip()
    visitor_from_media_auth(db, token=effective_token, ticket=ticket)
    rel = AdminActivityService(db).get_cover_path(activity_id)
    if not rel:
        from backend.common.exceptions import NotFoundError

        raise NotFoundError("封面不存在")
    root = os.path.abspath(get_settings().UPLOADS_DIR)
    full = os.path.abspath(os.path.join(root, rel))
    if not is_within(root, full) or not os.path.isfile(full):
        from backend.common.exceptions import NotFoundError

        raise NotFoundError("封面文件不存在")
    return FileResponse(full, media_type="image/jpeg")


@router.get("/activities/{activity_id}")
def activity_detail(
    activity_id: int, child_id: int | None = None, auth: Any = Depends(get_visitor_ctx)
):
    parent, db, _payload = auth
    if parent is None:
        return ActivityService(db).detail(activity_id, None)
    if child_id is None:
        raise ValidationError("缺少 child_id")
    child = child_of_parent(db, parent.id, child_id)
    return ActivityService(db).detail(activity_id, child)


class EnrollRequest(BaseSchema):
    child_id: int


class VisitorEnrollRequest(BaseSchema):
    phone_code: str = ""


@router.post(
    "/activities/{activity_id}/visitor-enroll",
    response_model=ActivityVisitorEnrollResponse,
    dependencies=[Depends(rate_limit(10, 60))],
)
def visitor_enroll(
    activity_id: int,
    body: VisitorEnrollRequest,
    auth: Any = Depends(get_visitor_ctx),
):
    """访客活动报名（批 317）：仅 99 元亲子活动；微信手机号授权码换手机号，只登记不建账号/订单。"""
    parent, db, _payload = auth
    if parent is not None:
        raise ForbiddenError("请使用访客体验模式登记，或登录后按孩子报名")
    if not (body.phone_code or "").strip():
        raise ValidationError("请先授权微信手机号完成报名")
    return ActivityVisitorService(db).public_signup(activity_id, body.phone_code)


class EnrollmentActionRequest(BaseSchema):
    child_id: int


@router.post("/activities/{activity_id}/enroll")
def enroll(activity_id: int, body: EnrollRequest, auth: Any = Depends(get_current_parent)):
    parent, db = auth
    child = child_of_parent(db, parent.id, body.child_id)
    return ActivityService(db).enroll(child, activity_id)


@router.get("/enrollments")
def my_enrollments(child_id: int, auth: Any = Depends(get_current_parent)):
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)
    return ActivityService(db).my_enrollments(child)


@router.post("/enrollments/{enrollment_id}/cancel")
def cancel_enrollment(
    enrollment_id: int, body: EnrollmentActionRequest, auth: Any = Depends(get_current_parent)
):
    parent, db = auth
    child = child_of_parent(db, parent.id, body.child_id)
    return ActivityService(db).cancel(child, enrollment_id)


@router.post("/enrollments/{enrollment_id}/refund-apply")
def apply_refund(
    enrollment_id: int, body: EnrollmentActionRequest, auth: Any = Depends(get_current_parent)
):
    parent, db = auth
    child = child_of_parent(db, parent.id, body.child_id)
    return ActivityService(db).apply_refund(child, enrollment_id)
