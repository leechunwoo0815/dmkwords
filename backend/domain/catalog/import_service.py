# backend/domain/catalog/import_service.py — Excel 批量导入（R-316 / V1.1 §4.3）
"""逐行校验：错误行报"第 N 行：原因"，不影响其他行；同 ISBN = 增副本不重建书目。"""

from __future__ import annotations

import io
import unicodedata

from openpyxl import load_workbook
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.domain.catalog.audit_events import publish_audit
from backend.domain.catalog.constants import (
    GRADE_OPTIONS,
    ISBN_RE,
    TOPIC_OPTIONS,
    clean_isbn,
)
from backend.domain.catalog.difficulty import (
    AR_BAND_LABELS,
    LEXILE_AR_OPTIONS,
    LEXILE_BAND_LABELS,
    LEXILE_TO_AR,
    clean_lexile,
    find_ar_band,
    find_lexile_band,
)
from backend.domain.catalog.models import Book, BookCopy
from backend.domain.catalog.repository import BookCopyRepository, BookRepository
from backend.domain.catalog.schemas import AR_LEVEL_MAX, AR_LEVEL_RE

# 2026-12-04：模板改 9 列（AR范围/蓝思值）。导入**按表头名识别列**，认不出时回退旧 8 列位置解析，
# 保证客户历史文件仍能导；旧文件里的单值 AR（如 3.5）沿用旧规则，新模板才强制 8 档。
HEADER = ["ISBN", "书名", "作者", "AR范围", "蓝思值", "总词数", "主题", "适读阶段", "副本数"]

_HEADER_ALIASES: dict[str, set[str]] = {
    "isbn": {"isbn"},
    "title": {"书名"},
    "author": {"作者"},
    "ar": {"ar范围", "ar值", "ar"},
    "lexile": {"蓝思值", "蓝思", "lexile"},
    "word_count": {"总词数", "词数"},
    "topic": {"主题"},
    "grade": {"适读阶段", "年级"},
    "copies": {"副本数", "副本数量"},
}
_POSITIONAL_FIELDS = ["isbn", "title", "author", "ar", "word_count", "topic", "grade", "copies"]


def _norm_header(value) -> str:
    """表头归一：全角→半角、去空白、去必填星号、转小写。"""
    text = unicodedata.normalize("NFKC", str(value or "")).strip().lower()
    return text.rstrip("*").strip()


def _header_map(header_row) -> dict[str, int] | None:
    """表头 → 列下标；认不出关键列时返回 None（调用方回退旧位置解析）。"""
    mapping: dict[str, int] = {}
    for idx, cell in enumerate(header_row or ()):
        key = _norm_header(cell)
        if not key:
            continue
        for field, aliases in _HEADER_ALIASES.items():
            if key in aliases and field not in mapping:
                mapping[field] = idx
    if not {"isbn", "title", "word_count"} <= mapping.keys():
        return None
    return mapping


# ---- 解压炸弹闸（第八轮审查 P2-20）----
# .xlsx 是 zip 容器：**上传体积闸（10MB）拦不住解压后的体量**——10MB 的 xlsx 可以解压出
# GB 级（zip bomb 族），而 openpyxl 要在内存里解析它 → 单进程 uvicorn OOM = 整站不可用。
# 判据三条（元数据先看 + 真解压一遍带计数，后者才防得住"中央目录里谎报尺寸"的构造包）。
MAX_ZIP_ENTRIES = 2000  # 正常 xlsx 是 10~30 个条目（sheet/样式/共享字符串）
MAX_ZIP_TOTAL_BYTES = 200 * 1024 * 1024  # 解压后总字节上限
MAX_ZIP_ENTRY_BYTES = 100 * 1024 * 1024  # 单条目上限
MAX_ZIP_RATIO = 200  # 单条目压缩比上限（正常 xlsx 是 5~20 倍）
MAX_IMPORT_ROWS = 20000  # 数据行上限（一本一行；全馆藏书量级远小于它）


