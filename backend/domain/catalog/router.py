# backend/domain/catalog/router.py — 图书资产 API
import io
import os
from datetime import date
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session

from backend.common.media_paths import is_within
from backend.config import get_settings
from backend.database import get_db

if TYPE_CHECKING:
    pass

from backend.common.exceptions import NotFoundError, ValidationError
from backend.domain.catalog.book_filters import options_payload
from backend.domain.catalog.import_service import import_books
from backend.domain.catalog.repository import QuizQuestionRepository
from backend.domain.catalog.schemas import (
    BatchActionResultResponse,
    BatchDeleteRequest,
    BatchToggleStatusRequest,
    BookCreateRequest,
    BookListResponse,
    BookPurgeRequest,
    BookResponse,
    BookUpdateRequest,
    CopyDamageRequest,
    CopyDamageResponse,
    CopyResponse,
    CopyStatusUpdateRequest,
    CopyVoidRequest,
    DifficultyOptionsResponse,
    ImportResultResponse,
    MessageResponse,
    OperationSlotChildItem,
    OperationSlotPreviewResponse,
    OperationSlotResponse,
    OperationSlotUpdateRequest,
    QuizQuestionCreateRequest,
    QuizQuestionResponse,
    QuizQuestionUpdateRequest,
)
from backend.domain.catalog.service import (
    BookService,
    QuizQuestionService,
    build_import_template,
)
from backend.middleware.admin_rbac import (
    require_perm,
    require_perm_or_query_token,
    require_super_admin,
)

router = APIRouter(tags=["catalog"])


@router.get("/books/import-template")
def import_template(admin: Any = Depends(require_perm("book.manage"))):
    """Excel 批量导入模板下载（C8：与 import_books 解析列序一致）。"""
    data = build_import_template()
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": 'attachment; filename="books-import-template.xlsx"',
        },
    )


def _media_response(book, field: str, media_type: str):
    """C25：管理端媒体响应（封面/音频）。路径安全（防目录穿越，参照 reading 端点）。"""
    import os

    from fastapi.responses import FileResponse

    from backend.config import get_settings

    rel = getattr(book, field, None)
    if not rel:
        raise NotFoundError("资源不存在")
    root = os.path.abspath(get_settings().UPLOADS_DIR)
    full = os.path.abspath(os.path.join(root, rel))
    if not is_within(root, full) or not os.path.isfile(full):
        raise NotFoundError("资源不存在")
    return FileResponse(full, media_type=media_type)


def _media_auth(
    request: "Request", token: str = "", db: Session | None = None, ticket: str = ""
) -> None:
    """管理端媒体鉴权（委托 media_auth 模块：Router 不落 try/except 与 HTTPException）。"""
    from backend.domain.catalog.media_auth import authorize_media

    authorize_media(request, token, db, ticket)


def _book_or_404(db: Session, book_id: int):
    from backend.domain.catalog.repository import BookRepository

    book = BookRepository(db).get_by_id_or_raise(book_id)
    return book


@router.get("/books/{book_id}/cover-media")
def book_cover_media(
    book_id: int,
    request: Request,
    token: str = "",
    ticket: str = "",
    db: Session = Depends(get_db),
):
    """封面（管理端 <img> 用；Bearer / 短时票据 / query token 三通道）。"""
    _media_auth(request, token, db, ticket)
    book = _book_or_404(db, book_id)
    return _media_response(book, "cover_path", "image/jpeg")


@router.get("/books/{book_id}/audio-media")
def book_audio_media(
    book_id: int,
    request: Request,
    token: str = "",
    ticket: str = "",
    db: Session = Depends(get_db),
):
    """音频试听（C7 播放器；Bearer / 短时票据 / query token 三通道）。"""
    _media_auth(request, token, db, ticket)
    book = _book_or_404(db, book_id)
    return _media_response(book, "audio_path", "audio/mpeg")


