# backend/domain/catalog/onboarding.py — 上架完整性五项检查（批 275 从 service 抽出）
"""为什么单独成模块：`catalog/service.py` 已贴 800 行红线，而本批要给书目列表加
"删除时间区间"筛选（`deleted_at`）——先按职责把"上架五检"搬出来，再动列表。

口径（D1；2026-12-22 批 305 音频硬约束）：
- 五项 = 封面 / 音频 / AR / 词数≥1 / 启用测验题≥5；
- `book_onboarding_check=false`（配置中心）只放行其余四项（演示/特殊场景）；
  **音频不可绕过**——开关关闭时仍拦「未传音频」（甲方：不带音频的上不了架）；
- 详情接口的 `missing` 只在下架态计算，上架态恒空。
"""

from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError
from backend.domain.catalog.models import Book, QuizQuestion


def missing_from_active(book: Book, active_count: int) -> list[str]:
    """五检口径的唯一纯函数（批 312：批量上架一次查完启用题数后复用）。"""
    missing: list[str] = []
    if not book.cover_path:
        missing.append("未传封面")
    if not book.audio_path:
        missing.append("未传音频")
    if not book.ar_level and book.ar_min is None:
        # 2026-12-04（N3）：新书只填 ar_min/ar_max、不填 ar_level——判定要与"待配置"同一口径，
        # 否则录完档位的书仍挂着「未配置 AR 值」的上架拦路牌。
        missing.append("未配置 AR 值")
    if not book.word_count or book.word_count < 1:
        missing.append("词数无效（需≥1）")
    if active_count < 5:
        missing.append(f"未满 5 道测验题（当前 {active_count} 道）")
    return missing


def onboarding_missing(db: Session, book: Book) -> list[str]:
    """返回缺失清单（中文），空列表 = 可上架。"""
    active = (
        db.query(func.count(QuizQuestion.id))
        .filter(
            QuizQuestion.book_id == book.id,
            QuizQuestion.is_deleted == 0,
            QuizQuestion.is_active == 1,
        )
        .scalar()
    )
    return missing_from_active(book, int(active or 0))


def assert_can_onboard(db: Session, book: Book) -> None:
    """上架前缀校验。

    批 305（2026-12-22 甲方）：`book_onboarding_check=false` 只放行其余四项；
    **未传音频任何时候都不能上架**（不允许关开关绕过）。
    """
    from backend.common.config_service import ConfigService

    if ConfigService(db).get_value("book_onboarding_check", "true").lower() != "true":
        if not book.audio_path:
            raise ConflictError(f"无法上架：《{book.title}》未传音频")
        return
    missing = onboarding_missing(db, book)
    if missing:
        raise ConflictError(f"无法上架：《{book.title}》{'、'.join(missing)}")
