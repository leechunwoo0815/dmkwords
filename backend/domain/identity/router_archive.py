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


@router.get("/members/children/incomplete/export")
def export_incomplete_children(
    admin: Any = Depends(require_perm("member.manage")),
    db: Session = Depends(get_db),
):
    """批 278：导出「资料缺失」名单（生日或性别未填，不含已归档）。

    页脚四行 + 审计 `child.export_incomplete`；筛选口径与列表同一实现（`children_query`）。
    """
    from fastapi.responses import StreamingResponse

    from backend.domain.catalog.audit_events import record_export
    from backend.domain.identity.member_export import export_incomplete_profiles

    content, _total = export_incomplete_profiles(db, admin.display_name or admin.username)
    record_export(db, admin, "child.export_incomplete", "child", content)
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="children-incomplete.xlsx"'},
    )
