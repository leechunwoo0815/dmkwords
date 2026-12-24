# backend/domain/catalog/export_service.py — 图书列表 Excel 导出（批 272）
"""管理端「批量导出」：导出**当前筛选结果**（不是本页），上限写进文件不静默截断。

口径：
- 与列表共用 `book_filters.apply_book_filters`（筛选只有一个来源）；
- 排序 `id desc`（与列表默认一致）；上限 `BOOK_EXPORT_LIMIT`，超出时文件首行与页脚都如实写明；
- 页脚四行（导出人/时间/筛选/行数）复用 `admin/export_footer.py`；
- 留痕由路由层 `record_export` 写 `book.export`（与借还/审计导出一致）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from backend.domain.catalog.book_filters import apply_book_filters
from backend.domain.catalog.models import Book

BOOK_EXPORT_LIMIT = 10000

STATUS_TEXT = {1: "上架", 0: "下架"}


def _filters_text(**kwargs: Any) -> str:
    parts: list[str] = []
    if kwargs.get("keyword"):
        parts.append(f"关键词={kwargs['keyword']}")
    if kwargs.get("deleted"):
        parts.append("范围=已删除")
    if kwargs.get("status") is not None:
        parts.append(f"状态={STATUS_TEXT.get(kwargs['status'], kwargs['status'])}")
    for label, key in (
        ("阶段", "grade"),
        ("主题", "topic"),
        ("AR 档", "ar_band"),
        ("蓝思档", "lexile_band"),
    ):
        if kwargs.get(key):
            parts.append(f"{label}={kwargs[key]}")
    for label, key in (
        ("AR 待配置", "ar_pending"),
        ("无封面", "no_cover"),
        ("无音频", "no_audio"),
        ("题不足", "quiz_incomplete"),
        ("已传封面", "has_cover"),
        ("已传音频", "has_audio"),
        ("已有测验题", "has_quiz"),
        ("蓝思待配置", "lexile_pending"),
        ("蓝思异常", "lexile_invalid"),
        ("蓝思待处理", "lexile_todo"),
        ("AR 不规范", "ar_irregular"),
    ):
        if kwargs.get(key):
            parts.append(label)
    if kwargs.get("created_from") or kwargs.get("created_to"):
        parts.append(
            f"录入={kwargs.get('created_from') or '不限'}~{kwargs.get('created_to') or '不限'}"
        )
    if kwargs.get("deleted_from") or kwargs.get("deleted_to"):
        parts.append(
            f"删除={kwargs.get('deleted_from') or '不限'}~{kwargs.get('deleted_to') or '不限'}"
        )
    return "；".join(parts) if parts else "全部书目"


def export_books_excel(db: Session, admin, **filters: Any) -> bytes:
    """导出图书列表（筛选参数与列表同名同义）。"""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Font

    from backend.common.export_footer import append_export_footer
    from backend.common.sheet_safety import safe_row

    base = db.query(Book).filter(Book.is_deleted == (1 if filters.get("deleted") else 0))
    q = apply_book_filters(
        base,
        db,
        keyword=filters.get("keyword"),
        status=filters.get("status"),
        ar_pending=bool(filters.get("ar_pending")),
        no_cover=bool(filters.get("no_cover")),
        no_audio=bool(filters.get("no_audio")),
        quiz_incomplete=bool(filters.get("quiz_incomplete")),
        has_cover=bool(filters.get("has_cover")),
        has_audio=bool(filters.get("has_audio")),
        has_quiz=bool(filters.get("has_quiz")),
        grade=filters.get("grade"),
        topic=filters.get("topic"),
        ar_band=filters.get("ar_band"),
        lexile_band=filters.get("lexile_band"),
        lexile_pending=bool(filters.get("lexile_pending")),
        lexile_invalid=bool(filters.get("lexile_invalid")),
        lexile_todo=bool(filters.get("lexile_todo")),
        ar_irregular=bool(filters.get("ar_irregular")),
        created_from=filters.get("created_from"),
        created_to=filters.get("created_to"),
        deleted_from=filters.get("deleted_from"),
        deleted_to=filters.get("deleted_to"),
    )
    total = q.count()
    rows = q.order_by(Book.id.desc()).limit(BOOK_EXPORT_LIMIT).all()

    wb = Workbook()
    ws = wb.active
    ws.title = "图书列表"
    headers = [
        "书目ID",
        "ISBN/内部编号",
        "书名",
        "作者",
        "AR",
        "蓝思",
        "词数",
        "主题",
        "适读阶段",
        "状态",
        "录入日期",
    ]
    if total > len(rows):
        ws.append(
            [
                f"注意：符合条件的书目共 {total} 条，本表仅导出最新 {len(rows)} 条"
                f"（上限 {BOOK_EXPORT_LIMIT}）——请缩小筛选范围后分批导出。"
            ]
        )
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)

    for book in rows:
        ar = (
            f"{book.ar_min}-{book.ar_max}"
            if book.ar_min is not None or book.ar_max is not None
            else (book.ar_level or "")
        )
        ws.append(
            safe_row(
                [
                    book.id,
                    book.isbn or book.internal_code or "",
                    book.title,
                    book.author,
                    ar,
                    book.lexile or "",
                    book.word_count,
                    book.topic,
                    book.grade,
                    STATUS_TEXT.get(book.status, str(book.status)),
                    book.create_time.strftime("%Y-%m-%d") if book.create_time else "",
                ]
            )
        )
    append_export_footer(
        ws,
        actor_name=(admin.display_name or admin.username) if admin else "—",
        filters=_filters_text(**filters),
        row_count=len(rows),
        total=total,
        limit=BOOK_EXPORT_LIMIT,
    )
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
