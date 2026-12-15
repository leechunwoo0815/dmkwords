# backend/domain/admin/saved_view_schemas.py — 我的筛选视图契约（批 279）
# 为什么单独成文件：`admin/schemas.py` 已 800 行红线，新增三张模型必须分文件。
from __future__ import annotations

from pydantic import Field

from backend.common.base_schema import BaseSchema


class SavedViewResponse(BaseSchema):
    """我的筛选视图（批 279）。params 为筛选参数原文，前端填回控件后重新取数。"""

    id: int
    page_key: str
    name: str
    params: dict = {}
    is_default: bool = False


class SavedViewCreateRequest(BaseSchema):
    page_key: str = Field(..., min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=32)
    params: dict = Field(default_factory=dict)
    is_default: bool = False


class SavedViewUpdateRequest(BaseSchema):
    name: str | None = Field(None, min_length=1, max_length=32)
    params: dict | None = None
    is_default: bool | None = None


class SavedViewDeleteResponse(BaseSchema):
    """删除筛选视图的回执（不用 catalog 的 MessageResponse，避免 admin 反向依赖业务域）。"""

    id: int
    deleted: bool = True
