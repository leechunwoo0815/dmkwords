# backend/domain/growth/quiz_replay.py — Quiz 提交幂等重放（P1-04，批 268）
"""同一 `client_request_id` 的重复提交必须返回**同一次**结果，而不是再耗一次机会。

口径（与 `QuizService.submit` 首次响应同源）：
- 分数/题量/及格来自既有 attempt 行；对错清单来自该行快照（改题不影响历史）；
- `best_score`/`best_percent`/`points_added` 按**当前库状态**计算（首次通过已入账，重放不再声明）；
- `just_passed=false`、`words_added=0`、`level_up=false`、`new_milestones=[]`——
  首次效果已经在第一次提交发生，重放不重复发分/通知；
- `attempts_used` = 当前有效 attempt 数（含本次那一条），`attempts_left` 不为负。

单独成模块：`growth/service.py` 已 789 行（800 红线）。
"""

from __future__ import annotations

import json

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.config_service import ConfigService
from backend.domain.growth import quiz_queries
from backend.domain.growth.models import QuizAttempt

#: 重放响应里不重复声明的"一次性效果"字段
_EMPTY_EFFECTS = {
    "just_passed": False,
    "words_added": 0,
    "points_detail": [],
    "level_up": False,
    "new_milestones": [],
}


def find_attempt(
    db: Session, child_id: int, book_id: int, client_request_id: str
) -> QuizAttempt | None:
    """批 293（P3-06）：幂等查找必须带 book_id——换一本书复用同一 key 不是同一次提交。"""
    return (
        db.query(QuizAttempt)
        .filter(
            QuizAttempt.child_id == child_id,
            QuizAttempt.book_id == book_id,
            QuizAttempt.client_request_id == client_request_id,
            QuizAttempt.is_deleted == 0,
        )
        .first()
    )


def replay_result(db: Session, child_id: int, book_id: int, attempt: QuizAttempt) -> dict:
    """按既有 attempt 重建提交响应（不再写库）。"""
    snapshot = json.loads(attempt.snapshot or "[]")
    max_attempts = int(ConfigService(db).get_value("quiz_max_attempts"))
    used = (
        db.query(func.count(QuizAttempt.id))
        .filter(
            QuizAttempt.child_id == child_id,
            QuizAttempt.book_id == book_id,
            QuizAttempt.is_deleted == 0,
        )
        .scalar()
        or 0
    )
    best_attempt = quiz_queries.best_attempt(db, child_id, book_id)
    best_percent = (
        round(best_attempt.score * 100 / best_attempt.total_questions)
        if best_attempt and best_attempt.total_questions
        else 0
    )
    return {
        "score": attempt.score,
        "total": attempt.total_questions,
        "passed": bool(attempt.passed),
        "best_score": max(attempt.score, quiz_queries.best_score(db, child_id, book_id)),
        "attempts_left": max(0, max_attempts - used),
        "wrong": [s for s in snapshot if not s.get("correct")],
        **_EMPTY_EFFECTS,
        "best_percent": best_percent,
        "attempts_used": int(used),
        "points_added": quiz_queries.points_added_for_book(db, child_id, book_id),
    }
