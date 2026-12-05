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

from sqlalchemy import Boolean, Column, String, Text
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
) -> OperationSlot:
    """保存运营位（不存在则创建）；审计 `operation_slot.update`（old/new 含 enabled）。"""
    from backend.domain.catalog.audit_events import publish_audit

    if slot_key not in SLOTS:
        raise NotFoundError(f"未知运营位: {slot_key}")
    if note is not None and len(note) > 200:
        raise ValidationError("备注最多 200 字")

    slot = get_slot(db, slot_key)
    if slot is None:
        slot = OperationSlot(slot_key=slot_key, book_ids="[]", enabled=True, note="")
        db.add(slot)
        db.flush()

    old = {"book_ids": slot.ids(), "enabled": bool(slot.enabled), "note": slot.note}
    if book_ids is not None:
        slot.book_ids = json.dumps(validate_book_ids(db, book_ids))
    if enabled is not None:
        slot.enabled = bool(enabled)
    if note is not None:
        slot.note = note

    new = {"book_ids": slot.ids(), "enabled": bool(slot.enabled), "note": slot.note}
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
    db: Session, slot_key: str = SLOT_HOME_RECOMMEND, limit: int = DEFAULT_LIMIT
) -> dict:
    """家长端读取：返回 `{source, configured, books, missing_book_ids}`。

    `source="slot"` 才是运营位真的生效；`fallback` 表示回落默认排序（改造前行为）。
    `books` 是 ORM 行（由调用方用小程序自己的 `_book_view` 序列化——视图口径只保留一处）。
    """
    from backend.domain.catalog.models import Book

    slot = get_slot(db, slot_key)
    ids = slot.ids() if slot is not None and slot.enabled else []

    if ids:
        rows = db.query(Book).filter(Book.id.in_(ids), Book.is_deleted == 0).all()
        by_id = {row.id: row for row in rows}
        on_shelf = [
            by_id[bid] for bid in ids if bid in by_id and by_id[bid].status == Book.STATUS_ON
        ]
        missing = [bid for bid in ids if bid not in by_id or by_id[bid].status != Book.STATUS_ON]
        if on_shelf:
            return {
                "source": "slot",
                "configured": True,
                "books": on_shelf[:limit],
                "missing_book_ids": missing,
            }

    # 回落：最新入库（与改造前 `id desc limit N` 同口径）
    rows = (
        db.query(Book)
        .filter(Book.is_deleted == 0, Book.status == Book.STATUS_ON)
        .order_by(Book.id.desc())
        .limit(limit)
        .all()
    )
    # 走了回落：如果**配置了书但全部不可用**（下架/删除），把 ID 如实带出来——
    # 否则运营只看到"走默认推荐"，不知道是自己配的书全下架了（自检补的口径）。
    return {
        "source": "fallback",
        # `configured` = **配过书目**（不论是否启用）——回滚后配置还在，前端要能说
        # "已配置但未启用"，而不是把两者混成一句"没配置"。
        "configured": bool(slot is not None and slot.ids()),
        "books": rows,
        "missing_book_ids": _unavailable_ids(db, ids),
    }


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
                "books": [
                    {
                        "id": bid,
                        "title": rows[bid].title if bid in rows else f"#{bid}（已删除）",
                        "status": rows[bid].status if bid in rows else -1,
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
        "books": [
            {
                "id": bid,
                "title": rows[bid].title if bid in rows else f"#{bid}（已删除）",
                "status": rows[bid].status if bid in rows else -1,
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
