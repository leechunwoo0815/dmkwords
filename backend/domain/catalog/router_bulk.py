# backend/domain/catalog/router_bulk.py — 图书批量导出 / 封面音频导入（批 272）
"""从 `catalog/router.py` 拆出：该文件已贴 800 行红线；本文件只放两个"批量"端点。

Router 纪律（verify_architecture）：
- 不出现 `db.query/get/commit/...`——全部走 `export_service` / `media_import` 服务函数；
- 不出现 `try/except` 与 `HTTPException`——校验失败抛 `ValidationError`（全局处理器转 422）；
- 导出是二进制流，响应契约走 `check_admin_response_models` 的 `BINARY_EXEMPTIONS`。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.common.exceptions import ValidationError
from backend.database import get_db
from backend.domain.catalog.models import BookMediaImportJob
from backend.domain.catalog.schemas import (
    BatchActionResultResponse,
    BatchBookIdsRequest,
    BatchBookPurgeRequest,
    BatchBookResultResponse,
    BatchToggleStatusByFilterRequest,
    BookMediaImportJobResponse,
    PurgeDeletableRequest,
    PurgePreviewResponse,
)
from backend.middleware.admin_rbac import require_perm, require_super_admin

router = APIRouter(tags=["catalog"])


@router.get("/books/export")
def export_books(
    keyword: str | None = Query(None),
    ar_pending: bool = Query(False),
    status: int | None = Query(None),
    no_cover: bool = Query(False),
    no_audio: bool = Query(False),
    quiz_incomplete: bool = Query(False),
    has_cover: bool = Query(False),
    has_audio: bool = Query(False),
    has_quiz: bool = Query(False),
    grade: str | None = Query(None),
    topic: str | None = Query(None),
    ar_band: str | None = Query(None),
    lexile_band: str | None = Query(None),
    lexile_pending: bool = Query(False),
    lexile_invalid: bool = Query(False),
    lexile_todo: bool = Query(False),
    ar_irregular: bool = Query(False),
    deleted: bool = Query(False),
    created_from: date | None = Query(None),
    created_to: date | None = Query(None),
    deleted_from: date | None = Query(None),
    deleted_to: date | None = Query(None),
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """图书列表导出：筛选与列表同名同义；上限写进文件，不静默截断。"""
    from backend.domain.catalog.audit_events import record_export
    from backend.domain.catalog.export_service import export_books_excel

    if created_from and created_to and created_from > created_to:
        raise ValidationError("录入日期起不能晚于止")
    if deleted_from and deleted_to and deleted_from > deleted_to:
        raise ValidationError("删除日期起不能晚于止")
    content = export_books_excel(
        db,
        admin,
        keyword=keyword,
        ar_pending=ar_pending,
        status=status,
        no_cover=no_cover,
        no_audio=no_audio,
        quiz_incomplete=quiz_incomplete,
        has_cover=has_cover,
        has_audio=has_audio,
        has_quiz=has_quiz,
        grade=grade,
        topic=topic,
        ar_band=ar_band,
        lexile_band=lexile_band,
        lexile_pending=lexile_pending,
        lexile_invalid=lexile_invalid,
        lexile_todo=lexile_todo,
        ar_irregular=ar_irregular,
        deleted=deleted,
        created_from=created_from,
        created_to=created_to,
        deleted_from=deleted_from,
        deleted_to=deleted_to,
    )
    record_export(db, admin, "book.export", "book", content)
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="books.xlsx"'},
    )


@router.post("/books/media-import", response_model=BookMediaImportJobResponse)
def start_book_media_import(
    file: UploadFile = File(...),
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """封面/音频批量导入：上传 zip → 后台逐 ISBN 处理，前端轮询进度。"""
    from backend.domain.catalog.media_import import save_zip_upload, start_job

    zip_path, filename = save_zip_upload(file)
    job = start_job(db, admin, zip_path, filename)
    return _job_response(job)


@router.get("/books/media-import/latest", response_model=BookMediaImportJobResponse | None)
def get_latest_book_media_import(
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """最近一次导入任务（刷新页面/重开弹窗后恢复查看）。"""
    from backend.domain.catalog.media_import import latest_job

    job = latest_job(db)
    return _job_response(job) if job is not None else None


@router.get("/books/media-import/{job_id}", response_model=BookMediaImportJobResponse)
def get_book_media_import(
    job_id: int,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """导入进度（前端每 1.5 秒轮询；终态后停止）。"""
    import json

    from backend.domain.catalog.media_import import get_job

    job = get_job(db, job_id)
    return _job_response(job, json.loads(job.result_json or "[]"))


@router.post("/books/media-import/{job_id}/cancel", response_model=BookMediaImportJobResponse)
def cancel_book_media_import(
    job_id: int,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """请求取消：任务在下一本开始前停止（已处理的不回滚）。"""
    from backend.domain.catalog.media_import import request_cancel

    return _job_response(request_cancel(db, job_id))


def _job_response(
    job: BookMediaImportJob, results: list | None = None
) -> BookMediaImportJobResponse:
    import json

    return BookMediaImportJobResponse(
        id=job.id,
        status=job.status,
        source_name=job.source_name,
        current_isbn=job.current_isbn,
        cancel_requested=job.cancel_requested,
        total=job.total,
        processed=job.processed,
        succeeded=job.succeeded,
        failed=job.failed,
        skipped=job.skipped,
        error=job.error,
        results=results if results is not None else json.loads(job.result_json or "[]"),
        started_at=job.started_at,
        heartbeat_at=job.heartbeat_at,
        finished_at=job.finished_at,
    )


# ---------- 批 275：已删除页批量（恢复 / 永久删除 / 清空） ----------


@router.get("/books/purge-preview", response_model=PurgePreviewResponse)
def purge_preview(
    admin: Any = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """清空前先给诚实数字：已删除总数 / 可删 / 被历史挡住。"""
    from backend.domain.catalog.deleted_bulk import purge_preview as _preview

    return _preview(db)


@router.post("/books/batch-toggle-status-by-filter", response_model=BatchActionResultResponse)
def batch_toggle_book_status_by_filter(
    body: BatchToggleStatusByFilterRequest,
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """批 312：按当前列表筛选条件批量上下架（不受每页 100 条限制）。"""
    from backend.domain.catalog.bulk_status import batch_toggle_by_filter

    result = batch_toggle_by_filter(db, admin, body)
    action = "上架" if body.target_status == 1 else "下架"
    return {"detail": f"批量{action}完成", **result}


@router.post("/books/batch-restore", response_model=BatchBookResultResponse)
def batch_restore_books(
    body: BatchBookIdsRequest,
    admin: Any = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """批量恢复（逐本判定：ISBN/内部编号冲突、媒体缺失都进原因）。"""
    from backend.domain.catalog.deleted_bulk import batch_restore

    result = batch_restore(db, admin, body.ids)
    return BatchBookResultResponse(
        detail=f"批量恢复完成：成功 {result['success']} / 失败 {result['failed']}",
        **result,
    )


@router.post("/books/batch-purge", response_model=BatchBookResultResponse)
def batch_purge_books(
    body: BatchBookPurgeRequest,
    admin: Any = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """批量永久删除（有历史即跳过并给原因；每本一条审计 + 一条汇总）。"""
    from backend.domain.catalog.deleted_bulk import batch_purge

    result = batch_purge(db, admin, body.ids, body.reason)
    return BatchBookResultResponse(
        detail=f"批量永久删除完成：成功 {result['success']} / 跳过 {result['failed']}",
        **result,
    )


@router.post("/books/purge-deletable", response_model=BatchBookResultResponse)
def purge_deletable_books(
    body: PurgeDeletableRequest,
    admin: Any = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """清空所有「可删」书目（有历史的一律跳过）；二次确认需输入「清空」。"""
    from backend.domain.catalog.deleted_bulk import purge_deletable

    result = purge_deletable(db, admin, body.reason, body.confirm_text)
    return BatchBookResultResponse(
        detail=f"清空完成：删除 {result['success']} / 跳过 {result['failed']}",
        **result,
    )
