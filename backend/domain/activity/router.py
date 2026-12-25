# backend/domain/activity/router.py — 管理端活动 API（/api/admin）
from __future__ import annotations

import os
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from pydantic import Field, field_validator
from sqlalchemy.orm import Session

from backend.common.base_schema import BaseSchema
from backend.common.exceptions import NotFoundError
from backend.common.list_meta import LIST_META_RESPONSES, stamp_list_meta
from backend.common.media_paths import is_within
from backend.database import get_db
from backend.domain.activity.admin_service import AdminActivityService
from backend.domain.activity.schemas import (
    ActivityAdminDetailResponse,
    ActivityAdminItemResponse,
    ActivityBriefResponse,
    ActivityCancelResponse,
    ActivityCoverUploadResponse,
    ActivityDeleteResponse,
    ActivityDetailBlocksRequest,
    ActivityDetailBlocksUpdateResponse,
    ActivityDetailImageUploadResponse,
    ActivityEnrollmentAdminItemResponse,
    ActivityRefundPendingItemResponse,
    ActivityRefundReviewResponse,
    ActivitySigninResponse,
    ActivityVisitorCancelResponse,
    ActivityVisitorEnrollmentAdminItemResponse,
    ActivityVisitorSigninResponse,
)
from backend.domain.activity.service import ActivityService
from backend.domain.activity.visitor_service import ActivityVisitorService
from backend.middleware.admin_rbac import require_perm, require_super_admin

router = APIRouter(tags=["activity-admin"])


