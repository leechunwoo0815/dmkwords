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
from backend.domain.catalog.schemas import BookMediaImportJobResponse
from backend.middleware.admin_rbac import require_perm

router = APIRouter(tags=["catalog"])


@router.get("/books/export")
def export_books(
    keyword: str | None = Query(None),
    ar_pending: bool = Query(False),
    status: int | None = Query(None),
    no_cover: bool = Query(False),
    no_audio: bool = Query(False),
    quiz_incomplete: bool = Query(False),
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
    admin: Any = Depends(require_perm("book.manage")),
    db: Session = Depends(get_db),
):
    """图书列表导出：筛选与列表同名同义；上限写进文件，不静默截断。"""
    from backend.domain.catalog.audit_events import record_export
    from backend.domain.catalog.export_service import export_books_excel

    if created_from and created_to and created_from > created_to:
        raise ValidationError("录入日期起不能晚于止")
    content = export_books_excel(
        db,
        admin,
        keyword=keyword,
        ar_pending=ar_pending,
        status=status,
        no_cover=no_cover,
        no_audio=no_audio,
        quiz_incomplete=quiz_incomplete,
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
