# backend/domain/activity/series_schemas.py — 常驻活动规则（批 308）请求/响应契约
"""常驻活动（ActivitySeries）的 API 契约。

场次生成与资格校验分别在 `series_service.py` / `series_eligibility.py`；
本文件只放 Pydantic 形状，保持 `schemas.py` 行数可控。
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from pydantic import Field, field_validator

from backend.common.base_schema import BaseSchema

ENROLL_RULES = ("standard", "non_member_once")


class ActivitySeriesCreateRequest(BaseSchema):
    title: str = Field(..., min_length=1, max_length=120)
    activity_type: str = Field("parent_child")
    #: 1=周一 … 7=周日（与 `date.isoweekday()` 同口径）
    weekday: int = Field(..., ge=1, le=7)
    start_time: time
    duration_minutes: int = Field(90, ge=15, le=480)
    first_date: date
    end_date: date | None = None
    location: str = Field("", max_length=200)
    max_quota: int = Field(12, gt=0, le=1000)
    fee: Decimal = Field(Decimal("99"), ge=0, max_digits=10, decimal_places=2)
    enroll_rule: str = Field("non_member_once")
    member_only: bool = False
    enroll_deadline_hours_before: int = Field(0, ge=0, le=720)
    description: str | None = Field(None, max_length=2000)

    @field_validator("start_time", mode="after")
    @classmethod
    def _strip_time_tz(cls, v: time) -> time:
        if v.tzinfo is not None:
            return v.replace(tzinfo=None)
        return v


class ActivitySeriesUpdateRequest(BaseSchema):
    """全部字段可选；`model_dump(exclude_unset=True)` 只带出调用方显式提交的键。"""

    title: str | None = Field(None, min_length=1, max_length=120)
    activity_type: str | None = None
    weekday: int | None = Field(None, ge=1, le=7)
    start_time: time | None = None
    duration_minutes: int | None = Field(None, ge=15, le=480)
    first_date: date | None = None
    end_date: date | None = None
    location: str | None = Field(None, max_length=200)
    max_quota: int | None = Field(None, gt=0, le=1000)
    fee: Decimal | None = Field(None, ge=0, max_digits=10, decimal_places=2)
    enroll_rule: str | None = None
    member_only: bool | None = None
    enroll_deadline_hours_before: int | None = Field(None, ge=0, le=720)
    description: str | None = Field(None, max_length=2000)

    @field_validator("start_time", mode="after")
    @classmethod
    def _strip_time_tz(cls, v: time | None) -> time | None:
        if v is not None and v.tzinfo is not None:
            return v.replace(tzinfo=None)
        return v


class ActivitySeriesItemResponse(BaseSchema):
    id: int
    title: str
    activity_type: str
    weekday: int
    weekday_label: str
    start_time: str
    duration_minutes: int
    first_date: str
    end_date: str | None
    location: str
    max_quota: int
    fee: str
    fee_display: str
    enroll_rule: str
    enroll_rule_label: str
    member_only: bool
    enroll_deadline_hours_before: int
    description: str | None
    cover_path: str | None
    status: str
    weekly_text: str
    future_sessions: int
    created_at: str | None


class ActivitySeriesMutationResponse(BaseSchema):
    """新建/编辑/暂停/恢复回执：规则现状 + 本次场次同步结果。"""

    series: ActivitySeriesItemResponse
    generated: int = 0
    updated: int = 0
    cancelled: int = 0
    protected: int = 0


class ActivitySeriesCoverUploadResponse(BaseSchema):
    id: int
    cover_path: str | None