class ActivityUpdateRequest(BaseSchema):
    """T45（FEAT-082·Q8 批复）：编辑白名单 9 字段——activity_type 禁改
    （BaseSchema extra=forbid：传入即 422 显式拒绝）。"""

    title: str | None = Field(None, min_length=1, max_length=120)
    start_at: datetime | None = None
    end_at: datetime | None = None
    location: str | None = Field(None, max_length=200)
    max_quota: int | None = Field(None, gt=0, le=1000)
    # 第十一轮 R11-08：列是 Numeric(10,2)，编辑入参原先只有 ge=0 → 越界 500 / 静默截断。
    # 与 ActivityCreateRequest 逐字对齐（同一列两个入口边界必须一致）。
    fee: Decimal | None = Field(None, ge=0, max_digits=10, decimal_places=2)
    description: str | None = Field(None, max_length=2000)
    member_only: bool | None = None
    enroll_deadline: datetime | None = None

    @field_validator("start_at", "end_at", "enroll_deadline", mode="after")
    @classmethod
    def _strip_tz(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is not None:
            return v.astimezone().replace(tzinfo=None)
        return v


class ActivityCreateRequest(BaseSchema):
    title: str = Field(..., min_length=1, max_length=120)
    activity_type: str = Field("book_club")
    start_at: datetime
    # 产品口径（docs/23 §二）：结束时间必填由管理端表单保证；API 未传时服务端按 start+3h
    # 兜底（历史调用方/脚本兼容），签到窗仍按 end_at 计算。
    end_at: datetime | None = None
    location: str = Field("", max_length=200)
    max_quota: int = Field(..., gt=0, le=1000)
    # B-8/T15：金额严禁 float（宪法红线），Decimal 落 Numeric(10,2)
    # 2026-10-12 审查 P2（T11）：列是 Numeric(10,2)，入参原先无上界 → 溢出 500（应为 422）
    fee: Decimal = Field(Decimal("0"), ge=0, max_digits=10, decimal_places=2)
    description: str | None = Field(None, max_length=2000)
    member_only: bool = True
    enroll_deadline: datetime | None = None

    @field_validator("start_at", "end_at", "enroll_deadline", mode="after")
    @classmethod
    def _strip_tz(cls, v: datetime | None) -> datetime | None:
        """T20a：前端 toISOString 发 aware 时间，服务端全 naive——统一剥时区
        （astimezone 转本地时区后剥 tzinfo；本地时区语义，docker-compose TZ=Asia/Shanghai）。"""
        if v is not None and v.tzinfo is not None:
            return v.astimezone().replace(tzinfo=None)
        return v


class SigninRequest(BaseSchema):
    ticket_code: str = Field(..., min_length=4, max_length=32)


class RefundReviewRequest(BaseSchema):
    approve: bool
    remark: str = Field("", max_length=200)


@router.get(
    "/activities",
    response_model=list[ActivityAdminItemResponse],
    response_model_exclude_unset=True,
    responses=LIST_META_RESPONSES,
)
def list_activities(
    response: Response,
    status: str | None = None,
    keyword: str | None = Query(None, max_length=50),
    activity_type: str | None = None,
    series_id: str | None = None,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """管理端活动列表（P2-44：硬上限经响应头如实告知；批 308 可按常驻规则筛选）。"""
    svc = ActivityService(db)
    rows = svc.list_admin(status, keyword, activity_type, series_id)
    stamp_list_meta(response, loaded=len(rows), limit=svc.ADMIN_LIST_LIMIT)
    return rows


@router.get(
    "/activities/{activity_id}",
    response_model=ActivityAdminDetailResponse,
    response_model_exclude_unset=True,
)
def get_activity_detail(
    activity_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """T45：活动详情（含报名统计）。"""
    return AdminActivityService(db).get_detail(activity_id)


@router.put("/activities/{activity_id}", response_model=ActivityBriefResponse)
def update_activity(
    activity_id: int,
    body: ActivityUpdateRequest,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """T45：活动编辑（仅 PUBLISHED 且未开始；Q7 名额下限/Q8 白名单）。"""
    a = AdminActivityService(db).update(admin, activity_id, body)
    return {"id": a.id, "title": a.title, "status": a.status}


@router.post("/activities/{activity_id}/cover", response_model=ActivityCoverUploadResponse)
def upload_activity_cover(
    activity_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
    file: UploadFile = File(...),
):
    """T45：封面上传（R-316 同款通道统一转 JPG；Router 零异常处理纪律）。"""
    from backend.common.file_storage import ensure_upload_within_limit, read_image_policy

    ensure_upload_within_limit(file, read_image_policy(db, "activity_cover"))
    data = file.file.read()
    a = AdminActivityService(db).upload_cover(admin, activity_id, data, file.filename or "")
    return {"id": a.id, "cover_path": a.cover_path}


@router.put(
    "/activities/{activity_id}/detail-blocks",
    response_model=ActivityDetailBlocksUpdateResponse,
    response_model_exclude_unset=True,
)
def update_activity_detail_blocks(
    activity_id: int,
    body: ActivityDetailBlocksRequest,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """图文详情编辑（FEAT-057 增补，2026-09-20 客户需求）。

    与 `PUT /activities/{id}` 分开成独立端点，因为守卫不同：图文是**纯展示字段**，
    活动开始后/结束后仍可编辑（活动前写招募图文、活动后补往期回顾）；而时间/名额/费用
    继续受"仅 PUBLISHED 且未开始"约束（**不在这里放宽**）。
    """
    svc = AdminActivityService(db)
    a = svc.update_detail_blocks(admin, activity_id, body.blocks)
    # 返回**原始块**（编辑器可写形态）：图片是相对路径，URL 由前端按 token 拼
    return {"id": a.id, "blocks": svc.raw_detail_blocks(a)}


@router.post(
    "/activities/{activity_id}/detail-images", response_model=ActivityDetailImageUploadResponse
)
def upload_activity_detail_image(
    activity_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
    file: UploadFile = File(...),
):
    """图文配图上传（活动配图口径：长边 ≤ image_activity_cover_max_edge，转 JPEG）。"""
    from backend.common.file_storage import ensure_upload_within_limit, read_image_policy

    ensure_upload_within_limit(file, read_image_policy(db, "activity_detail"))
    data = file.file.read()
    return AdminActivityService(db).upload_detail_image(
        admin, activity_id, data, file.filename or ""
    )


@router.get("/activities/{activity_id}/detail-image")
def activity_detail_image_admin(
    activity_id: int,
    request: Request,
    name: str = "",
    token: str = "",
    ticket: str = "",
    db: Session = Depends(get_db),
):
    """图文配图查看（**管理端编辑器预览**用；query token 双通道——照 cover-media 先例）。

    为什么必须单开一个：小程序那个端点走家长 token，管理端只有管理员 token；
    编辑器的 <img> 又不能带 Authorization 头，只能拼 query token（与封面同款链路）。
    路径校验复用 `detail_blocks.resolve_image_file`，两侧同一套规则。
    """
    from fastapi.responses import FileResponse

    from backend.common.file_utils import IMAGE_MEDIA_TYPES
    from backend.domain.activity import detail_blocks
    from backend.domain.catalog.media_auth import authorize_media

    authorize_media(request, token, db, ticket)
    full = detail_blocks.resolve_image_file(activity_id, name)
    ext = os.path.splitext(full)[1].lower()
    return FileResponse(full, media_type=IMAGE_MEDIA_TYPES.get(ext, "image/jpeg"))


@router.get("/activities/{activity_id}/cover-media")
def activity_cover_media(
    activity_id: int,
    request: Request,
    token: str = "",
    ticket: str = "",
    db: Session = Depends(get_db),
):
    """T45：封面查看（管理端 <img> 用；query token 双通道——照书目 cover-media 先例）。"""
    from fastapi.responses import FileResponse

    from backend.config import get_settings
    from backend.domain.catalog.media_auth import authorize_media

    authorize_media(request, token, db, ticket)
    rel = AdminActivityService(db).get_cover_path(activity_id)
    if not rel:
        raise NotFoundError("封面不存在")
    root = get_settings().UPLOADS_DIR
    full = os.path.abspath(os.path.join(root, rel))
    # P2-5（第七轮，2026-10-18）：原先**裸前缀** `full.startswith(abspath(root))`——同前缀兄弟目录
    # （`uploads-evil/x.jpg`）能骗过它；改用单一口径 `is_within`（`common/media_paths.py`，与 P2-27
    # 第六十九批在 growth/miniapp_router 的修法同源）。
    # 连带修：`NotFoundError` 原先是**函数内局部 import**（只在 rel 为空分支执行）→ 本分支一旦命中
    # 就是 `UnboundLocalError`（500 而非 404）——裸前缀放行时它从未暴露。已提为模块级 import。
    # P3（第九轮）：再补 `isfile`——库里登记了封面路径但**磁盘文件已丢**（清理/迁移遗漏）时，
    # FileResponse 发送阶段抛 RuntimeError → 500；应为 404（与小程序端 cover 端点同款双判）。
    if not is_within(root, full) or not os.path.isfile(full):
        raise NotFoundError("封面文件不存在")
    return FileResponse(full, media_type="image/jpeg")


@router.post("/activities", response_model=ActivityBriefResponse)
def create_activity(
    body: ActivityCreateRequest,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    a = ActivityService(db).create(admin, body)
    return {"id": a.id, "title": a.title, "status": a.status}


@router.post("/activities/{activity_id}/cancel", response_model=ActivityCancelResponse)
def cancel_activity(
    activity_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """取消整场活动（已付未签到批量转退款待审）。"""
    return ActivityService(db).cancel_activity(admin, activity_id)


@router.delete("/activities/{activity_id}", response_model=ActivityDeleteResponse)
def delete_activity(
    activity_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """批 313：删除活动（无报名记录才可删；软删并清理封面/图文配图）。"""
    return AdminActivityService(db).delete_activity(admin, activity_id)


@router.get(
    "/activities/{activity_id}/enrollments",
    response_model=list[ActivityEnrollmentAdminItemResponse],
)
def list_enrollments(
    activity_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    return ActivityService(db).list_enrollments(activity_id)


@router.get(
    "/activities/{activity_id}/visitor-enrollments",
    response_model=list[ActivityVisitorEnrollmentAdminItemResponse],
)
def list_visitor_enrollments(
    activity_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """批 317：活动访客报名清单（店员现场按手机号核对并点击签到）。"""
    return ActivityVisitorService(db).list_for_admin(activity_id)


@router.post(
    "/activities/{activity_id}/visitor-enrollments/{visitor_id}/signin",
    response_model=ActivityVisitorSigninResponse,
)
def visitor_signin(
    activity_id: int,
    visitor_id: int,
    admin: Any = Depends(require_perm("borrow.operate")),
    db: Session = Depends(get_db),
):
    """批 317：店员点击访客签到（沿用现有签到窗；写审计，手机号脱敏）。"""
    return ActivityVisitorService(db).signin(admin, activity_id, visitor_id)


@router.post(
    "/activities/{activity_id}/visitor-enrollments/{visitor_id}/cancel",
    response_model=ActivityVisitorCancelResponse,
)
def cancel_visitor_enrollment(
    activity_id: int,
    visitor_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """批 317：取消未签到的访客登记并释放名额。"""
    return ActivityVisitorService(db).cancel(admin, activity_id, visitor_id)


@router.post("/activity-signin", response_model=ActivitySigninResponse)
def signin(
    body: SigninRequest,
    admin: Any = Depends(
        require_perm("borrow.operate")
    ),  # T20b（Q1 裁 A）：签到=馆员现场操作（PRD §9.2 语义对齐；原 member.manage，staff 两权皆有，行为零变化）
    db: Session = Depends(get_db),
):
    """扫入场券签到（记录时间 + 操作人）。"""
    return ActivityService(db).signin(admin, body.ticket_code)


@router.get("/activity-refunds", response_model=list[ActivityRefundPendingItemResponse])
# S3（20260907）deprecated：T16 后活动退款走统一台账（refund-requests 链），
# 退款中心为唯一审核入口——本端点已无前端调用（死代码留契约兼容，勿新增调用）
def list_refund_pending(
    admin: Any = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """退款待审列表（活动）。"""
    return ActivityService(db).list_refund_pending()


@router.post(
    "/activity-refunds/{enrollment_id}/review", response_model=ActivityRefundReviewResponse
)
# S3 deprecated：同上——审核唯一入口=退款中心统一链（本端点委托 RefundService.review 语义不变，测试造数仍可用）
def review_refund(
    enrollment_id: int,
    body: RefundReviewRequest,
    admin: Any = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """退款逐单审核（仅超管）。"""
    return ActivityService(db).review_refund(admin, enrollment_id, body.approve, body.remark)
