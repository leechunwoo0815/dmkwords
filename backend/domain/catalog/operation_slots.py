# backend/domain/catalog/operation_slots.py — 首页运营位（B-10，2026-12-05）
"""外部审查 B-10：首页「今日推荐」= 书库 `id` 倒序前 6 本，运营**完全不可控**。

三条口径（与任务包 B10 一一对应）：
1. **配置存在表里**（`operation_slots`），管理端可改、可关、可留备注；
2. **字段级兜底 + 回落**：运营位为空/关闭/里面的书全下架 → 自动回落"最新入库 N 本"
   （= 改造前行为），响应里用 `source` 说清楚现在是哪一种，**不假装运营位生效**；
3. **不静默少书**：配了 5 本、其中 2 本已下架 → 返回在架的 3 本 + `missing_book_ids=[...]`，
   让运营看到"我配的书有两本不能展示了"，而不是数字悄悄变少。

放在 catalog 域：书目查询与 `_book_view` 都在这里；admin 的运营位页只调接口。
"""

from __future__ import annotations

import json

from sqlalchemy import Boolean, Column, Integer, Numeric, String, Text
from sqlalchemy.orm import Session

from backend.common.base_model import BaseModel
from backend.common.exceptions import NotFoundError, ValidationError

#: 当前支持的运营位（新增位置时同时加常量 + 迁移里的种子 + 管理端下拉）
SLOT_HOME_RECOMMEND = "home_recommend"
SLOTS = (SLOT_HOME_RECOMMEND,)

#: 各位置默认展示本数（运营位为空时按此数量回落）
DEFAULT_LIMIT = 6
#: 单次配置上限（防止把首页塞成列表页）
MAX_BOOKS = 20


class OperationSlot(BaseModel):
    """运营位（一个位置一行；`book_ids` 是保序 JSON 数组）。"""

    __tablename__ = "operation_slots"

    slot_key = Column(String(32), nullable=False, unique=True, comment="位置标识（home_recommend）")
    book_ids = Column(Text, nullable=False, default="[]", comment="书目 ID 列表（JSON，保序）")
    enabled = Column(Boolean, nullable=False, default=True, comment="关掉 = 回落默认排序")
    note = Column(String(200), nullable=False, default="", comment="运营备注（便于回看）")
    # 2026-12-07（批 255）：按孩子 AR 自动推荐
    mode = Column(String(16), nullable=False, default="hybrid", comment="auto/manual/hybrid/off")
    ar_window = Column(Numeric(3, 1), nullable=False, default=0.5, comment="AR 匹配窗口（±）")
    display_limit = Column(Integer, nullable=False, default=6, comment="首页展示本数")
    exclude_read = Column(Boolean, nullable=False, default=True, comment="排除已读完/在借/已预约")

    def ids(self) -> list[int]:
        """解析 `book_ids`；坏数据（手工改库/旧格式）当空处理——不抛 500 打挂首页。"""
        try:
            raw = json.loads(self.book_ids or "[]")
        except ValueError:
            return []
        if not isinstance(raw, list):
            return []
        out: list[int] = []
        for item in raw:
            try:
                out.append(int(item))
            except (TypeError, ValueError):
                continue
        return out


def get_slot(db: Session, slot_key: str) -> OperationSlot | None:
    return (
        db.query(OperationSlot)
        .filter(OperationSlot.slot_key == slot_key, OperationSlot.is_deleted == 0)
        .first()
    )


def validate_book_ids(db: Session, book_ids: list[int]) -> list[int]:
    """去重保序 + 数量上限 + 存在性校验（不存在直接 422，别让运营配出一个永远缺书的位）。"""
    from backend.domain.catalog.models import Book

    seen: list[int] = []
    for bid in book_ids:
        if bid not in seen:
            seen.append(bid)
    if len(seen) > MAX_BOOKS:
        raise ValidationError(f"运营位最多配 {MAX_BOOKS} 本，收到 {len(seen)} 本")
    if not seen:
        return []
    found = {
        row.id for row in db.query(Book.id).filter(Book.id.in_(seen), Book.is_deleted == 0).all()
    }
    missing = [bid for bid in seen if bid not in found]
    if missing:
        raise ValidationError(f"书目不存在或已删除：{missing}")
    return seen


