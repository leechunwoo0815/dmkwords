# backend/domain/catalog/book_filters.py — 图书筛选的唯一实现（管理端列表 / Tab 计数 / 小程序检索共用）
"""口径（甲方 2026-12-04 裁决）：

- **AR 精确**：AR 是 8 个**互不重叠**的离散档，选中某档 = 书的档位就是该档。新书落
  `ar_min/ar_max`（下拉/导入只允许表内档位）；存量只有 `ar_level` 单值时按"落在该档区间内"判定。
- **蓝思重叠**：蓝思 13 档**互相重叠**，选中某档 = **书带与该带有交集**（`lexile_min <= 档上界
  and lexile_max >= 档下界`）。BR 档是负值，区间比较天然成立。
- **待配置**：AR 看 `ar_min` 与 `ar_level` **都空**；蓝思看 `lexile` 为空。
  （旧实现只判 `ar_level IS NULL`，新书只填范围会被误判成"待配置"——本模块统一修正。）

为什么单开模块：筛选要同时被三处使用——后台列表、后台 Tab 计数、小程序检索（N6）。同一口径
只能有一份来源（红线 51）；档位与解析仍在 `difficulty.py`，本模块只消费它。
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import Numeric, and_, case, cast, exists, func, or_

from backend.domain.catalog.difficulty import (
    AR_BANDS,
    LEXILE_BANDS,
)
from backend.domain.catalog.models import Book, QuizQuestion


def active_quiz_subq(db):
    """每本书的**在用**题目数子查询（`quiz_incomplete` 筛选用；口径原在 service，现下沉共用）。"""
    return (
        db.query(QuizQuestion.book_id, func.count(QuizQuestion.id).label("cnt"))
        .filter(QuizQuestion.is_deleted == 0, QuizQuestion.is_active == 1)
        .group_by(QuizQuestion.book_id)
        .subquery()
    )


def ar_min_expr():
    """书的 AR 下界**有效值**：优先 `ar_min`，存量单值回退 `CAST(ar_level)`（NULL 保持 NULL）。

    为什么要 coalesce：215 之后新书只写 `ar_min/ar_max`、不再写 `ar_level`；任何直接
    `CAST(ar_level)` 的过滤都会把新书当 NULL 排除掉（小程序原来的范围筛选就是这个坑）。
    """
    return func.coalesce(Book.ar_min, cast(Book.ar_level, Numeric(4, 1)))


def ar_max_expr():
    """书的 AR 上界有效值（存量单值时等于下界）。"""
    return func.coalesce(Book.ar_max, cast(Book.ar_level, Numeric(4, 1)))


def _ar_band_condition(lo, hi):
    """AR 精确档：书的**有效范围整段落在该档内**。

    8 档互不重叠；新书的范围就是其中一档（下拉/导入强制），存量单值 `ar_level` 落在档内即命中。
    跨档的脏数据（如 2.0–5.0）不属于任何单档——不猜，宁可不显示也不给它编一个档。
    """
    return and_(ar_min_expr() >= lo, ar_max_expr() <= hi)


def ar_range_condition(lo, hi):
    """AR 区间**重叠**筛选（小程序按年龄给区间用；左闭右开的历史口径见调用方）。

    单值书 v 时退化为 `v >= lo and v <= hi`，与旧行为一致；有了范围书之后才真正按区间判。
    """
    return and_(ar_min_expr() <= hi, ar_max_expr() >= lo)


def _lexile_band_condition(lo: int, hi: int):
    """蓝思重叠档：书带与所选带有交集即命中（含 BR 负值区间）。"""
    return and_(
        Book.lexile_min.isnot(None),
        Book.lexile_max.isnot(None),
        Book.lexile_min <= hi,
        Book.lexile_max >= lo,
    )


def apply_book_filters(
    q,
    db,
    *,
    keyword: str | None = None,
    status: int | None = None,
    ar_pending: bool = False,
    no_cover: bool = False,
    no_audio: bool = False,
    quiz_incomplete: bool = False,
    has_cover: bool = False,
    has_audio: bool = False,
    has_quiz: bool = False,
    grade: str | None = None,
    topic: str | None = None,
    ar_band: str | None = None,
    lexile_band: str | None = None,
    lexile_pending: bool = False,
    lexile_invalid: bool = False,
    ar_irregular: bool = False,
    lexile_todo: bool = False,
    created_from=None,
    created_to=None,
    deleted_from=None,
    deleted_to=None,
):
    """把筛选条件叠到 `Book` 查询上（**不改排序/分页**，调用方负责）。

    未知档位原文（表外值）不猜、直接忽略——避免"填了个错档位反而筛出全部"的假筛选。
    """
    from backend.common.sql_utils import escape_like

    if keyword:
        like = f"%{escape_like(keyword)}%"
        q = q.filter(
            or_(
                Book.title.like(like, escape="\\"),
                Book.author.like(like, escape="\\"),
                Book.isbn.like(like, escape="\\"),
                Book.internal_code.like(like, escape="\\"),
            )
        )
    if ar_pending:
        q = q.filter(and_(Book.ar_min.is_(None), or_(Book.ar_level.is_(None), Book.ar_level == "")))
    if status is not None:
        q = q.filter(Book.status == status)
    if no_cover:
        q = q.filter(Book.cover_path.is_(None))
    if no_audio:
        q = q.filter(Book.audio_path.is_(None))
    if quiz_incomplete:
        sub = active_quiz_subq(db)
        q = q.outerjoin(sub, sub.c.book_id == Book.id).filter(
            (sub.c.cnt.is_(None)) | (sub.c.cnt < 5)
        )
    # 批 310：运营正向筛选（已传封面 / 已传音频 / 已有测验题）——与「未传」同源同口径
    if has_cover:
        q = q.filter(and_(Book.cover_path.isnot(None), Book.cover_path != ""))
    if has_audio:
        q = q.filter(and_(Book.audio_path.isnot(None), Book.audio_path != ""))
    if has_quiz:
        q = q.filter(
            exists().where(
                and_(
                    QuizQuestion.book_id == Book.id,
                    QuizQuestion.is_deleted == 0,
                    QuizQuestion.is_active == 1,
                )
            )
        )
    if grade:
        q = q.filter(Book.grade == grade)
    if topic:
        q = q.filter(Book.topic == topic)
    if ar_band:
        for label, lo, hi in AR_BANDS:
            if label == ar_band.strip():
                q = q.filter(_ar_band_condition(lo, hi))
                break
    if lexile_band:
        for label, lo, hi in LEXILE_BANDS:
            if label == lexile_band.strip():
                q = q.filter(_lexile_band_condition(lo, hi))
                break
    if lexile_pending:
        q = q.filter(or_(Book.lexile.is_(None), Book.lexile == ""))
    if lexile_invalid:
        q = q.filter(Book.lexile_status == 1)
    if lexile_todo:
        # Q7（2026-12-05）：运营视角只看"这本书的蓝思我还没搞定"——未填与无法解析合并，
        # 两个子集互斥（空串不会带 status=1），并集 = 两类之和。
        q = q.filter(
            or_(
                Book.lexile.is_(None),
                Book.lexile == "",
                Book.lexile_status == 1,
            )
        )
    if ar_irregular:
        # Q6（2026-12-05）：有 AR 但整段不落在任何一档（跨档或超出 0–6.9）。
        # 不猜归哪档；这些书仍可被关键词搜到（搜索与档位筛选是两条独立路径）。
        exact_in_some_band = or_(*[_ar_band_condition(lo, hi) for _, lo, hi in AR_BANDS])
        q = q.filter(and_(ar_min_expr().isnot(None), ~exact_in_some_band))
    # 批 272：录入日期区间（闭区间按自然日）——列表与导出共用同一口径
    if created_from is not None:
        q = q.filter(Book.create_time >= datetime.combine(created_from, time.min))
    if created_to is not None:
        q = q.filter(Book.create_time < datetime.combine(created_to + timedelta(days=1), time.min))
    # 批 275：已删除页按删除时间（自然日闭区间）；历史行由迁移按 update_time 回填
    if deleted_from is not None:
        q = q.filter(Book.deleted_at >= datetime.combine(deleted_from, time.min))
    if deleted_to is not None:
        q = q.filter(Book.deleted_at < datetime.combine(deleted_to + timedelta(days=1), time.min))
    return q


def book_tab_counts(db, keyword: str | None = None) -> dict[str, int]:
    """管理端图书 Tab 计数（批 285）：**单条条件聚合 SQL**。

    旧实现逐 Tab 各 `.count()`（12+ 条 SQL；关键词时每个 Tab 各做 4 列 `%kw%`）。
    这里把全部 Tab 的判据搬进同一条 SELECT 的 `SUM(CASE WHEN ...)`，关键词只扫一次；
    `quiz_incomplete` 只 LEFT JOIN 一次按 book_id 聚合的子查询（每书至多 1 行，不放大计数）。
    口径逐项与 `apply_book_filters` 对齐（不改筛选行为，只改取数形状）。
    """
    from backend.common.sql_utils import escape_like

    sub = active_quiz_subq(db)
    exact_in_some_band = or_(*[_ar_band_condition(lo, hi) for _, lo, hi in AR_BANDS])
    base = Book.is_deleted == 0
    conditions = {
        "all": base,
        "on": and_(base, Book.status == 1),
        "off": and_(base, Book.status == 0),
        "ar": and_(
            base,
            Book.ar_min.is_(None),
            or_(Book.ar_level.is_(None), Book.ar_level == ""),
        ),
        "no_cover": and_(base, Book.cover_path.is_(None)),
        "no_audio": and_(base, Book.audio_path.is_(None)),
        "quiz_incomplete": and_(base, (sub.c.cnt.is_(None)) | (sub.c.cnt < 5)),
        "lexile_pending": and_(base, or_(Book.lexile.is_(None), Book.lexile == "")),
        "lexile_invalid": and_(base, Book.lexile_status == 1),
        "lexile_todo": and_(
            base, or_(Book.lexile.is_(None), Book.lexile == "", Book.lexile_status == 1)
        ),
        "ar_irregular": and_(base, ar_min_expr().isnot(None), ~exact_in_some_band),
        "deleted": Book.is_deleted == 1,
    }
    cols = [
        func.coalesce(func.sum(case((cond, 1), else_=0)), 0).label(name)
        for name, cond in conditions.items()
    ]
    q = db.query(*cols).outerjoin(sub, sub.c.book_id == Book.id)
    if keyword:
        like = f"%{escape_like(keyword)}%"
        q = q.filter(
            or_(
                Book.title.like(like, escape="\\"),
                Book.author.like(like, escape="\\"),
                Book.isbn.like(like, escape="\\"),
                Book.internal_code.like(like, escape="\\"),
            )
        )
    row = q.one()
    return {name: int(value or 0) for name, value in zip(conditions, row, strict=True)}


def options_payload() -> dict:
    """档位清单（后端下发，前端/小程序都不许再抄一份常量）。

    三组都在这里：AR 8 档（互不重叠）、蓝思 13 档（互相重叠）、主题 8 值 + 适读阶段 6 档。
    主题/阶段本来就只存在于后端 `constants.py`（前端此前各写一份 → 漂移源），一并下发。
    """
    from backend.domain.catalog.constants import GRADE_OPTIONS, TOPIC_OPTIONS
    from backend.domain.catalog.difficulty import LEXILE_AR_OPTIONS, LEXILE_TO_AR

    return {
        "ar_bands": [
            {"value": label, "min": float(lo), "max": float(hi)} for label, lo, hi in AR_BANDS
        ],
        "lexile_bands": [
            {
                "value": label,
                "min": lo,
                "max": hi,
                # 2026-12-07：新建/编辑只选蓝思，AR 由后端下发的对照关系自动带入（禁止前端抄表）
                "ar_band": LEXILE_TO_AR[label],
                "ar_options": list(LEXILE_AR_OPTIONS.get(label, (LEXILE_TO_AR[label],))),
            }
            for label, lo, hi in LEXILE_BANDS
        ],
        "topics": list(TOPIC_OPTIONS),
        "grades": list(GRADE_OPTIONS),
    }