def _to_book_response(
    book,
    copy_count: int,
    question_count: int = 0,
    question_active_count: int = 0,
    missing: list[str] | None = None,
    inherited_copies: list | None = None,
) -> BookResponse:
    return BookResponse(
        id=book.id,
        isbn=book.isbn,
        internal_code=book.internal_code,
        title=book.title,
        author=book.author,
        cover_path=book.cover_path,
        audio_path=book.audio_path,
        audio_duration_seconds=book.audio_duration_seconds,
        word_count=book.word_count,
        ar_level=book.ar_level,
        ar_min=book.ar_min,
        ar_max=book.ar_max,
        lexile=book.lexile,
        lexile_min=book.lexile_min,
        lexile_max=book.lexile_max,
        lexile_status=book.lexile_status,
        topic=book.topic,
        grade=book.grade,
        description=book.description,
        status=book.status,
        create_time=book.create_time,
        deleted_at=book.deleted_at,
        copy_count=copy_count,
        inherited_copies=inherited_copies or [],
        question_count=question_count,
        question_active_count=question_active_count,
        missing=missing or [],
    )


@router.get("/books/difficulty-options", response_model=DifficultyOptionsResponse)
def difficulty_options(admin: Any = Depends(require_perm("book.manage"))):
    """难度档位清单（AR 8 档 / 蓝思 13 档）——**后端唯一下发口**（N4）。

    前端与小程序一律从这里取，不许再抄一份常量：抄一份就必然漂移（`GRADE_OPTIONS` 那种
    前后端各写一遍的历史形态就是反面教材）。档位定义仍在 `difficulty.py`。
    """
    return DifficultyOptionsResponse.model_validate(options_payload())


