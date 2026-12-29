# backend/domain/reading/playback_trace_service.py — 播放诊断轨迹落库/查询（批 325）
"""播放页逐事件诊断轨迹：客户端批量上报 → 落库；管理端/脚本按会话还原时序。

设计口径：
- `parent_id` 只取鉴权 token 的家长，不信任请求体；带 `child_id` 时校验归属（P0-F1）。
- `(parent_id, session_id, seq)` 唯一：客户端超时重发/重复批次幂等跳过。
- `detail` 存 JSON 字符串；超过 4000 字符包一层 `{_truncated:true,text:...}` 仍是合法 JSON。
- 保留期 14 天由 `scripts/purge_soft_deleted.py` 清理（仅排障用，不参与业务判定）。
"""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy.orm import Session

from backend.common.exceptions import ValidationError
from backend.domain.identity.models import Child, Parent
from backend.domain.reading.models import PlaybackTrace
from backend.domain.reading.schemas import PlayTraceBatchRequest

MAX_DETAIL_CHARS = 4000


def compact_detail(detail: dict) -> str:
    """序列化事件明细；超长时截断并保持合法 JSON（排障脚本可直接 parse）。"""
    raw = json.dumps(detail, ensure_ascii=False, separators=(",", ":"))
    if len(raw) <= MAX_DETAIL_CHARS:
        return raw
    keep = max(0, MAX_DETAIL_CHARS - 96)
    return json.dumps(
        {"_truncated": True, "text": raw[:keep]},
        ensure_ascii=False,
        separators=(",", ":"),
    )


class PlaybackTraceService:
    def __init__(self, db: Session):
        self.db = db

    def report_batch(self, parent: Parent, body: PlayTraceBatchRequest) -> dict:
        if body.child_id is not None:
            child = (
                self.db.query(Child)
                .filter(
                    Child.id == body.child_id,
                    Child.parent_id == parent.id,
                    Child.is_deleted == 0,
                )
                .first()
            )
            if not child:
                raise ValidationError("孩子不存在")

        seqs = [ev.seq for ev in body.events]
        existing = {
            row[0]
            for row in self.db.query(PlaybackTrace.seq)
            .filter(
                PlaybackTrace.parent_id == parent.id,
                PlaybackTrace.session_id == body.session_id,
                PlaybackTrace.is_deleted == 0,
                PlaybackTrace.seq.in_(seqs),
            )
            .all()
        }
        seen = set(existing)
        duplicates = 0
        now = datetime.now()
        rows: list[PlaybackTrace] = []
        for ev in body.events:
            if ev.seq in seen:
                duplicates += 1
                continue
            seen.add(ev.seq)
            rows.append(
                PlaybackTrace(
                    parent_id=parent.id,
                    child_id=body.child_id,
                    book_id=body.book_id,
                    session_id=body.session_id,
                    seq=ev.seq,
                    client_ts=ev.ts,
                    tag=ev.tag,
                    detail=compact_detail(ev.detail),
                    platform=(body.platform or "")[:16],
                    received_at=now,
                )
            )
        if rows:
            self.db.add_all(rows)
            self.db.commit()
        return {"accepted": len(rows), "duplicates": duplicates}

    def query(
        self,
        *,
        session_id: str | None = None,
        book_id: int | None = None,
        child_id: int | None = None,
        parent_id: int | None = None,
        tag: str | None = None,
        limit: int = 300,
    ) -> list[PlaybackTrace]:
        q = self.db.query(PlaybackTrace).filter(PlaybackTrace.is_deleted == 0)
        if session_id:
            q = q.filter(PlaybackTrace.session_id == session_id)
        if book_id is not None:
            q = q.filter(PlaybackTrace.book_id == book_id)
        if child_id is not None:
            q = q.filter(PlaybackTrace.child_id == child_id)
        if parent_id is not None:
            q = q.filter(PlaybackTrace.parent_id == parent_id)
        if tag:
            q = q.filter(PlaybackTrace.tag == tag)
        if session_id:
            q = q.order_by(PlaybackTrace.client_ts.asc(), PlaybackTrace.seq.asc())
        else:
            q = q.order_by(PlaybackTrace.id.desc())
        return q.limit(limit).all()
