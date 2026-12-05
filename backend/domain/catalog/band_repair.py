# backend/domain/catalog/band_repair.py — 跨档 AR 一键修正（Q6，2026-12-05）
"""外部审查 Q6 的专家结论（2026-12-05）：跨档脏数据取 **③**——

- 不进档位筛选（不猜它属于哪一档）；
- 但**必须仍能被关键词搜到**（搜索与档位筛选是两条独立路径）；
- 详情页显式标「档位不规范，待修」，并给出**建议档**（与 8 档重叠面积最大者），支持一键修。

为什么单独成模块：`catalog/service.py` 已 750 行（800 行红线），且这里只做一件事——
按建议档写回 `ar_min/ar_max` 并留痕。分类判据仍在 `difficulty.classify_ar_band`（单一实现）。

**不自动修**：一键修是运营的显式动作；没人点的书就保持"不规范"并一直显示橙标。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.common.exceptions import NotFoundError, ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.catalog.difficulty import ar_band_bounds, classify_ar_band
from backend.domain.catalog.models import Book

#: 审计动作（与 `admin/audit_labels.py`、前端标签表同步）
ACTION_AR_BAND_FIX = "book.ar_band_fix"


def fix_ar_band(db: Session, admin, book_id: int) -> Book:
    """按建议档修正一本书的 AR 范围；只有"不规范且有建议档"才允许。

    422 的三种情况分开说，运营才知道下一步做什么：
    - 档位正常 → 不需要修；
    - 完全超出 0–6.9 档位表 → 没有可建议的档，人工确认（不猜）；
    - 书不存在 → 404。
    """
    book = db.query(Book).filter(Book.id == book_id, Book.is_deleted == 0).first()
    if book is None:
        raise NotFoundError(f"书目不存在: {book_id}")

    info = classify_ar_band(book.ar_min, book.ar_max, book.ar_level)
    if not info["irregular"]:
        raise ValidationError("这本书 AR 档位正常，无需修正")
    label = info["suggested"]
    if not label:
        raise ValidationError("这本书完全超出 0–6.9 档位表，没有可建议的档位，请人工确认")

    bounds = ar_band_bounds(label)
    if bounds is None:  # pragma: no cover - suggested 只可能来自 AR_BANDS
        raise ValidationError(f"建议档位不在档位表内: {label}")
    low, high = bounds

    old = {
        "ar_min": str(book.ar_min) if book.ar_min is not None else None,
        "ar_max": str(book.ar_max) if book.ar_max is not None else None,
        "ar_level": book.ar_level,
    }
    book.ar_min = low
    book.ar_max = high
    # 与 N3/N4 同口径：新书只写范围；旧的单值 ar_level 必须清掉（否则 CAST("0-0.9") 会出错）
    book.ar_level = None
    db.flush()
    publish_audit(
        db,
        admin=admin,
        action=ACTION_AR_BAND_FIX,
        target_type="book",
        target_id=str(book.id),
        detail={
            "old": old,
            "new": {"ar_band": label, "ar_min": str(low), "ar_max": str(high)},
        },
        reason="档位不规范一键修正",
    )
    # `publish_audit` 的订阅器只 add、跟随发布方事务——这里必须显式收尾
    db.commit()
    return book
