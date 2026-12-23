# backend/domain/activity/series_router.py — 管理端常驻活动 API（/api/admin，批 308）
"""常驻活动规则维护：列表 / 新建 / 编辑 / 暂停 / 恢复 / 封面上传与预览。

场次仍走 `/api/admin/activities`（可用 `series_id` 筛选）与现有报名/签到/退款链。
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from sqlalchemy.orm import Session

from backend.common.exceptions import NotFoundError
from backend.common.list_meta import LIST_META_RESPONSES, stamp_list_meta
from backend.common.media_paths import is_within
from backend.database import get_db
from backend.domain.activity.series_schemas import (
    ActivitySeriesCoverUploadResponse,
    ActivitySeriesCreateRequest,
    ActivitySeriesItemResponse,
    ActivitySeriesMutationResponse,
    ActivitySeriesUpdateRequest,
)
from backend.domain.activity.series_service import ActivitySeriesService
from backend.middleware.admin_rbac import require_perm

router = APIRouter(tags=["activity-series-admin"])

SERIES_LIST_LIMIT = 200


@router.get(
    "/activity-series",
    response_model=list[ActivitySeriesItemResponse],
    response_model_exclude_unset=True,
    responses=LIST_META_RESPONSES,
)
def list_activity_series(
    response: Response,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    rows = ActivitySeriesService(db).list_series()
    stamp_list_meta(response, loaded=len(rows), limit=SERIES_LIST_LIMIT)
    return rows


@router.post("/activity-series", response_model=ActivitySeriesMutationResponse)
def create_activity_series(
    body: ActivitySeriesCreateRequest,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    return ActivitySeriesService(db).create(admin, body)


@router.put("/activity-series/{series_id}", response_model=ActivitySeriesMutationResponse)
def update_activity_series(
    series_id: int,
    body: ActivitySeriesUpdateRequest,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    return ActivitySeriesService(db).update(admin, series_id, body)


@router.post("/activity-series/{series_id}/pause", response_model=ActivitySeriesMutationResponse)
def pause_activity_series(
    series_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    return ActivitySeriesService(db).pause(admin, series_id)


@router.post("/activity-series/{series_id}/resume", response_model=ActivitySeriesMutationResponse)
def resume_activity_series(
    series_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    return ActivitySeriesService(db).resume(admin, series_id)


@router.post("/activity-series/{series_id}/cover", response_model=ActivitySeriesCoverUploadResponse)
def upload_activity_series_cover(
    series_id: int,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
    file: UploadFile = File(...),
):
    from backend.common.file_storage import ensure_upload_within_limit, read_image_policy

    ensure_upload_within_limit(file, read_image_policy(db, "activity_cover"))
    data = file.file.read()
    s = ActivitySeriesService(db).upload_cover(admin, series_id, data, file.filename or "")
    return {"id": s.id, "cover_path": s.cover_path}


@router.get("/activity-series/{series_id}/cover-media")
def activity_series_cover_media(
    series_id: int,
    request: Request,
    token: str = "",
    ticket: str = "",
    db: Session = Depends(get_db),
):
    """常驻活动封面预览（管理端 <img> 用；体内 authorize_media，登记在鉴权白名单）。"""
    from fastapi.responses import FileResponse

    from backend.config import get_settings
    from backend.domain.catalog.media_auth import authorize_media

    authorize_media(request, token, db, ticket)
    rel = ActivitySeriesService(db).get_cover_path(series_id)
    if not rel:
        raise NotFoundError("封面不存在")
    root = get_settings().UPLOADS_DIR
    full = os.path.abspath(os.path.join(root, rel))
    if not is_within(root, full) or not os.path.isfile(full):
        raise NotFoundError("封面文件不存在")
    return FileResponse(full, media_type="image/jpeg")
