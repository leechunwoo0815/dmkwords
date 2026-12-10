# backend/domain/identity/router_archive.py — 孩子归档/恢复（批 274）
"""从 `identity/router.py` 独立出来：该文件已 795 行（800 红线），新增两个端点会撞线。

路径不变（仍挂在 `/api/admin` 前缀下），前端无感。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy.orm import Session

from backend.common.base_schema import BaseSchema
from backend.database import get_db
from backend.domain.identity.child_archive import set_archived
from backend.domain.identity.schemas import ChildResponse
from backend.middleware.admin_rbac import require_perm

router = APIRouter(tags=["identity"])


class ArchiveRequest(BaseSchema):
    """归档/恢复的原因（必填——与删除、退款等破坏性/收纳动作同一留痕口径）。"""

    reason: str = Field(..., min_length=1, max_length=200, description="原因（必填，进审计）")


@router.post("/members/children/{child_id}/archive", response_model=ChildResponse)
def archive_child(
    child_id: int,
    body: ArchiveRequest,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """归档孩子档案（管理端默认列表隐藏；不删数据、不影响家长端）。"""
    return ChildResponse.model_validate(set_archived(db, admin, child_id, True, body.reason))


@router.post("/members/children/{child_id}/unarchive", response_model=ChildResponse)
def unarchive_child(
    child_id: int,
    body: ArchiveRequest,
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """恢复归档（回到默认列表）。"""
    return ChildResponse.model_validate(set_archived(db, admin, child_id, False, body.reason))
