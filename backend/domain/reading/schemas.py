"""reading 域 schemas（播放诊断轨迹，批 325）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field

from backend.common.base_schema import BaseSchema


class PlayTraceEvent(BaseSchema):
    """播放页单条诊断事件（客户端时间戳 + 单调序号）。"""

    seq: int = Field(..., ge=1, description="会话内序号，从 1 递增")
    ts: int = Field(..., ge=0, description="客户端毫秒时间戳")
    tag: str = Field(..., min_length=1, max_length=64, description="事件名")
    detail: dict[str, Any] = Field(default_factory=dict, description="事件明细")


class PlayTraceBatchRequest(BaseSchema):
    """批量上报（单次最多 50 条；超限由客户端分片）。"""

    session_id: str = Field(..., min_length=8, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    book_id: int | None = Field(None, ge=1)
    child_id: int | None = Field(None, ge=1)
    platform: str | None = Field(None, max_length=16)
    events: list[PlayTraceEvent] = Field(..., min_length=1, max_length=50)


class PlayTraceAckResponse(BaseSchema):
    accepted: int
    duplicates: int = 0


class PlaybackTraceResponse(BaseSchema):
    id: int
    parent_id: int
    child_id: int | None = None
    book_id: int | None = None
    session_id: str
    seq: int
    client_ts: int
    tag: str
    detail: str
    platform: str = ""
    received_at: datetime