@router.get("/books", response_model=BookListResponse)
def list_books(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: str | None = Query(None),
    ar_pending: bool = Query(False),
    status: int | None = Query(None),
    no_cover: bool = Query(False),
    no_audio: bool = Query(False),
    quiz_incomplete: bool = Query(False),
    has_cover: bool = Query(False, description="已传封面筛选"),
    has_audio: bool = Query(False, description="已传音频筛选"),
    has_quiz: bool = Query(False, description="已有测验题筛选（至少 1 道启用题）"),
    sort: str | None = Query(None),
    order: str | None = Query(None),
    grade: str | None = Query(None, description="适读阶段（6 档原文）"),
    topic: str | None = Query(None, description="主题（8 值原文）"),
    ar_band: str | None = Query(None, description="AR 档位原文，如 2.5-3.5（精确档）"),
    lexile_band: str | None = Query(None, description="蓝思档位原文，如 530L-810L（重叠命中）"),
    lexile_pending: bool = Query(False, description="蓝思值待配置（原文为空）"),
    lexile_invalid: bool = Query(False, description="蓝思原文无法解析（lexile_status=1）"),
    lexile_todo: bool = Query(False, description="蓝思待处理（未填 或 无法解析）"),
    ar_irregular: bool = Query(False, description="AR 档位不规范（跨档/超出 8 档表）"),
    deleted: bool = Query(False, description="已删除（软删）书目；默认只看在用书目"),
    created_from: date | None = Query(None, description="录入日期起（含，按自然日）"),
    created_to: date | None = Query(None, description="录入日期止（含，按自然日）"),
    # 批 275：已删除页按删除时间筛（历史行由迁移回填，近似值）
    deleted_from: date | None = Query(None, description="删除日期起（含，按自然日）"),
    deleted_to: date | None = Query(None, description="删除日期止（含，按自然日）"),
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    if created_from and created_to and created_from > created_to:
        raise ValidationError("录入日期起不能晚于止")
    if deleted_from and deleted_to and deleted_from > deleted_to:
        raise ValidationError("删除日期起不能晚于止")
    books, counts, total = BookService(db).list_books(
        page,
        page_size,
        keyword,
        ar_pending,
        status,
        no_cover,
        no_audio,
        quiz_incomplete,
        has_cover,
        has_audio,
        has_quiz,
        sort,
        order,
        grade=grade,
        topic=topic,
        ar_band=ar_band,
        lexile_band=lexile_band,
        lexile_pending=lexile_pending,
        lexile_invalid=lexile_invalid,
        ar_irregular=ar_irregular,
        lexile_todo=lexile_todo,
        deleted=deleted,
        created_from=created_from,
        created_to=created_to,
        deleted_from=deleted_from,
        deleted_to=deleted_to,
    )
    quiz_repo = QuizQuestionRepository(db)
    question_counts = quiz_repo.question_counts_by_book([b.id for b in books])
    question_active_counts = quiz_repo.question_active_counts_by_book([b.id for b in books])
    return BookListResponse(
        items=[
            _to_book_response(
                b,
                counts.get(b.id, 0),
                question_counts.get(b.id, 0),
                question_active_counts.get(b.id, 0),
            )
            for b in books
        ],
        total=total,
        page=page,
        page_size=page_size,
        counts=BookService(db).tab_counts(keyword),
    )


@router.post("/books", response_model=BookResponse)
def create_book(
    body: BookCreateRequest,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    book, inherited = BookService(db).create_book(admin, body)
    # 批 290C（P1-01 / S613）：复活书时响应 copy_count 必须是库内在册总数（含继承副本），
    # 不能只回填本次 body.copy_count（旧 2 副本 + 新建 1 → 库内 3 而响应 1）。
    return _book_response_fresh(db, book, inherited_copies=inherited)


def _book_response_fresh(db, book, *, inherited_copies: list | None = None) -> BookResponse:
    """按**当前库内状态**组装 BookResponse（副本总数 / 题量 / missing 全重算）。

    P2-22（2026-10-17 第六十九批·大审查）：封面与音频上传原先写死 `copy_count=0`——
    该字段声明是"在册副本总数"，下发即错的契约值（此前前端上传后全量刷新才没暴露）。
    本函数是"重算型响应"的**单一口径**（get_book / update_book / 两个上传端点共用）。
    """
    _, copies = BookService(db).get_book(book.id)
    quiz_repo = QuizQuestionRepository(db)
    return _to_book_response(
        book,
        len(copies),
        len(quiz_repo.list_by_book(book.id, active_only=False)),
        len(quiz_repo.list_by_book(book.id, active_only=True)),
        BookService(db).get_onboarding_missing(book.id),
        inherited_copies=inherited_copies,
    )


@router.get("/books/{book_id}", response_model=BookResponse)
def get_book(
    book_id: int,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    book, _copies = BookService(db).get_book(book_id)
    return _book_response_fresh(db, book)


@router.post("/books/{book_id}/fix-ar-band", response_model=BookResponse)
def fix_ar_band(
    book_id: int,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """Q6：按建议档修正跨档 AR（只有"不规范且能算出建议档"才允许；必留审计）。"""
    from backend.domain.catalog.band_repair import fix_ar_band as _fix_ar_band

    book = _fix_ar_band(db, admin, book_id)
    return _book_response_fresh(db, book)


# ---------- B-10（2026-12-05）：首页运营位 ----------


@router.get("/operation-slots", response_model=list[OperationSlotResponse])
def list_operation_slots(
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """运营位列表（含书目标题与上架状态，便于运营核对）。"""
    from backend.domain.catalog.operation_slots import list_slots_view

    return list_slots_view(db)


@router.put("/operation-slots/{slot_key}", response_model=OperationSlotResponse)
def update_operation_slot(
    slot_key: str,
    body: OperationSlotUpdateRequest,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """保存运营位（`book_ids` 保序；`enabled=false` = 一键回滚到默认排序）。"""
    from backend.domain.catalog.operation_slots import slot_view, update_slot

    slot = update_slot(
        db,
        admin,
        slot_key,
        book_ids=body.book_ids,
        enabled=body.enabled,
        note=body.note,
        reason=body.reason,
        mode=body.mode,
        ar_window=body.ar_window,
        display_limit=body.display_limit,
        exclude_read=body.exclude_read,
    )
    return slot_view(db, slot)


@router.get("/operation-slots/children", response_model=list[OperationSlotChildItem])
def list_slot_children(
    keyword: str = "",
    limit: int = Query(100, ge=1, le=200),
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """运营位预览的孩子选择器（只读；`book.manage` 即可，不要求会员管理权限）。"""
    from backend.domain.catalog.operation_slots import children_for_picker

    return children_for_picker(db, keyword=keyword, limit=limit)


@router.get(
    "/operation-slots/{slot_key}/preview",
    response_model=OperationSlotPreviewResponse,
)
def preview_operation_slot(
    slot_key: str,
    child_id: int,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """管理端「按孩子预览」：今天实际会推荐什么、走了哪种来源、是否放宽。"""
    from backend.domain.catalog.operation_slots import preview_slot

    return preview_slot(db, slot_key, child_id)


@router.post("/books/{book_id}/restore", response_model=BookResponse)
def restore_book(
    book_id: int,
    admin: Any = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """B-13：恢复软删书目（仅超管）。恢复后仍是**下架**；媒体缺失会被清空并在响应里如实体现。"""
    from backend.domain.catalog.restore import restore_book as _restore_book

    book, missing, inherited = _restore_book(db, admin, book_id)
    # 缺失媒体仍只进审计 detail（不扩契约）；inherited_copies 是 B-47 要求的强制核对清单，随响应下发
    _ = missing
    return _book_response_fresh(db, book, inherited_copies=inherited)


@router.put("/books/{book_id}", response_model=BookResponse)
def update_book(
    book_id: int,
    body: BookUpdateRequest,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    book = BookService(db).update_book(admin, book_id, body)
    # D1 收尾：编辑响应重算 missing（编辑是补 AR/词数的主路径）
    return _book_response_fresh(db, book)


@router.delete("/books/{book_id}", response_model=MessageResponse)
def delete_book(
    book_id: int,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    BookService(db).delete_book(admin, book_id)
    return {"detail": "已删除"}


@router.post("/books/{book_id}/purge", response_model=MessageResponse)
def purge_book(
    book_id: int,
    body: BookPurgeRequest,
    admin: Any = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """永久删除「已删除」书目（批 272）：仅超管、原因必填、有历史记录拒绝。"""
    from backend.domain.catalog.purge import purge_book as _purge_book

    _purge_book(db, admin, book_id, body.reason)
    return {"detail": "已永久删除"}


@router.post("/books/batch-delete", response_model=BatchActionResultResponse)
def batch_delete_books(
    body: BatchDeleteRequest,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    result = BookService(db).batch_delete_books(admin, body.ids)
    return {"detail": "批量删除完成", **result}


@router.post("/books/batch-toggle-status", response_model=BatchActionResultResponse)
def batch_toggle_book_status(
    body: BatchToggleStatusRequest,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    result = BookService(db).batch_toggle_status(admin, body.ids, body.status)
    action = "上架" if body.status == 1 else "下架"
    return {"detail": f"批量{action}完成", **result}


@router.post("/books/{book_id}/copies", response_model=list[CopyResponse])
def add_copies(
    book_id: int,
    count: int = Query(..., ge=1, le=99),
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    copies = BookService(db).add_copies(admin, book_id, count)
    return [CopyResponse.model_validate(c) for c in copies]


@router.get("/books/{book_id}/copies", response_model=list[CopyResponse])
def list_copies(
    book_id: int,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    _, copies = BookService(db).get_book(book_id)
    return [CopyResponse.model_validate(c) for c in copies]


@router.post("/books/{book_id}/toggle-status", response_model=BookResponse)
def toggle_book_status(
    book_id: int,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    book = BookService(db).toggle_status(admin, book_id)
    _, copies = BookService(db).get_book(book_id)
    return _to_book_response(book, len(copies))


@router.put("/copies/{copy_id}/status", response_model=CopyResponse)
def update_copy_status(
    copy_id: int,
    body: CopyStatusUpdateRequest,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    copy = BookService(db).update_copy_status(admin, copy_id, body.status, body.reason)
    return CopyResponse.model_validate(copy)


@router.post("/books/{book_id}/cover", response_model=BookResponse)
def upload_cover(
    book_id: int,
    file: UploadFile = File(...),
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    from backend.common.file_storage import ensure_upload_within_limit, read_image_policy

    policy = read_image_policy(db, "cover")
    ensure_upload_within_limit(file, policy)  # 解码前拦超限（不把巨图读进内存）
    data = file.file.read()
    ext = os.path.splitext(file.filename or "")[1]
    book = BookService(db).upload_cover(admin, book_id, data, ext)
    # D1 收尾：上传响应重算 missing（前端「待完善」Tag 依据）
    # P2-22（2026-10-17 第六十九批·大审查）：原先写死 `copy_count=0`——字段声明是"在册副本
    # 总数"，下发即错的契约值（此前前端上传后全量刷新才没暴露）。这里与 `update_book` 同款重算。
    return _book_response_fresh(db, book)


@router.post("/books/{book_id}/audio", response_model=BookResponse)
def upload_audio(
    book_id: int,
    file: UploadFile = File(...),
    admin: Any = Depends(require_perm("audio.manage")),
    db: Session = Depends(get_db),
):
    """音频上传：**流式接收 + 服务端转码**（2026-12-03，甲方口径）。

    不再按体积拦截（原 `audio_upload_max_mb=20` 闸已撤）：源文件分块落到临时文件
    （磁盘余量守卫在 `stage_upload_to_temp`），服务层转成 64kbps 单声道 MP3 后
    只保留产物；临时文件的清理在服务层（Router 不落 try/except）。
    """
    from backend.common.file_storage import check_audio_filename

    filename = file.filename or ""
    check_audio_filename(filename)
    book = BookService(db).upload_audio_stream(admin, book_id, file, filename)
    # D1 收尾：上传响应重算 missing（前端「待完善」Tag 依据）
    return _book_response_fresh(db, book)


@router.post("/books/import", response_model=ImportResultResponse)
def import_books_excel(
    file: UploadFile = File(...),
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    # P1-13（2026-10-09 审查）：Excel 导入原先无体积上限，全量读进内存
    from backend.common.file_storage import ensure_upload_size_within_limit

    ensure_upload_size_within_limit(
        file, key="books_import_max_mb", default_mb=10, label="导入文件", db=db
    )
    data = file.file.read()
    result = import_books(db, admin, data)
    return ImportResultResponse(**result)


@router.get("/uploads/{path:path}")
def serve_upload(
    path: str,
    admin: Any = Depends(require_perm_or_query_token("book.manage")),
):
    """上传文件访问（鉴权下发；封面后续小程序端另行开放只读路由）。

    回收站目录**不下发**（2026-09-23，docs/15 §22.2 第 4 道防线）——已判定孤儿的文件在回收站里
    等还原或到期清除，不该还能从 Web 访问到。路径口径单一来源：`backend/common/media_paths`。

    P2-1（2026-10-09 审查）：受保护目录（`voucher/` 收款凭证、`observation/` 评估报告图等
    **人工上传且不可再生**）也**不再从这里下发**——原先只挡 `.trash`，任意 `book.manage`
    管理员拿到路径即可读；现在走**目录白名单**：受保护目录各自有带归属校验的专用端点
    （凭证 `/api/admin/members/orders/{id}/voucher-image`、评估图 `/api/miniapp/observation-images/`）。

    W2-D6（第十轮 P3，2026-10-25）：**双通道**——`Authorization` 头（主）与 `?token=`
    （`<img src>`/`innerAudioContext` 之类带不了头的下行场景），与同族媒体端点
    （小程序封面/音频/评估图）口径一致。两条通道共用同一套加载/撤销校验
    （`_load_active_admin` 含 `token_generation`），权限判据同一份。
    """
    from backend.common.media_paths import is_protected, is_trash_path, norm_rel

    root = os.path.abspath(get_settings().UPLOADS_DIR)
    full = os.path.abspath(os.path.join(root, path))
    # 2026-10-12 审查 P1：判据必须用**解析后**的相对路径。原先判 `path`（未解析）而下发 `full`
    # （已解析）——`cover/../voucher/x.jpg` 的首段是 `cover`（既不属回收站也不属保护目录）于是放行，
    # 实际打开的却是 `voucher/x.jpg`。实测（`curl --path-as-is` 打真实 uvicorn）：正门 404、
    # 绕过后 **200 拿到凭证图**（`%2e%2e` 变体同样可绕）。
    resolved_rel = os.path.relpath(full, root).replace(os.sep, "/") if is_within(root, full) else ""
    if (
        not resolved_rel
        or not is_within(root, full)
        or norm_rel(resolved_rel) != resolved_rel  # 归一化后与原串不一致 = 含 `..`/反斜杠/前导斜杠
        or is_trash_path(resolved_rel)
        or is_protected(resolved_rel)
    ):
        from backend.common.exceptions import NotFoundError

        raise NotFoundError("文件不存在")
    if not os.path.isfile(full):
        from backend.common.exceptions import NotFoundError

        raise NotFoundError("文件不存在")
    return FileResponse(full)


@router.post("/copies/{copy_id}/report-damage", response_model=CopyDamageResponse)
def report_copy_damage(
    copy_id: int,
    body: CopyDamageRequest,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """报损·遗失（2026-10-12 拍板 P5）：不动在借记录，标状态 + 生成赔偿待办。"""
    from backend.domain.catalog.service import BookService

    return BookService(db).report_copy_damage(admin, copy_id, kind=body.kind, reason=body.reason)


@router.post("/copies/{copy_id}/void", response_model=MessageResponse)
def void_copy(
    copy_id: int,
    body: CopyVoidRequest,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """X-24（批 289）：作废副本（软删；有未结清借阅/进行中预约拒绝；原因必填进审计）。"""
    from backend.domain.catalog.copy_ops import void_copy as void_copy_op

    return void_copy_op(db, admin, copy_id, body.reason)


# ---------- 测验题目 ----------
@router.get("/books/{book_id}/questions", response_model=list[QuizQuestionResponse])
def list_questions(
    book_id: int,
    admin: Any = Depends(require_perm("quiz.manage")),
    db: Session = Depends(get_db),
):
    questions = QuizQuestionService(db).list_by_book(book_id)
    return [QuizQuestionResponse.model_validate(q) for q in questions]


@router.post("/books/{book_id}/questions", response_model=QuizQuestionResponse)
def create_question(
    book_id: int,
    body: QuizQuestionCreateRequest,
    admin: Any = Depends(require_perm("quiz.manage")),
    db: Session = Depends(get_db),
):
    q = QuizQuestionService(db).create(admin, book_id, body)
    return QuizQuestionResponse.model_validate(q)


@router.put("/questions/{question_id}", response_model=QuizQuestionResponse)
def update_question(
    question_id: int,
    body: QuizQuestionUpdateRequest,
    admin: Any = Depends(require_perm("quiz.manage")),
    db: Session = Depends(get_db),
):
    q = QuizQuestionService(db).update(admin, question_id, body)
    return QuizQuestionResponse.model_validate(q)


@router.post("/questions/{question_id}/toggle-active", response_model=QuizQuestionResponse)
def toggle_question(
    question_id: int,
    admin: Any = Depends(require_perm("quiz.manage")),
    db: Session = Depends(get_db),
):
    q = QuizQuestionService(db).toggle_active(admin, question_id)
    return QuizQuestionResponse.model_validate(q)


@router.delete("/questions/{question_id}", response_model=MessageResponse)
def delete_question(
    question_id: int,
    admin: Any = Depends(require_perm("quiz.manage")),
    db: Session = Depends(get_db),
):
    QuizQuestionService(db).delete(admin, question_id)
    return {"detail": "已删除"}