def update_slot(
    db: Session,
    admin,
    slot_key: str,
    *,
    book_ids: list[int] | None,
    enabled: bool | None,
    note: str | None,
    reason: str,
    mode: str | None = None,
    ar_window: float | None = None,
    display_limit: int | None = None,
    exclude_read: bool | None = None,
) -> OperationSlot:
    """保存运营位（不存在则创建）；审计 `operation_slot.update`（old/new 全字段）。"""
    from backend.domain.catalog.audit_events import publish_audit

    if slot_key not in SLOTS:
        raise NotFoundError(f"未知运营位: {slot_key}")
    if note is not None and len(note) > 200:
        raise ValidationError("备注最多 200 字")
    if mode is not None:
        from backend.domain.catalog.home_recommend import VALID_MODES

        if mode not in VALID_MODES:
            raise ValidationError(f"推荐模式仅支持 {'/'.join(VALID_MODES)}")
    if ar_window is not None and not (0.1 <= float(ar_window) <= 3.0):
        raise ValidationError("AR 窗口需在 0.1–3.0 之间")
    if display_limit is not None and not (1 <= int(display_limit) <= MAX_BOOKS):
        raise ValidationError(f"展示本数需在 1–{MAX_BOOKS} 之间")

    slot = get_slot(db, slot_key)
    if slot is None:
        slot = OperationSlot(slot_key=slot_key, book_ids="[]", enabled=True, note="")
        db.add(slot)
        db.flush()

    old = {
        "book_ids": slot.ids(),
        "enabled": bool(slot.enabled),
        "note": slot.note,
        "mode": slot.mode,
        "ar_window": float(slot.ar_window),
        "display_limit": int(slot.display_limit),
        "exclude_read": bool(slot.exclude_read),
    }
    if book_ids is not None:
        slot.book_ids = json.dumps(validate_book_ids(db, book_ids))
    if enabled is not None:
        slot.enabled = bool(enabled)
    if note is not None:
        slot.note = note
    if mode is not None:
        slot.mode = mode
    if ar_window is not None:
        slot.ar_window = ar_window
    if display_limit is not None:
        slot.display_limit = int(display_limit)
    if exclude_read is not None:
        slot.exclude_read = bool(exclude_read)

    new = {
        "book_ids": slot.ids(),
        "enabled": bool(slot.enabled),
        "note": slot.note,
        "mode": slot.mode,
        "ar_window": float(slot.ar_window),
        "display_limit": int(slot.display_limit),
        "exclude_read": bool(slot.exclude_read),
    }
    publish_audit(
        db,
        admin=admin,
        action="operation_slot.update",
        target_type="operation_slot",
        target_id=slot_key,
        detail={"old": old, "new": new},
        reason=reason or "运营位配置",
    )
    db.commit()
    return slot


def resolve_slot_books(
    db: Session,
    slot_key: str = SLOT_HOME_RECOMMEND,
    limit: int = DEFAULT_LIMIT,
    child=None,
    day=None,
) -> dict:
    """家长端读取：手动置顶 + 按孩子 AR 自动补足（批 255）。

    `child=None`（游客/未登录）→ 只走 manual/fallback，与批 243 行为兼容。
    `books` 是 ORM 行（由调用方用小程序自己的 `_book_view` 序列化——视图口径只保留一处）。
    """
    from backend.domain.catalog.home_recommend import resolve_recommendations

    slot = get_slot(db, slot_key)
    return resolve_recommendations(db, slot=slot, limit=limit, child=child, day=day)


def list_slots_view(db: Session) -> list[dict]:
    """管理端列表（含书目标题与上架状态，便于运营核对）。

    放在这里而不是 router：`verify_architecture` 禁止 Router 层出现 ORM 查询。
    """
    from backend.domain.catalog.models import Book

    out: list[dict] = []
    for slot_key in SLOTS:
        slot = get_slot(db, slot_key)
        ids = slot.ids() if slot is not None else []
        rows = {row.id: row for row in db.query(Book).filter(Book.id.in_(ids)).all()} if ids else {}
        out.append(
            {
                "slot_key": slot_key,
                "book_ids": ids,
                "enabled": bool(slot.enabled) if slot is not None else False,
                "note": slot.note if slot is not None else "",
                "mode": slot.mode if slot is not None else "hybrid",
                "ar_window": float(slot.ar_window) if slot is not None else 0.5,
                "display_limit": int(slot.display_limit) if slot is not None else DEFAULT_LIMIT,
                "exclude_read": bool(slot.exclude_read) if slot is not None else True,
                "books": [
                    {
                        "id": bid,
                        "title": rows[bid].title if bid in rows else f"#{bid}（已删除）",
                        "status": rows[bid].status if bid in rows else -1,
                        "cover_path": rows[bid].cover_path if bid in rows else None,
                    }
                    for bid in ids
                ],
            }
        )
    return out