def assert_safe_xlsx(file_bytes: bytes) -> None:
    """解压前/中验"这个 zip 会不会撑爆内存"（P2-20）。

    为什么不是只看 `ZipInfo.file_size`：那读的是**中央目录里的自报尺寸**，构造包可以谎报小、
    实际解压大。所以这里**真的解压一遍**（1MB 一块流式读），边解压边计数，超限立即中断——
    内存峰值只有 1MB，不管压缩包怎么构造。
    """
    from zipfile import BadZipFile, ZipFile

    from backend.common.exceptions import ValidationError

    try:
        with ZipFile(io.BytesIO(file_bytes)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise ValidationError(
                    f"文件内部条目过多（{len(infos)} > {MAX_ZIP_ENTRIES}），不是正常的 Excel"
                )
            total = 0
            for info in infos:
                if info.compress_size and info.file_size > info.compress_size * MAX_ZIP_RATIO:
                    raise ValidationError(
                        f"文件内部压缩比异常（{info.filename}：{info.file_size}B 来自 "
                        f"{info.compress_size}B）——疑似解压炸弹，拒绝处理"
                    )
                read = 0
                with zf.open(info) as fh:
                    while True:
                        chunk = fh.read(1024 * 1024)
                        if not chunk:
                            break
                        read += len(chunk)
                        total += len(chunk)
                        if read > MAX_ZIP_ENTRY_BYTES or total > MAX_ZIP_TOTAL_BYTES:
                            raise ValidationError("文件解压后体积超限（疑似解压炸弹），拒绝处理")
    except BadZipFile as e:
        raise ValidationError("文件不是有效的 Excel（.xlsx）") from e


def _cell_str(v) -> str:
    if v is None:
        return ""
    return str(v).strip()


def _max_copy_seq(copy_repo: BookCopyRepository, book: Book) -> int:
    prefix = f"C{(book.isbn or book.internal_code or 'BK')[-8:]}-"
    codes = [
        c
        for (c,) in copy_repo.db.query(BookCopy.copy_code).filter(BookCopy.book_id == book.id).all()
    ]
    best = 0
    for code in codes:
        if code and code.startswith(prefix):
            try:
                best = max(best, int(code[len(prefix) :]))
            except ValueError:
                continue
    return best


def import_books(db: Session, admin, file_bytes: bytes) -> dict:
    """返回 {total, success, failed, errors: ["第N行: 原因"]}。"""
    assert_safe_xlsx(file_bytes)  # P2-20：解压炸弹闸（在 openpyxl 解析之前）
    wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    ws = wb.active
    book_repo = BookRepository(db)
    copy_repo = BookCopyRepository(db)

    errors: list[str] = []
    success = 0
    row_num = 0
    created_books: list[dict] = []
    added_copies: list[dict] = []

    # 2026-12-04：按表头名识别列（客户模板插了 AR范围/蓝思值 两列，按位置解析会整体错位）；
    # 认不出表头时回退旧 8 列位置解析（历史文件与既有测试不受影响）。
    header_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), ())
    mapping = _header_map(header_row)
    use_header = mapping is not None
    band_mode = bool(
        use_header and "ar" in mapping and _norm_header(header_row[mapping["ar"]]) == "ar范围"
    )

    def cell(row, field: str, default: str = "") -> str:
        if use_header:
            idx = mapping.get(field)
            if idx is None or idx >= len(row):
                return default
            return _cell_str(row[idx])
        pos = _POSITIONAL_FIELDS.index(field)
        return _cell_str(row[pos]) if len(row) > pos else default

    for row in ws.iter_rows(min_row=2, values_only=True):
        row_num += 1
        # P2-20：行数上限（解压闸之外的第二道）——行数无上限时，一份"合法尺寸但几十万行"
        # 的表会把导入拖成小时级（每行一次 ISBN 查重 + 落库），期间占着管理员请求与连接。
        # 到限**如实报**（已导入的部分保留、明确告知从第几行起没导），不静默截断。
        if row_num > MAX_IMPORT_ROWS:
            errors.append(
                f"第{row_num}行起：超出行数上限（{MAX_IMPORT_ROWS} 行），已停止导入"
                f"——请拆分文件后分批导入"
            )
            break
        if not any(_cell_str(c) for c in row):
            continue  # 跳过空行
        isbn = cell(row, "isbn")
        title = cell(row, "title")
        author = cell(row, "author")
        ar = cell(row, "ar")
        lexile_raw = cell(row, "lexile")
        word_count = cell(row, "word_count")
        topic = cell(row, "topic")
        grade = cell(row, "grade")
        copies = cell(row, "copies", "1")

        # ---- 行级校验 ----
        raw_isbn = isbn
        # 第一百九十七批：统一清洗（全角→半角后只保留 0-9/X）。Excel 里常见 `'2000000000022`
        # （文本标记）/「ISBN 978-0-545-58288-9 (pbk)」这类写法，按纯字符提取后再校验。
        isbn = clean_isbn(isbn)
        if not title:
            errors.append(f"第{row_num}行: 书名不能为空")
            continue
        # G17（2026-10-15 第六十一批）：PRD §4.3「没有 ISBN 的书（极少数）：支持录入，系统自动生成
        # 内部编号，但**只能后台单本录入，不走 Excel**」。此前这里对空 ISBN 照建书目（internal_code=LOCAL-…），
        # 与 PRD 相反——且无 ISBN 行**没有去重依据**，批量导入必然产出一堆认不出来的重书。
        if not isbn:
            errors.append(f"第{row_num}行: ISBN 必填（系统不再自动生成内部编号）")
            continue
        if not ISBN_RE.match(isbn):
            hint = f"，清洗后为 {isbn}" if isbn != raw_isbn else ""
            errors.append(f"第{row_num}行: ISBN 格式不正确（原值 {raw_isbn}{hint}）")
            continue
        # 2026-12-07（批 253）：新模板里 **AR 列可以不填**——
        #   ① 填了蓝思、AR 空 → 按对照表自动带入；
        #   ② `920L-1120L` 跨两个 AR → 必须手选（5.6-6.3 / 6.4-6.9）；
        #   ③ 同时填了 AR 与蓝思 → 必须匹配（运营手滑填错不该静默入库）。
        # 旧文件（表头 AR值 / 位置回退）仍走旧单值规则 → 落 ar_level（存量兼容）。
        ar_min = ar_max = None
        ar_level = None
        lexile = None
        lexile_min = lexile_max = None
        lexile_status = 0
        if lexile_raw:
            band = find_lexile_band(lexile_raw)
            if band is None:
                errors.append(
                    f"第{row_num}行: 蓝思值必须是表内 13 档之一："
                    f"{'/'.join(LEXILE_BAND_LABELS)}（当前 {lexile_raw}）"
                )
                continue
            lexile = clean_lexile(lexile_raw)
            lexile_min, lexile_max = band

        if band_mode:
            ar_band = None
            if ar:
                if find_ar_band(ar) is None:
                    errors.append(
                        f"第{row_num}行: AR范围必须是表内 8 档之一："
                        f"{'/'.join(AR_BAND_LABELS)}（当前 {ar}）"
                    )
                    continue
                ar_band = ar.strip()
            if lexile:
                expected = LEXILE_AR_OPTIONS.get(lexile, (LEXILE_TO_AR[lexile],))
                if ar_band and ar_band not in expected:
                    errors.append(
                        f"第{row_num}行: AR范围与蓝思值不匹配——{lexile} 应选 "
                        f"{'/'.join(expected)}（当前 {ar_band}）"
                    )
                    continue
                if not ar_band:
                    if len(expected) > 1:
                        errors.append(
                            f"第{row_num}行: {lexile} 跨两个 AR，请在 AR范围列选择 "
                            f"{'/'.join(expected)} 之一"
                        )
                        continue
                    ar_band = expected[0]
            if ar_band:
                ar_min, ar_max = find_ar_band(ar_band)
        elif ar:
            if not AR_LEVEL_RE.match(ar):
                errors.append(f"第{row_num}行: AR 值格式不正确（{ar}）")
                continue
            if float(ar) > AR_LEVEL_MAX:
                errors.append(f"第{row_num}行: AR 值超出范围（{ar}），上限 {AR_LEVEL_MAX}")
                continue
            ar_level = ar
        try:
            wc = int(float(word_count)) if word_count else 0
            # P2-12：0 词书目无业务意义（WM7 入账依据），最小 1
            if wc < 1:
                raise ValueError
        except ValueError:
            errors.append(f"第{row_num}行: 总词数必须是正整数")
            continue
        try:
            copy_n = int(float(copies)) if copies else 1
            if copy_n < 1 or copy_n > 99:
                raise ValueError
        except ValueError:
            errors.append(f"第{row_num}行: 副本数量须在 1-99 之间")
            continue
        if grade and grade not in GRADE_OPTIONS:
            errors.append(f"第{row_num}行: 适读阶段不在选项中（{grade}）")
            continue
        # 2026-12-04 甲方裁决：主题只收 8 个标准值（填错整行报错，避免 3000 本出现多种写法）
        if topic and topic not in TOPIC_OPTIONS:
            errors.append(
                f"第{row_num}行: 主题不在标准值内（{topic}），可选：{'/'.join(TOPIC_OPTIONS)}"
            )
            continue

        if isbn:
            existing = book_repo.get_by_isbn(isbn)
            if existing:
                # 同 ISBN = 增副本（V1.1 §4.1）
                seq = _max_copy_seq(copy_repo, existing) + 1
                # P2-20（2026-10-17 第六十九批·大审查）：副本码全局唯一（ISBN 后 8 位），
                # 前缀录错撞码时原先直抛 IntegrityError → 整批 500、**整批结果全丢**。
                # SAVEPOINT 把冲突锁在单行：记一条行级错误，继续处理其余行。
                try:
                    with db.begin_nested():
                        for i in range(copy_n):
                            copy_repo.create(
                                BookCopy(
                                    book_id=existing.id,
                                    copy_code=copy_repo.next_copy_code(existing, seq + i),
                                )
                            )
                except IntegrityError:
                    errors.append(
                        f"第{row_num}行: 副本码冲突（ISBN 后 8 位与已有书目相同）——请核对 ISBN"
                    )
                    continue
                added_copies.append({"isbn": isbn, "added": copy_n})
                success += 1
                continue
            # P1-4 同族（2026-10-18 第七十五批）：`ix_books_isbn` 不含 is_deleted，
            # 软删书目仍占用该 ISBN；上面的 get_by_isbn 过滤软删 → 落到这里建新行会撞 1062。
            # 批量导入是"行级报错"语义：如实点名冲突，让馆员自己决定恢复还是改号（不静默复活）。
            ghost = book_repo.get_by_isbn_including_deleted(isbn)
            if ghost is not None:
                errors.append(
                    f"第{row_num}行: ISBN {isbn} 属于一本已删除的书目（《{ghost.title}》，"
                    f"id={ghost.id}）——请在图书管理里用该 ISBN 新建以恢复，或改用其他 ISBN"
                )
                continue

        book = Book(
            isbn=isbn or None,
            title=title,
            author=author,
            word_count=wc,
            # 新模板落范围；旧文件落单值（两者互斥，见上面的分流）
            ar_level=ar_level,
            ar_min=ar_min,
            ar_max=ar_max,
            lexile=lexile,
            lexile_min=lexile_min,
            lexile_max=lexile_max,
            lexile_status=lexile_status,
            topic=topic,
            grade=grade,
            # D1：导入一律下架入库——馆员逐本完善后再上架
            status=Book.STATUS_OFF,
        )
        # P2-20：新书这一行同样用 SAVEPOINT 隔离（副本码冲突只废掉该行，书目行一并回滚，
        # 不留"没有副本的半本书"，其余行照常导入）。
        try:
            with db.begin_nested():
                book_repo.create(book)
                if not isbn:
                    book.internal_code = f"LOCAL-{book.id:06d}"
                    book_repo.update(book)
                seq = _max_copy_seq(copy_repo, book) + 1
                for i in range(copy_n):
                    copy_repo.create(
                        BookCopy(book_id=book.id, copy_code=copy_repo.next_copy_code(book, seq + i))
                    )
        except IntegrityError:
            errors.append(f"第{row_num}行: 副本码冲突（ISBN 后 8 位与已有书目相同）——请核对 ISBN")
            continue
        created_books.append({"title": title, "isbn": isbn})
        success += 1

    if created_books or added_copies:
        publish_audit(
            db,
            admin=admin,
            action="book.import",
            target_type="book",
            target_id="batch",
            detail={
                "created": len(created_books),
                "copies_added": len(added_copies),
                "failed": len(errors),
            },
            reason="Excel 批量导入",
        )
    db.commit()
    wb.close()
    return {
        "total_rows": row_num,
        "success_count": success,
        "failed_count": len(errors),
        "errors": errors[:50],
    }
