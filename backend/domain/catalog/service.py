# backend/domain/catalog/service.py — 图书资产管理
"""catalog 域服务。事务纪律：Service 统一 commit；操作留痕进审计日志。"""

from __future__ import annotations

from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, ValidationError
from backend.common.sql_utils import escape_like
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.catalog.book_filters import active_quiz_subq, apply_book_filters
from backend.domain.catalog.book_locks import require_book_for_update
from backend.domain.catalog.constants import ISBN_RE, clean_isbn
from backend.domain.catalog.difficulty import parse_lexile
from backend.domain.catalog.models import Book, BookCopy, QuizQuestion
from backend.domain.catalog.repository import (
    BookCopyRepository,
    BookRepository,
)
from backend.domain.catalog.schemas import BookCreateRequest, BookUpdateRequest

# G5（2026-10-14 第六十轮）：副本退场（转维护中/遗失）时的预约善后——PRD §5.5。
# 与本域无环（reading.reservation_ops 只依赖 catalog 的 models/audit_events，不依赖 catalog.service）。
from backend.domain.reading.reservation_ops import handle_copy_unavailable

# P2-7：排序白名单（copy_count 需 join 子查询）
SORT_WHITELIST = {"id", "word_count", "copy_count"}


class BookService:
    def __init__(self, db: Session):
        self.db = db
        self.book_repo = BookRepository(db)
        self.copy_repo = BookCopyRepository(db)

    def _max_copy_seq(self, book: Book) -> int:
        prefix = f"C{(book.isbn or book.internal_code or 'BK')[-8:]}-"
        codes = [
            c
            for (c,) in self.db.query(BookCopy.copy_code).filter(BookCopy.book_id == book.id).all()
        ]
        best = 0
        for code in codes:
            if code and code.startswith(prefix):
                try:
                    best = max(best, int(code[len(prefix) :]))
                except ValueError:
                    continue
        return best

    def _audit(
        self,
        admin,
        action: str,
        target: str,
        detail: dict,
        reason: str = "",
        *,
        target_type: str = "book",
    ) -> None:
        publish_audit(
            self.db,
            admin=admin,
            action=action,
            target_type=target_type,
            target_id=target,
            detail=detail,
            reason=reason or "图书管理",
        )

    def _filtered_query(
        self,
        keyword: str | None,
        ar_pending: bool,
        status: int | None,
        no_cover: bool = False,
        no_audio: bool = False,
        quiz_incomplete: bool = False,
        grade: str | None = None,
        topic: str | None = None,
        ar_band: str | None = None,
        lexile_band: str | None = None,
        lexile_pending: bool = False,
        lexile_invalid: bool = False,
        ar_irregular: bool = False,
        lexile_todo: bool = False,
        deleted: bool = False,
    ):
        """列表筛选唯一入口——实际条件在 `book_filters.apply_book_filters`（三端共用）。

        2026-12-04（N3/N4）：把条件搬到 `book_filters`，因为小程序检索要用同一套口径
        （AR 精确 / 蓝思重叠），留在这里就只能复制一份。
        """
        # B-13：`deleted=True` 才看软删行（管理端「已删除」Tab）；其余路径默认只看在用书目
        base = self.db.query(Book).filter(Book.is_deleted == (1 if deleted else 0))
        return apply_book_filters(
            base,
            self.db,
            keyword=keyword,
            status=status,
            ar_pending=ar_pending,
            no_cover=no_cover,
            no_audio=no_audio,
            quiz_incomplete=quiz_incomplete,
            grade=grade,
            topic=topic,
            ar_band=ar_band,
            lexile_band=lexile_band,
            lexile_pending=lexile_pending,
            lexile_invalid=lexile_invalid,
            ar_irregular=ar_irregular,
            lexile_todo=lexile_todo,
        )

    def _active_quiz_subq(self):
        return active_quiz_subq(self.db)

    def list_books(
        self,
        page: int,
        page_size: int,
        keyword: str | None,
        ar_pending: bool,
        status: int | None,
        no_cover: bool = False,
        no_audio: bool = False,
        quiz_incomplete: bool = False,
        sort: str | None = None,
        order: str | None = None,
        grade: str | None = None,
        topic: str | None = None,
        ar_band: str | None = None,
        lexile_band: str | None = None,
        lexile_pending: bool = False,
        lexile_invalid: bool = False,
        ar_irregular: bool = False,
        lexile_todo: bool = False,
        deleted: bool = False,
    ):
        q = self._filtered_query(
            keyword,
            ar_pending,
            status,
            no_cover,
            no_audio,
            quiz_incomplete,
            grade=grade,
            topic=topic,
            ar_band=ar_band,
            lexile_band=lexile_band,
            lexile_pending=lexile_pending,
            lexile_invalid=lexile_invalid,
            ar_irregular=ar_irregular,
            lexile_todo=lexile_todo,
            deleted=deleted,
        )

        # P2-7：受控排序；非法 sort/order 静默回默认 id desc
        if sort in SORT_WHITELIST:
            if sort == "copy_count":
                cnt = (
                    self.db.query(BookCopy.book_id, func.count(BookCopy.id).label("cnt"))
                    .filter(BookCopy.is_deleted == 0)
                    .group_by(BookCopy.book_id)
                    .subquery()
                )
                q = q.outerjoin(cnt, cnt.c.book_id == Book.id)
                col = func.coalesce(cnt.c.cnt, 0)
            else:
                col = Book.word_count if sort == "word_count" else Book.id
            q = q.order_by(col.asc() if order == "asc" else col.desc(), Book.id.desc())
        elif lexile_todo:
            # Q7（2026-12-05）：待处理清单**未填优先**（同类内仍按 id desc）。
            # 只在未指定排序时生效——用户显式点了排序就听用户的。
            pending_first = case((or_(Book.lexile.is_(None), Book.lexile == ""), 0), else_=1)
            q = q.order_by(pending_first.asc(), Book.id.desc())
        else:
            q = q.order_by(Book.id.desc())

        total = q.count()
        books = q.offset((page - 1) * page_size).limit(page_size).all()
        counts = self.copy_repo.copy_counts_by_book([b.id for b in books])
        return books, counts, total

    def tab_counts(self, keyword: str | None = None) -> dict[str, int]:
        """C3：7 个 Tab 计数——逐 Tab 复用 _filtered_query 同一筛选构造。

        all = 仅 is_deleted=0（不带 Tab 筛选）；keyword 为搜索条件，各口径一致生效，
        保证计数与用户当前看到的筛选结果一致。
        """

        def n(ar_pending=False, status=None, no_cover=False, no_audio=False, quiz_incomplete=False):
            return self._filtered_query(
                keyword, ar_pending, status, no_cover, no_audio, quiz_incomplete
            ).count()

        return {
            "all": self._filtered_query(keyword, False, None).count(),
            "on": n(status=1),
            "off": n(status=0),
            "ar": n(ar_pending=True),
            "no_cover": n(no_cover=True),
            "no_audio": n(no_audio=True),
            "quiz_incomplete": n(quiz_incomplete=True),
            # 2026-12-04（N3）：「蓝思待配置」Tab 计数——与列表同一口径（lexile 为空）
            "lexile_pending": self._filtered_query(
                keyword, False, None, lexile_pending=True
            ).count(),
            "lexile_invalid": self._filtered_query(
                keyword, False, None, lexile_invalid=True
            ).count(),
            # Q7（2026-12-05）：一个「蓝思待处理」= 未填 + 无法解析（两个子集互斥）
            "lexile_todo": self._filtered_query(keyword, False, None, lexile_todo=True).count(),
            # Q6（2026-12-05）：AR 档位不规范（跨档/超出档位表）
            "ar_irregular": self._filtered_query(keyword, False, None, ar_irregular=True).count(),
            # B-13（2026-12-05）：软删行 Tab（keyword 同样生效，与其它 Tab 同口径）
            "deleted": self._filtered_query(keyword, False, None, deleted=True).count(),
        }

    def get_book(self, book_id: int) -> tuple[Book, list[BookCopy]]:
        book = self.book_repo.get_by_id_or_raise(book_id)
        copies = self.copy_repo.list_by_book(book_id)
        return book, copies

    def list_miniapp_books(
        self,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
        grade: str | None = None,
        topic: str | None = None,
        ar_min: float | None = None,
        ar_max: float | None = None,
        ar_band: str | None = None,
        lexile_band: str | None = None,
        has_audio: bool = False,
        sort: str = "newest",
    ) -> tuple[int, list[Book]]:
        """书城列表（2000 本规模检索）：筛选/排序/分页（A-1/T6 下沉）。

        2026-12-04（N4）：AR 范围改用**有效范围**（`ar_min/ar_max`，存量回退 `ar_level`）并与
        所选区间按**重叠**判定——原实现直接 `CAST(ar_level)`，215 之后只写范围的新书全是 NULL，
        会被范围筛选整体漏掉。单值书的行为与旧实现完全一致（见 `book_filters.ar_range_condition`）。
        """
        from backend.domain.catalog.book_filters import ar_max_expr, ar_min_expr

        q = self.db.query(Book).filter(Book.is_deleted == 0, Book.status == Book.STATUS_ON)
        if keyword:
            like = f"%{escape_like(keyword)}%"
            q = q.filter(Book.title.like(like, escape="\\") | Book.author.like(like, escape="\\"))
        if grade:
            q = q.filter(Book.grade == grade)
        if topic:
            q = q.filter(Book.topic == topic)
        min_expr, max_expr = ar_min_expr(), ar_max_expr()
        if ar_min is not None:
            q = q.filter(max_expr >= ar_min)
        if ar_max is not None:
            # 产品口径（docs/23 §三，2026-10-27）：左闭右开 [lo, hi)——AR 2.0/3.0/4.0
            # 只落唯一一档（原 `<=` 双闭会让边界书同时出现在相邻两档）。
            q = q.filter(min_expr < ar_max)
        if ar_band or lexile_band:
            # N6 批 B：档位筛选与管理端同一实现（AR 精确档 / 蓝思重叠档），别再各写一套
            from backend.domain.catalog.book_filters import apply_book_filters

            q = apply_book_filters(q, self.db, ar_band=ar_band, lexile_band=lexile_band)
        if has_audio:
            q = q.filter(Book.audio_path.isnot(None))
        order = {
            "ar_asc": min_expr.asc(),
            "ar_desc": min_expr.desc(),
            "words_asc": Book.word_count.asc(),
            "words_desc": Book.word_count.desc(),
        }.get(sort, Book.id.desc())
        total = q.count()
        books = q.order_by(order).offset((page - 1) * page_size).limit(page_size).all()
        return total, books

    def get_book_public(self, book_id: int) -> Book | None:
        """公开书目查询（详情/音频/封面共用，A-1/T6 下沉）。"""
        return self.db.query(Book).filter(Book.id == book_id, Book.is_deleted == 0).first()

    def create_book(self, admin, req: BookCreateRequest) -> Book:
        isbn = clean_isbn(req.isbn)
        revived = None
        if isbn:
            if not ISBN_RE.match(isbn):
                raise ValidationError(f"ISBN 格式不正确: {isbn}")
            if self.book_repo.get_by_isbn(isbn):
                raise ConflictError(f"ISBN {isbn} 已存在（补货请走副本管理增加副本）")
            # P1-4（2026-10-18 第七十五批）：`ix_books_isbn` 是**单列唯一索引（不含 is_deleted）**，
            # 而 `get_by_isbn` 自动过滤软删行 → 软删书目后再入同号必撞 1062（探针实测 → 裸 500）。
            # 与 `parents.phone`（P2-6 同形缺陷）同法处置：按"同一 ISBN = 同一本书"就地**复活**那一行。
            # 行锁保证两个馆员同时入库同号时串行（后到者先撞上面的 ConflictError，不会并发复活）。
            revived = self.book_repo.get_by_isbn_including_deleted(isbn, for_update=True)
        book = revived if revived is not None else Book(internal_code=None)
        if revived is not None:
            book.is_deleted = 0
            # B-13（2026-12-05）：软删不再物理删媒体，复活时不能一律清路径——文件还在就保留
            # （同一 ISBN = 同一本书，封面/音频仍有效）；只有文件真没了才清空，避免坏链接骗过
            # D1 上架完整性五检（`_onboarding_missing` 只判字段非空）。口径与 `restore.py` 共用。
            from backend.common.media_paths import media_exists

            if book.cover_path and not media_exists(book.cover_path):
                book.cover_path = None
            if book.audio_path and not media_exists(book.audio_path):
                book.audio_path = None
                book.audio_duration_seconds = None
        book.isbn = isbn or None
        book.title = req.title.strip()
        book.author = req.author.strip()
        book.word_count = req.word_count
        # 新书按范围入库；只有旧客户端仍提交单值 ar_level（存量兼容）
        book.ar_min = req.ar_min
        book.ar_max = req.ar_max
        book.ar_level = None if req.ar_min is not None else req.ar_level
        book.lexile = req.lexile
        parsed_lexile = parse_lexile(req.lexile)
        book.lexile_min, book.lexile_max = parsed_lexile if parsed_lexile else (None, None)
        book.lexile_status = 1 if req.lexile and parsed_lexile is None else 0
        book.topic = req.topic
        book.grade = req.grade
        book.description = req.description
        # D1：新书一律下架入库——完善封面/音频/AR/测验后再上架（复活走同一口径）
        book.status = Book.STATUS_OFF
        if revived is not None:
            self.book_repo.update(book)
        else:
            self.book_repo.create(book)
        next_seq = self._max_copy_seq(book) + 1
        # P2-20（2026-10-17 第六十九批·大审查）：副本码 = `C{ISBN 后 8 位}-序号`，而
        # `uq_copy_code` 是**全局唯一**——ISBN 前缀录错（978… vs 970…）且后 8 位相同时，
        # 这里原先直接撞索引 → 500。与 `add_copies` 同款兜底：回滚并转业务异常（禁止裸 500）。
        from sqlalchemy.exc import IntegrityError

        try:
            for i in range(req.copy_count):
                self.copy_repo.create(
                    BookCopy(
                        book_id=book.id, copy_code=self.copy_repo.next_copy_code(book, next_seq + i)
                    )
                )
        except IntegrityError:
            self.db.rollback()
            raise ConflictError(
                f"副本编码冲突：《{req.title}》的副本码由 ISBN 后 8 位生成，与已有书目相撞"
                "——请核对 ISBN 是否录错（前缀不同但后 8 位相同的书会撞码）"
            ) from None
        self._audit(admin, "book.create", str(book.id), {"title": book.title, "isbn": isbn})
        self.db.commit()
        return book

    def update_book(self, admin, book_id: int, req: BookUpdateRequest) -> Book:
        book = self.book_repo.get_by_id_or_raise(book_id)
        old = {
            "title": book.title,
            "word_count": book.word_count,
            "ar_level": book.ar_level,
            "isbn": book.isbn,
        }
        # ISBN 可改号（第一百九十七批起**不可清空**）：清洗 + 校验格式 + 唯一性（不含自己）。
        # 2026-12-04（B-27 修复）：`isbn=None` 只表示“本次未提供”，**不得把原 ISBN 清空**
        # （此前 null 绕过守卫后走到 `new_isbn != book.isbn` 把 ISBN 置 None，实测可清空）；
        # 清空意图（空串）仍由下面的守卫明确 422。
        if req.isbn is not None:
            new_isbn = clean_isbn(req.isbn) or None
            if new_isbn is None:
                raise ValidationError(
                    "ISBN 必须保留（系统不再自动生成内部编号）：如需更正请直接填新 ISBN"
                )
            if new_isbn != book.isbn:
                if new_isbn and not ISBN_RE.match(new_isbn):
                    raise ValidationError(f"ISBN 格式不正确: {new_isbn}")
                if new_isbn and self.book_repo.get_by_isbn(new_isbn):
                    raise ConflictError(f"ISBN {new_isbn} 已存在（补货请走副本管理增加副本）")
                # P1-4 对偶面（2026-10-18 第七十五批）：软删书目仍占用单列唯一索引 →
                # 改号改到它头上原先同样撞 1062。此处**如实报错、不复活**："改号"不该顺手把
                # 另一本书拉回在架池；要恢复那本书，请用该 ISBN 走**新建**（新建 = 复活原行）。
                ghost = self.book_repo.get_by_isbn_including_deleted(new_isbn) if new_isbn else None
                if ghost is not None and ghost.id != book.id:
                    raise ConflictError(
                        f"ISBN {new_isbn} 属于一本已删除的书目（《{ghost.title}》，id={ghost.id}）"
                        "——请改用其他 ISBN；若确要恢复该书目，请用该 ISBN 新建（会复活原行）"
                    )
            book.isbn = new_isbn
        book.title = req.title.strip()
        book.author = req.author.strip()
        book.word_count = req.word_count
        # 2026-12-04：AR 改为“档位范围”；旧客户端仍只发 ar_level（单值）——两条路径互斥。
        range_given = "ar_min" in req.model_fields_set or "ar_max" in req.model_fields_set
        if range_given:
            book.ar_min = req.ar_min
            book.ar_max = req.ar_max
            if req.ar_min is not None:
                # 新书按范围入库；老版本小程序读的 ar_level 不再填（避免 CAST("0-0.9")→0）
                book.ar_level = None
        else:
            # C24：空串规范为 NULL（保证「AR 待配置」筛选 ar_level IS NULL 命中）
            book.ar_level = (req.ar_level or "").strip() or None
            if book.ar_level:
                book.ar_min = None
                book.ar_max = None
        if "lexile" in req.model_fields_set:
            book.lexile = req.lexile
            parsed = parse_lexile(req.lexile)
            book.lexile_min, book.lexile_max = parsed if parsed else (None, None)
            book.lexile_status = 1 if req.lexile and parsed is None else 0
        book.topic = req.topic
        book.grade = req.grade
        book.description = req.description
        self.book_repo.update(book)
        self._audit(
            admin,
            "book.update",
            str(book.id),
            {
                "old": old,
                "new": {
                    "title": book.title,
                    "word_count": book.word_count,
                    "ar_level": book.ar_level,
                    "isbn": book.isbn,
                },
            },
        )
        self.db.commit()
        return book

    def delete_book(self, admin, book_id: int) -> None:
        """软删书目（仅无在借副本时允许）。

        B-13（2026-12-05）：**不再物理删除封面/音频**——软删必须可逆（`POST /books/{id}/restore`）。
        残留文件由既有「媒体体检 / 孤儿盘点」按需处理；审计 detail 明确 media_retained。
        """
        # P1-02（2026-12-09）：先锁 Book，再读借阅/预约计数——
        # 借书/预约/核销都按 `Child → Book → Reservation → Copy` 先拿这把锁。
        book = require_book_for_update(self.db, book_id)
        borrowed = (
            self.db.query(BookCopy)
            .filter(BookCopy.book_id == book_id, BookCopy.status == BookCopy.STATUS_BORROWED)
            .count()
        )
        if borrowed:
            raise ConflictError(f"该书目存在 {borrowed} 本借出中副本，请先归还再删除")
        # P1-01（2026-12-09 专家审计）：**不能只看副本状态**。报损/遗失会把副本改成
        # maintenance/lost 且明确"不动在借记录"——只数 `copies.borrowed` 会漏掉
        # "副本已报损、借阅仍 active/overdue"的书，删掉后还书与赔偿义务一起消失。
        from backend.domain.catalog.borrow_guards import count_open_borrows

        open_borrows = count_open_borrows(self.db, book_id)
        if open_borrows:
            raise ConflictError(
                f"该书目存在 {open_borrows} 笔未结清借阅（在借/逾期），请先归还或结案再删除"
            )
        # 2026-10-12 审查 P2（T8）：**有活跃预约的书不许删**。原先只拦"借出中"，
        # 删掉之后预约成孤儿：孩子端看不到书、到店核销报"ISBN 未入库"、额度还被占最多 72h。
        from backend.domain.reading.models import Reservation

        reserved = (
            self.db.query(Reservation)
            .filter(
                Reservation.book_id == book_id,
                Reservation.status == Reservation.STATUS_ACTIVE,
                Reservation.is_deleted == 0,
            )
            .count()
        )
        if reserved:
            raise ConflictError(f"该书目有 {reserved} 个进行中的预约，请先处理预约再删除")
        book.is_deleted = 1
        self.book_repo.update(book)
        self._audit(
            admin,
            "book.delete",
            str(book.id),
            {
                "title": book.title,
                "isbn": book.isbn,
                "internal_code": book.internal_code,
                "media_retained": True,
            },
        )
        self.db.commit()

    def batch_delete_books(self, admin, book_ids: list[int]) -> dict:
        """Batch soft-delete books; delegate per-book delete_book checks."""
        success = 0
        errors: list[str] = []
        for book_id in book_ids:
            try:
                self.delete_book(admin, book_id)
                success += 1
            except Exception as exc:
                errors.append(f"ID {book_id}: {exc}")
        return {"success": success, "failed": len(errors), "errors": errors[:50]}

    def batch_toggle_status(self, admin, book_ids: list[int], status: int) -> dict:
        """Batch set book status to on (1) or off (0). D1：目标上架逐本校验，失败进明细（部分成功）。"""
        success = 0
        errors: list[str] = []
        for book_id in book_ids:
            try:
                book = require_book_for_update(self.db, book_id)
                if status == 1:
                    self._assert_can_onboard(book)
                book.status = status
                self.book_repo.update(book)
                self._audit(
                    admin,
                    "book.batch_toggle_status",
                    str(book.id),
                    {"new_status": status},
                )
                self.db.commit()
                success += 1
            except Exception as exc:
                errors.append(f"ID {book_id}: {exc}")
        return {"success": success, "failed": len(errors), "errors": errors[:50]}

    def _onboarding_missing(self, book: Book) -> list[str]:
        """D1：上架完整性五项检查——封面/音频/AR/词数≥1/启用测验题≥5，返回中文缺失清单。"""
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
        active = (
            self.db.query(func.count(QuizQuestion.id))
            .filter(
                QuizQuestion.book_id == book.id,
                QuizQuestion.is_deleted == 0,
                QuizQuestion.is_active == 1,
            )
            .scalar()
        )
        if active < 5:
            missing.append(f"未满 5 道测验题（当前 {active} 道）")
        return missing

    def _assert_can_onboard(self, book: Book) -> None:
        """D1：上架拦截。配置 book_onboarding_check=false 时跳过（演示/特殊场景）。"""
        from backend.common.config_service import ConfigService

        if ConfigService(self.db).get_value("book_onboarding_check", "true").lower() != "true":
            return
        missing = self._onboarding_missing(book)
        if missing:
            raise ConflictError(f"无法上架：《{book.title}》{'、'.join(missing)}")

    def get_onboarding_missing(self, book_id: int) -> list[str]:
        """D1：详情接口缺失清单——仅下架态计算，上架态恒空。"""
        book = self.book_repo.get_by_id_or_raise(book_id)
        if book.status != Book.STATUS_OFF:
            return []
        return self._onboarding_missing(book)

    def add_copies(self, admin, book_id: int, count: int) -> list[BookCopy]:
        from sqlalchemy.exc import IntegrityError

        book = self.book_repo.get_by_id_or_raise(book_id)
        next_seq = self._max_copy_seq(book) + 1
        created = [
            BookCopy(book_id=book.id, copy_code=self.copy_repo.next_copy_code(book, next_seq + i))
            for i in range(count)
        ]
        try:
            self.copy_repo.bulk_create(created)
        except IntegrityError:
            # P2-10：并发下撞 uq_copy_code → 回滚并转业务异常（禁止裸 500）
            self.db.rollback()
            raise ConflictError("副本编码冲突（可能他人正在操作此书），请重试") from None
        self._audit(admin, "book.add_copies", str(book.id), {"added": count})
        self.db.commit()
        return created

    def toggle_status(self, admin, book_id: int) -> Book:
        """上下架切换。下架影响：隐藏/禁借/停音频/禁新测验；已借仍可还；词数不回收。
        D1：下架→上架方向做完整性校验（开关 book_onboarding_check 可关）；上架→下架不校验。"""
        # P1-02：与借书/预约共享 Book 行锁（锁序 Child → Book → Reservation → Copy）
        book = require_book_for_update(self.db, book_id)
        if book.status == Book.STATUS_OFF:
            self._assert_can_onboard(book)
        book.status = Book.STATUS_OFF if book.status == Book.STATUS_ON else Book.STATUS_ON
        self.book_repo.update(book)
        self._audit(admin, "book.toggle_status", str(book.id), {"new_status": book.status})
        self.db.commit()
        return book

    def _active_borrow_of(self, copy_id: int):
        """该副本当前的活跃借阅记录（ACTIVE/OVERDUE）。"""
        from backend.domain.circulation.models import BorrowRecord

        return (
            self.db.query(BorrowRecord)
            .filter(
                BorrowRecord.copy_id == copy_id,
                BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
                BorrowRecord.is_deleted == 0,
            )
            .first()
        )

    def update_copy_status(self, admin, copy_id: int, new_status: str, reason: str) -> BookCopy:
        copy = self.copy_repo.get_by_id_or_raise(copy_id)
        # 第四轮大审查 P1-9/P2-7（2026-10-17）：**收窄到运维安全子集**——`borrowed`（借出）与
        # `reserved`（预约锁定）是**业务动线置位**的状态，不能由这个管理端接口手工写：
        # ① `reserved→borrowed` 不触预约善后 → 预约单仍 active（家长端仍显示"预约中"、
        #    占独立预约上限），家长到店核销必 409，而且 2026-10-15 P1 #8 对
        #    `reserved→available` 的修复被这条边绕过；
        # ② `available→borrowed` 造出**无借阅记录的"已借出"副本**——借还台拒收（只收 available）、
        #    `return_book` 报"该副本没有进行中的借阅"，仪表盘却算作已借出。
        # 前端下拉早就只给安全子集（`BookDetail.tsx` 的 `COPY_STATUS_TRANSITIONS`），但 API 面不设防
        # （curl 即可）；"释放锁定"（reserved→available）不受影响，仍是允许的运维动作。
        if new_status in (BookCopy.STATUS_BORROWED, BookCopy.STATUS_RESERVED):
            raise ValidationError(
                f"副本的「{'已借出' if new_status == BookCopy.STATUS_BORROWED else '预约锁定'}」由借阅/预约流程置位，"
                "不能手工修改（借出请走借还台；锁定请走预约；释放锁定可以把它改回在馆）"
            )
        if not copy.can_transition(new_status):
            raise ValidationError(
                f"副本状态不允许从 {copy.status} 变更为 {new_status}（转移矩阵拦截）"
            )
        # 2026-10-12 拍板（P5）：**正在被借出的副本不许直接改状态**——它拿在某个孩子手里，
        # 随手改成"在馆"会让系统以为书是空的、被再借一次（同一副本两条在借记录，之后还书还错人）。
        # 要改先还书；书在家长手上损坏/丢失走「报损·遗失」（下方 report_copy_damage）。
        active = self._active_borrow_of(copy_id)
        if active is not None and new_status != BookCopy.STATUS_BORROWED:
            raise ConflictError(
                f"该副本正被借出（借阅记录 #{active.id}），不能直接改状态："
                "请先办理还书；若书在家长手上损坏或丢失，请用「报损·遗失」登记"
            )
        old = copy.status
        if new_status in (BookCopy.STATUS_MAINTENANCE, BookCopy.STATUS_LOST):
            # G5：本册退场可能牵连活跃预约（PRD §5.5 换锁 / 转异常）。**必须在写 copy.status 之前**
            # 调用——本函数取锁顺序为 Reservation → copy，与核销/取消/超时释放同向（见模块头锁序）。
            handle_copy_unavailable(self.db, copy, reason=f"副本状态改为{new_status}", admin=admin)
        elif new_status == BookCopy.STATUS_AVAILABLE and old == BookCopy.STATUS_RESERVED:
            # P1 #8（2026-10-15 大审查，亲验）：管理端「释放锁定」（reserved→available）此前**只掐副本、
            # 不动预约单**——预约单仍 active（家长端仍显示"预约中"、占独立预约上限），副本却已能被
            # 任何孩子借走；该家长到店核销必 409，只能取消重约。与"副本退场"是同一个善后：
            # 有同书其他在馆副本 → 改锁那册；没有 → 转异常 + 通知家长 + 馆员待办（名额同时释放）。
            handle_copy_unavailable(
                self.db,
                copy,
                reason="馆员释放锁定（副本转为可借）",
                admin=admin,
                cause="原预约占用的副本已被馆员释放为可借",
            )
        # 第四轮大审查 P2-8（2026-10-17）：终局写入改**条件 UPDATE**（CAS）——上面那道"在借禁改"
        # 守卫是快照读，与并发 `borrow()`（会锁副本行并提交 `borrowed`）之间存在 TOCTOU：
        # 原先无条件覆盖写会把刚借出的副本再改成维护/遗失（孩子手里有书、系统以为书已退场，
        # 且这条路径**不写赔偿待办**）。CAS 后并发改动 → rowcount=0 → 显式 409（不是静默覆盖）。
        # 为什么不用行锁：本函数在写状态前要调预约善后漏斗（内部锁序 Reservation → alt copy），
        # 先锁副本会让锁序变成 copy → Reservation，与漏斗反向 → 自己造 AB-BA 死锁（详见 docs/09 第六十七轮）。
        moved = (
            self.db.query(BookCopy)
            .filter(BookCopy.id == copy_id, BookCopy.status == old)
            .update({BookCopy.status: new_status}, synchronize_session=False)
        )
        if not moved:
            self.db.rollback()
            raise ConflictError("副本状态已被并发修改，请刷新后重试")
        self.db.expire(copy)
        self._audit(
            admin,
            "copy.status",
            str(copy.id),
            {"old": old, "new": new_status, "copy_code": copy.copy_code},
            reason,
            target_type="book_copy",
        )
        self.db.commit()
        return copy

    def report_copy_damage(self, admin, copy_id: int, *, kind: str, reason: str) -> BookCopy:
        """报损·遗失（2026-10-12 拍板 P5）：书在家长手上出事时登记。

        与"改状态"的区别：**不动在借记录**（孩子照常还书/结案），只把副本标成维护中/遗失
        并生成一条**赔偿待办**给运营（赔偿按 PRD §3.6 从押金扣或记待结清）。
        待办实现与「还书带损」共用 `damage_ops.notify_compensation_todo`（P2 #14 口径统一）。
        """
        from backend.domain.catalog.damage_ops import notify_compensation_todo

        if kind not in ("damage", "lost"):
            raise ValidationError("报损类型不合法（damage=损坏 / lost=遗失）")
        copy = self.copy_repo.get_by_id_or_raise(copy_id)
        target = BookCopy.STATUS_LOST if kind == "lost" else BookCopy.STATUS_MAINTENANCE
        if copy.status == target:
            raise ValidationError("该副本已是此状态，无需重复登记")
        active = self._active_borrow_of(copy_id)
        old = copy.status
        # G5：报损同样让副本退场——先走预约善后（换锁/转异常），再落本册状态（锁序 Reservation → copy）
        handle_copy_unavailable(self.db, copy, reason=f"报损:{reason}", admin=admin)
        # 第四轮大审查 P2-8（2026-10-17）：与 `update_copy_status` 同一处置——终局写改用**条件 UPDATE**
        # （CAS）。报损路径同样有"快照读守卫 + 无条件覆盖写"的 TOCTOU：并发借出（拿 copy 行锁并提交
        # `borrowed`）之后，这里会把副本直接改成维护/遗失，而借阅记录还在 → 孩子手里有书、系统以为书已退场。
        moved = (
            self.db.query(BookCopy)
            .filter(BookCopy.id == copy_id, BookCopy.status == old)
            .update({BookCopy.status: target}, synchronize_session=False)
        )
        if not moved:
            self.db.rollback()
            raise ConflictError("副本状态已被并发修改，请刷新后重试")
        self.db.expire(copy)
        notify_compensation_todo(
            self.db,
            copy,
            kind=kind,
            reason=reason,
            admin=admin,
            child_id=active.child_id if active is not None else None,
            # 幂等键（P1-3）：同一册 + 同一性质算同一次（不同册/不同性质必各提醒一条）
            event_key=f"copy:{copy.id}:{kind}",
        )
        self._audit(
            admin,
            "copy.report_damage",
            str(copy.id),
            {"old": old, "new": target, "kind": kind, "copy_code": copy.copy_code},
            reason,
            target_type="book_copy",
        )
        self.db.commit()
        return copy

    def upload_cover(self, admin, book_id: int, data: bytes, ext: str) -> Book:
        """封面上传：统一走图片管线（EXIF 摆正 + 长边限幅 + JPEG），路径 cover/{isbn前4}/{code}_{token}.jpg。
        R2：旧文件只在 commit 成功后删除（对齐 delete_book），防 DB 指向已删文件。"""
        book = self.book_repo.get_by_id_or_raise(book_id)
        from backend.common.file_storage import (
            read_image_policy,
            remove_book_media,
            save_cover_jpg,
        )

        old = book.cover_path
        book.cover_path = save_cover_jpg(book, data, ext, read_image_policy(self.db, "cover"))
        self.book_repo.update(book)
        self._audit(admin, "book.cover", str(book.id), {"path": book.cover_path})
        self.db.commit()
        if old and old != book.cover_path:
            remove_book_media(old, None)
        return book

    def upload_audio_stream(self, admin, book_id: int, upload, filename: str) -> Book:
        """流式接收上传 → 临时文件 → 转码入库（临时文件成败都删）。

        Router 层不落 try/finally（架构关），编排收在服务层。
        """
        from backend.common.file_storage import discard_temp_file, stage_upload_to_temp

        tmp = stage_upload_to_temp(upload)
        try:
            return self.upload_audio(admin, book_id, tmp, filename)
        finally:
            discard_temp_file(tmp)

    def upload_audio(self, admin, book_id: int, src_path: str, filename: str) -> Book:
        """音频上传：**服务端转码**成 64kbps 单声道 MP3 后入库（2026-12-03 甲方口径）。

        - 不按体积拦截：源文件由路由流式落到临时文件，只留转码产物（1 小时约 28MB）；
        - 输入格式放宽（mp3/m4a/aac/wav/flac/ogg/opus/wma），输出恒为 MP3；
        - R2：旧文件只在 commit 成功后删除（对齐 delete_book），防 DB 指向已删文件。
        """
        from backend.common.config_service import ConfigService
        from backend.common.file_storage import remove_book_media, save_audio_mp3

        book = self.book_repo.get_by_id_or_raise(book_id)
        bitrate = ConfigService(self.db).get_int("audio_transcode_bitrate_kbps", 64)
        old = book.audio_path
        book.audio_path, duration = save_audio_mp3(book, src_path, filename, bitrate_kbps=bitrate)
        book.audio_duration_seconds = duration
        self.book_repo.update(book)
        self._audit(
            admin, "book.audio", str(book.id), {"path": book.audio_path, "duration": duration}
        )
        self.db.commit()
        if old and old != book.audio_path:
            remove_book_media(None, old)
        return book


# QuizQuestionService 已迁至 quiz_service.py（第六十九批：service.py 触 800 行上限）——
# 保持 re-export，router 等既有 import 路径不变。
# 导入模板生成已迁至 import_template.py（2026-12-04：service.py 触 800 行上限）——
# 保持 re-export，router 等既有 import 路径不变。
from backend.domain.catalog.import_template import (  # noqa: E402,F401
    IMPORT_TEMPLATE_HEADERS,
    build_import_template,
)
from backend.domain.catalog.quiz_service import QuizQuestionService  # noqa: E402,F401
