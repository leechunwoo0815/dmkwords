# backend/domain/reading/records_api.py — 逐书阅读记录（小程序「我的 → 阅读记录」，2026-12-07）
"""为什么单开一个模块：这是**跨四个域的只读聚合**（阅读进度/词数/测验/积分），
不是业务写入。放在 reading 域但要避免把 growth 的 ORM 细节塞进 router（架构关 Router 零 ORM）。

口径（与家长"读了多少"的直觉对齐）：
- **进度%**：`coverage_seconds / total_seconds`；`finished=1` 一律显示 100%
  （甲方 2026-12-07：听完就是 100%，不再出现 97.x% 的"读完但没满"）。
- **有效词数**：`words_ledgers` 该书一行（终身唯一），没有则为 0。
- **积分**：只统计**该书相关**的测验积分（`quiz_first_pass` / `quiz_full_marks`，
  `related_id=book_id`）；词数兑换进的是全局零头池，无法归属单书，故不计入。
- **测验**：展示是否有通过、最好成绩、attempts 次数、最近一次提交时间。
- 排序：最近阅读时间倒序；没有上报时间的按 id 倒序兜底（稳定分页）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.file_utils import book_cover_url
from backend.domain.catalog.models import Book
from backend.domain.growth.models import PointLedger, QuizAttempt, WordsLedger
from backend.domain.reading.models import ReadingProgress

#: 计入"该书积分"的 reason_type（词数兑换不归书）
QUIZ_POINT_REASONS = ("quiz_first_pass", "quiz_full_marks")

MAX_PAGE_SIZE = 50


def _dt(value: Any) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def list_records(db: Session, child_id: int, page: int = 1, page_size: int = 20) -> list[dict]:
    """分页返回孩子的逐书阅读记录（最近读的在前）。"""
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 20), MAX_PAGE_SIZE))
    base = db.query(ReadingProgress).filter(
        ReadingProgress.child_id == child_id, ReadingProgress.is_deleted == 0
    )
    rows = (
        base.order_by(ReadingProgress.last_report_at.desc(), ReadingProgress.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    if not rows:
        return []
    book_ids = [r.book_id for r in rows]

    books = {b.id: b for b in db.query(Book).filter(Book.id.in_(book_ids)).all()}
    words = dict(
        db.query(WordsLedger.book_id, WordsLedger.word_count)
        .filter(
            WordsLedger.child_id == child_id,
            WordsLedger.book_id.in_(book_ids),
            WordsLedger.is_deleted == 0,
        )
        .all()
    )
    points = dict(
        db.query(PointLedger.related_id, func.coalesce(func.sum(PointLedger.points), 0))
        .filter(
            PointLedger.child_id == child_id,
            PointLedger.reason_type.in_(QUIZ_POINT_REASONS),
            PointLedger.related_id.in_(book_ids),
            PointLedger.is_deleted == 0,
        )
        .group_by(PointLedger.related_id)
        .all()
    )

    # 测验：按提交时间倒序取全量后分组（单页 ≤50 本书 × 最多 3 次，量很小；禁 N+1）
    quiz: dict[int, dict] = {}
    attempts = (
        db.query(QuizAttempt)
        .filter(
            QuizAttempt.child_id == child_id,
            QuizAttempt.book_id.in_(book_ids),
            QuizAttempt.is_deleted == 0,
        )
        .order_by(QuizAttempt.submitted_at.desc(), QuizAttempt.id.desc())
        .all()
    )
    for a in attempts:
        agg = quiz.setdefault(
            a.book_id,
            {
                "attempts": 0,
                "passed": False,
                "best_score": 0,
                "total_questions": int(a.total_questions or 0),
                "last_score": a.score,
                "last_at": _dt(a.submitted_at),
            },
        )
        agg["attempts"] += 1
        agg["passed"] = agg["passed"] or bool(a.passed)
        score = int(a.score or 0)
        if score > agg["best_score"]:
            # 最好成绩与它那次的题数必须同一条：题库被改过（5 题→3 题）时，
            # 拿旧的最好分 4 配最新题数 3 会显示成不可能的 "4/3"。
            agg["best_score"] = score
            agg["total_questions"] = int(a.total_questions or 0)

    items: list[dict] = []
    for p in rows:
        book = books.get(p.book_id)
        total = int(p.total_seconds or 0)
        covered = int(p.coverage_seconds or 0)
        finished = bool(p.finished)
        if finished:
            percent = 100
        elif total > 0:
            percent = min(100, int(round(covered * 100 / total)))
        else:
            percent = 0
        q = quiz.get(p.book_id)
        items.append(
            {
                "book_id": p.book_id,
                # 书被软删也要能显示历史记录（记录是事实），标题兜底
                "title": book.title if book else f"#{p.book_id}",
                "cover_url": book_cover_url(book.id, book.cover_path) if book else None,
                "book_status": int(book.status) if book else 0,
                "has_audio": bool(book and book.audio_path),
                "last_read_at": _dt(p.last_report_at or p.update_time),
                "progress_percent": percent,
                "finished": finished,
                "finished_at": _dt(p.finished_at),
                "last_position": int(p.last_position or 0),
                "audio_duration": total,
                "reading_minutes": int(p.reading_minutes or 0),
                "words": int(words.get(p.book_id) or 0),
                "points": int(points.get(p.book_id) or 0),
                "quiz": q,
            }
        )
    return items