def slot_view(db: Session, slot: OperationSlot) -> dict:
    """单个运营位的管理端视图（保存后回包用）。"""
    from backend.domain.catalog.models import Book

    ids = slot.ids()
    rows = {row.id: row for row in db.query(Book).filter(Book.id.in_(ids)).all()} if ids else {}
    return {
        "slot_key": slot.slot_key,
        "book_ids": ids,
        "enabled": bool(slot.enabled),
        "note": slot.note,
        "mode": slot.mode,
        "ar_window": float(slot.ar_window),
        "display_limit": int(slot.display_limit),
        "exclude_read": bool(slot.exclude_read),
        "books": [
            {
                "id": bid,
                "title": rows[bid].title if bid in rows else f"#{bid}（已删除）",
                "status": rows[bid].status if bid in rows else -1,
                "cover_path": rows[bid].cover_path if bid in rows else None,
            }
            for bid in ids
        ],
    }


def _unavailable_ids(db: Session, ids: list[int]) -> list[int]:
    """配置里**当前不可展示**的书目 ID（不存在 / 已删除 / 未上架）。"""
    from backend.domain.catalog.models import Book

    if not ids:
        return []
    on_shelf = {
        row.id
        for row in db.query(Book.id)
        .filter(Book.id.in_(ids), Book.is_deleted == 0, Book.status == Book.STATUS_ON)
        .all()
    }
    return [bid for bid in ids if bid not in on_shelf]


def preview_slot(db: Session, slot_key: str, child_id: int) -> dict:
    """管理端「按孩子预览」：今天实际会推什么、来源与放宽原因（批 255）。"""
    from backend.domain.identity.models import Child

    if slot_key not in SLOTS:
        raise NotFoundError(f"未知运营位: {slot_key}")
    child = db.query(Child).filter(Child.id == child_id, Child.is_deleted == 0).first()
    if child is None:
        raise NotFoundError("孩子不存在")

    result = resolve_slot_books(db, slot_key, limit=DEFAULT_LIMIT, child=child)
    from backend.domain.catalog.difficulty import effective_ar_range

    items = []
    for book in result["books"]:
        # 旧单值 ar_level 的书在预览里也要显示真实 AR，而不是“待配置”
        rng = effective_ar_range(book.ar_min, book.ar_max, book.ar_level)
        items.append(
            {
                "id": book.id,
                "title": book.title,
                "status": book.status,
                "ar_min": float(rng[0]) if rng else None,
                "ar_max": float(rng[1]) if rng else None,
                "lexile": book.lexile,
                "cover_path": book.cover_path,
            }
        )
    return {
        "slot_key": slot_key,
        "source": result["source"],
        "mode": result["mode"],
        "child_ar": result["child_ar"],
        "window": result["window"],
        "relaxed": result["relaxed"],
        "reason": result["reason"],
        "counts": result["counts"],
        "missing_book_ids": result["missing_book_ids"],
        "items": items,
    }


def children_for_picker(db: Session, keyword: str = "", limit: int = 100) -> list[dict]:
    """运营位「按孩子预览」的选择器（批 255 补丁）。

    为什么不用会员管理接口：那个接口要求 `member.manage` 且 page_size ≤100；
    运营位页只需 `book.manage`，预览只需要 id/姓名/AR，没必要给整个会员列表的权限。
    """
    from backend.common.sql_utils import escape_like
    from backend.domain.identity.models import Child

    q = db.query(Child).filter(Child.is_deleted == 0)
    if keyword and keyword.strip():
        kw = f"%{escape_like(keyword.strip())}%"
        q = q.filter(Child.name.like(kw, escape="\\"))
    rows = q.order_by(Child.id.desc()).limit(max(1, min(int(limit), 200))).all()
    return [
        {
            "id": row.id,
            "name": row.name,
            "ar_level": row.ar_level,
            "member_status": row.member_status,
        }
        for row in rows
    ]
