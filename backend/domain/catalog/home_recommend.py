# backend/domain/catalog/home_recommend.py — 首页「今日推荐」（批 255，2026-12-07）
"""按孩子当前 AR + 运营位，解析首页推荐书单。

甲方口径（2026-12-07 已确认）：
1. **手动置顶 + 自动补足**：运营配的书排前面；不足用 AR 自动推荐补满；
2. **窗口 ±0.5，不足自动扩**（0.5 → 1.0 → 1.5 → 2.0）；
3. **排除已读完 / 在借 / 已预约**（避免首页重复推同一本）；
4. **孩子没设 AR**：不猜——回落运营位/最新入库，返回 `reason=child_ar_missing`，
   管理端预览能直接看到"该孩子未设 AR"；
5. **每日轮换**：同一天内顺序稳定（child_id+book_id+日期 的确定性哈希），次日换一批。

公开接口（游客/未登录）没有 child → 只走 manual/fallback，行为与批 243 兼容。
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from backend.domain.catalog.models import Book

VALID_MODES = ("auto", "manual", "hybrid", "off")
DEFAULT_WINDOW = 0.5
WINDOW_STEPS = (1.0, 1.5, 2.0)
MAX_DISPLAY_LIMIT = 20


def child_from_optional_auth(db: Session, authorization: str, child_id: int) -> Any:
    """可选身份：token 有效且孩子属于该家长 → 返回 Child；否则 None（按游客处理）。

    放在服务层而不是 Router：`verify_architecture` 禁止 Router 出现 try/except。
    """
    if not child_id or not authorization:
        return None
    try:
        from backend.domain.identity.auth import (
            _parent_and_payload_from_token,
            child_of_parent,
        )

        token = authorization.replace("Bearer ", "").strip()
        parent, _payload = _parent_and_payload_from_token(token, db)
        return child_of_parent(db, parent.id, child_id)
    except Exception:
        return None


def _child_ar(child: Any) -> tuple[float | None, str]:
    """孩子当前 AR（`child.ar_level`，老师维护）。非法/缺失返回 (None, 原因)。"""
    raw = getattr(child, "ar_level", None)
    if raw is None or str(raw).strip() == "":
        return None, "child_ar_missing"
    try:
        value = float(Decimal(str(raw).strip()))
    except Exception:
        return None, "child_ar_invalid"
    if value < 0 or value > 13:
        return None, "child_ar_invalid"
    return value, ""


def _excluded_book_ids(db: Session, child_id: int) -> set[int]:
    """已读完 + 在借/逾期 + 已预约（同一孩子）。跨域只读，延迟 import 防环。"""
    from backend.domain.circulation.models import BorrowRecord
    from backend.domain.reading.models import ReadingProgress, Reservation

    out: set[int] = set()
    out |= {
        row[0]
        for row in db.query(ReadingProgress.book_id)
        .filter(
            ReadingProgress.child_id == child_id,
            ReadingProgress.finished == 1,
            ReadingProgress.is_deleted == 0,
        )
        .all()
    }
    out |= {
        row[0]
        for row in db.query(BorrowRecord.book_id)
        .filter(
            BorrowRecord.child_id == child_id,
            BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
            BorrowRecord.is_deleted == 0,
        )
        .all()
    }
    out |= {
        row[0]
        for row in db.query(Reservation.book_id)
        .filter(
            Reservation.child_id == child_id,
            Reservation.status == Reservation.STATUS_ACTIVE,
            Reservation.is_deleted == 0,
        )
        .all()
    }
    return out


def _distance(book: Book, child_ar: float) -> float:
    lo = float(book.ar_min)
    hi = float(book.ar_max)
    if lo <= child_ar <= hi:
        return 0.0
    return min(abs(child_ar - lo), abs(child_ar - hi))


def _daily_key(child_id: int, book_id: int, day: date) -> str:
    return hashlib.sha256(f"{child_id}:{book_id}:{day.isoformat()}".encode()).hexdigest()


def _auto_books(
    db: Session,
    *,
    child_id: int,
    child_ar: float,
    window: float,
    excluded: set[int],
    skip_ids: set[int],
    need: int,
    day: date,
) -> list[Book]:
    if need <= 0:
        return []
    q = db.query(Book).filter(
        Book.is_deleted == 0,
        Book.status == Book.STATUS_ON,
        Book.ar_min.isnot(None),
        Book.ar_max.isnot(None),
        Book.ar_max >= Decimal(str(round(child_ar - window, 2))),
        Book.ar_min <= Decimal(str(round(child_ar + window, 2))),
    )
    blocked = excluded | skip_ids
    if blocked:
        q = q.filter(Book.id.notin_(blocked))
    rows = q.all()
    rows.sort(key=lambda b: (_distance(b, child_ar), _daily_key(child_id, b.id, day)))
    return rows[:need]


def _fallback_books(
    db: Session,
    *,
    excluded: set[int],
    skip_ids: set[int],
    need: int,
) -> list[Book]:
    if need <= 0:
        return []
    q = db.query(Book).filter(Book.is_deleted == 0, Book.status == Book.STATUS_ON)
    blocked = excluded | skip_ids
    if blocked:
        q = q.filter(Book.id.notin_(blocked))
    # 池子被排除光了：宁可少推，也不把"已读完/在借"重新塞回首页
    return q.order_by(Book.id.desc()).limit(need).all()


def _manual_books(db: Session, ids: list[int]) -> tuple[list[Book], list[int]]:
    if not ids:
        return [], []
    rows = db.query(Book).filter(Book.id.in_(ids), Book.is_deleted == 0).all()
    by_id = {row.id: row for row in rows}
    on_shelf = [by_id[bid] for bid in ids if bid in by_id and by_id[bid].status == Book.STATUS_ON]
    missing = [bid for bid in ids if bid not in by_id or by_id[bid].status != Book.STATUS_ON]
    return on_shelf, missing


def resolve_recommendations(
    db: Session,
    *,
    slot: Any,
    limit: int,
    child: Any = None,
    day: date | None = None,
) -> dict:
    """返回 `{source, mode, configured, books, missing_book_ids, child_ar, window,
    relaxed, reason, counts}`。`books` 是 ORM 行，序列化由调用方负责。"""
    from backend.domain.catalog.operation_slots import (
        DEFAULT_LIMIT,
        SLOT_HOME_RECOMMEND,
        get_slot,
    )

    day = day or date.today()
    if slot is None:
        slot = get_slot(db, SLOT_HOME_RECOMMEND)

    mode = (getattr(slot, "mode", None) or "hybrid") if slot is not None else "off"
    if mode not in VALID_MODES:  # 手工改库的脏值：按 hybrid 处理，不 500
        mode = "hybrid"
    enabled = bool(slot.enabled) if slot is not None else False
    configured = bool(slot is not None and slot.ids())
    manual_ids = slot.ids() if slot is not None and enabled and mode in ("manual", "hybrid") else []
    manual_books, missing = _manual_books(db, manual_ids)

    display_limit = (
        int(slot.display_limit)
        if slot is not None and enabled
        else max(1, min(int(limit or DEFAULT_LIMIT), MAX_DISPLAY_LIMIT))
    )
    display_limit = max(1, min(display_limit, MAX_DISPLAY_LIMIT))
    window = float(getattr(slot, "ar_window", None) or DEFAULT_WINDOW)
    exclude_read = bool(getattr(slot, "exclude_read", True)) if slot is not None else True

    child_ar, reason = (None, "no_child")
    if child is not None:
        child_ar, reason = _child_ar(child)
    excluded: set[int] = set()
    if child is not None and exclude_read:
        excluded = _excluded_book_ids(db, child.id)

    auto_books: list[Book] = []
    relaxed = False
    need = display_limit - len(manual_books)
    if need > 0 and enabled and mode in ("auto", "hybrid") and child_ar is not None:
        used_window = window
        for step in (window, *WINDOW_STEPS):
            used_window = step
            auto_books = _auto_books(
                db,
                child_id=child.id,
                child_ar=child_ar,
                window=step,
                excluded=excluded,
                skip_ids={b.id for b in manual_books},
                need=need,
                day=day,
            )
            if len(auto_books) >= need:
                break
        else:
            used_window = WINDOW_STEPS[-1]
        relaxed = used_window > window
        window = used_window

    picked = manual_books + auto_books
    # 未启用 / 关闭 / 未配置 → 必须回落最新入库（改造前行为）；启用时只补不足部分。
    fill = _fallback_books(
        db,
        excluded=excluded,
        skip_ids={b.id for b in picked},
        need=display_limit - len(picked),
    )
    picked += fill

    if manual_books:
        source = "slot"
    elif auto_books:
        source = "ar_auto"
    else:
        source = "fallback"
    # 原因按优先级说清"为什么没走 AR"：关闭 > 模式关闭 > 孩子没 AR > 正常
    if not enabled:
        reason_out = "slot_disabled"
    elif mode == "off":
        reason_out = "mode_off"
    elif child is not None and child_ar is None:
        reason_out = reason
    else:
        reason_out = ""
    return {
        "source": source,
        "mode": mode if enabled else "off",
        "configured": configured,
        "books": picked[:display_limit],
        "missing_book_ids": missing,
        "child_ar": child_ar,
        "window": window,
        "relaxed": relaxed,
        "reason": reason_out,
        "counts": {
            "manual": len(manual_books),
            "auto": len(auto_books),
            "fallback": len(fill),
        },
    }
