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

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.common.exceptions import ValidationError
from backend.domain.identity.models import Child, Parent
from backend.domain.reading.models import PlaybackTrace
from backend.domain.reading.schemas import PlayTraceBatchRequest

MAX_DETAIL_CHARS = 4000


def compact_detail(detail: dict) -> str:
    """序列化事件明细；超长时截断并保持合法 JSON（排障脚本可直接 parse）。

    截断必须按**最终序列化长度**收敛：二次 json.dumps 会把引号/反斜杠/控制字符
    转义放大，固定切 3904 字符并不能保证结果 ≤ 4000（批 326 外部审查 P1-1）。
    """
    raw = json.dumps(detail, ensure_ascii=False, separators=(",", ":"))
    if len(raw) <= MAX_DETAIL_CHARS:
        return raw

    def wrap(text: str) -> str:
        return json.dumps(
            {"_truncated": True, "text": text},
            ensure_ascii=False,
            separators=(",", ":"),
        )

    lo, hi = 0, len(raw)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(wrap(raw[:mid])) <= MAX_DETAIL_CHARS:
            lo = mid
        else:
            hi = mid - 1
    return wrap(raw[:lo])


class PlaybackTraceService:
    def __init__(self, db: Session):
        self.db = db

    def _existing_seqs(self, parent_id: int, session_id: str, seqs: list[int]) -> set[int]:
        if not seqs:
            return set()
        # 不按 is_deleted 过滤：唯一键 (parent_id, session_id, seq) 覆盖软删行，
        # 软删行仍会触发冲突，按已存在计入 duplicates 才能保持幂等。
        return {
            row[0]
            for row in self.db.query(PlaybackTrace.seq)
            .filter(
                PlaybackTrace.parent_id == parent_id,
                PlaybackTrace.session_id == session_id,
                PlaybackTrace.seq.in_(seqs),
            )
            .all()
        }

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
        existing = self._existing_seqs(parent.id, body.session_id, seqs)
        seen = set(existing)
        duplicates = 0
        pending: list[tuple] = []
        now = datetime.now()
        platform = (body.platform or "")[:16]
        for ev in body.events:
            if ev.seq in seen:
                duplicates += 1
                continue
            seen.add(ev.seq)
            pending.append((ev, compact_detail(ev.detail)))

        # 并发同批重发可能都通过前置 SELECT；由唯一索引兜底，冲突后回滚重查，
        # 只补插仍缺失的 seq（最多重试 5 轮），避免把可预期重复变成 500。
        accepted = 0
        for _ in range(5):
            if not pending:
                break
            rows = [
                PlaybackTrace(
                    parent_id=parent.id,
                    child_id=body.child_id,
                    book_id=body.book_id,
                    session_id=body.session_id,
                    seq=ev.seq,
                    client_ts=ev.ts,
                    tag=ev.tag,
                    detail=detail_str,
                    platform=platform,
                    received_at=now,
                )
                for ev, detail_str in pending
            ]
            self.db.add_all(rows)
            try:
                self.db.commit()
                accepted += len(rows)
                pending = []
                break
            except IntegrityError:
                self.db.rollback()
                existing_now = self._existing_seqs(
                    parent.id, body.session_id, [ev.seq for ev, _ in pending]
                )
                remaining = []
                for ev, detail_str in pending:
                    if ev.seq in existing_now:
                        duplicates += 1
                    else:
                        remaining.append((ev, detail_str))
                pending = remaining
        if pending:
            # 极端并发下仍冲突：保持静默可重试语义，不把数据库异常抛成 500。
            duplicates += len(pending)
        return {"accepted": accepted, "duplicates": duplicates}

    def query(
        self,
        *,
        session_id: str | None = None,
        book_id: int | None = None,
        child_id: int | None = None,
        parent_id: int | None = None,
        tag: str | None = None,
        limit: int | None = None,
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
            effective = 5000 if limit is None else min(limit, 5000)
        else:
            q = q.order_by(PlaybackTrace.id.desc())
            effective = 300 if limit is None else min(limit, 5000)
        return q.limit(effective).all()
