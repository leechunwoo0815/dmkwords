# backend/domain/catalog/media_import.py — 封面/音频批量导入（批 272）
"""甲方用法：图书导出表建 ISBN 文件夹 → 打成 zip → 上传；后端异步逐本匹配并复用现有管线。

为什么异步：批量导入（建议单次 ≤200 本）× 封面处理 + 音频转码远超请求超时；同步会"传到一半 502"且无法续。
任务表 `book_media_import_jobs` 记录进度与逐 ISBN 结果，前端轮询。

安全边界：
- zip 条目数 / 总解压大小 / 单文件大小都有上限（防 zip 炸弹）；
- 拒绝绝对路径、`..` 与符号链接（zip slip）；
- 只认图片/音频白名单扩展名；文件夹名必须是合法 ISBN（清洗后）。
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import zipfile
from datetime import datetime, timedelta

from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.domain.catalog.models import Book, BookMediaImportJob

#: 单文件上限（与现有上传限制同量级；超限按失败行处理）
MAX_FILE_BYTES = 200 * 1024 * 1024
#: 上传 zip 总大小上限
MAX_ZIP_BYTES = 2 * 1024 * 1024 * 1024
#: 解压总量 / 条目数上限
MAX_TOTAL_UNCOMPRESSED = 4 * 1024 * 1024 * 1024
MAX_ENTRIES = 6000

COVER_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".aac"}
COVER_HINT = ("cover", "封面")
AUDIO_HINT = ("audio", "音频")

#: running 任务的心跳容忍期（批 282，七维 P1-6）：超过即为僵尸任务，启动/新建任务前置 failed
STALE_RUNNING_MINUTES = 30


def fail_stale_running_jobs(db: Session, *, older_than_minutes: int = STALE_RUNNING_MINUTES) -> int:
    """把心跳超时的 `running` 导入任务置 `failed`，返回处理条数（批 282）。

    为什么需要：异常若发生在 `commit` 失败路径（例如 result_json 溢出 64KB），旧代码不 rollback
    就写状态，线程因 `PendingRollbackError` 退出，任务永远停在 `running`——前端 1.5s 轮询
    永远转圈，且用户无法重新发起同名导入（任务记录看起来还在跑）。启动期与新任务前各扫一次，
    保证"僵尸任务最多活 30 分钟"。
    """
    cutoff = datetime.now() - timedelta(minutes=older_than_minutes)
    rows = (
        db.query(BookMediaImportJob)
        .filter(
            BookMediaImportJob.status == BookMediaImportJob.STATUS_RUNNING,
            or_(
                BookMediaImportJob.heartbeat_at.is_(None),
                BookMediaImportJob.heartbeat_at < cutoff,
            ),
        )
        .all()
    )
    for job in rows:
        job.status = BookMediaImportJob.STATUS_FAILED
        job.error = f"心跳超时（超过 {older_than_minutes} 分钟未更新），已自动置失败，可重新发起"
        job.finished_at = datetime.now()
    if rows:
        db.commit()
    return len(rows)


def _safe_extract(zip_path: str, dest: str) -> None:
    """解压 zip，拒绝路径穿越/符号链接/超限条目。"""
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        if len(zf.infolist()) > MAX_ENTRIES:
            raise ValueError(f"zip 条目过多（>{MAX_ENTRIES}），请分批导入")
        for info in zf.infolist():
            name = info.filename
            if name.startswith("/") or ".." in name.split("/"):
                raise ValueError(f"zip 含非法路径：{name}")
            # 符号链接（unix 模式高 4 位 0xA）
            if (info.external_attr >> 16) & 0xF000 == 0xA000:
                raise ValueError(f"zip 含符号链接：{name}")
            total += info.file_size
            if info.file_size > MAX_FILE_BYTES:
                raise ValueError(f"zip 内单个文件过大：{name}")
            if total > MAX_TOTAL_UNCOMPRESSED:
                raise ValueError("zip 解压后过大，请分批导入")
            target = os.path.abspath(os.path.join(dest, name))
            if not target.startswith(os.path.abspath(dest) + os.sep):
                raise ValueError(f"zip 含越界路径：{name}")
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            # 路径/大小/链接已校验，交给 zipfile 自身解压（避免 backend 内裸 open 落盘）
            zf.extract(info, dest)


def _isbn_dirs(root: str) -> list[tuple[str, str]]:
    """返回 (ISBN 原文, 目录绝对路径)；兼容"zip 里再套一层根目录"。"""
    entries = [e for e in os.listdir(root) if os.path.isdir(os.path.join(root, e))]
    if len(entries) == 1:
        only = os.path.join(root, entries[0])
        nested = [e for e in os.listdir(only) if os.path.isdir(os.path.join(only, e))]
        if nested:
            root = only
            entries = nested
    return [(name, os.path.join(root, name)) for name in sorted(entries)]


def _pick(dir_path: str, exts: set[str], hints: tuple[str, ...]) -> str | None:
    files = [f for f in os.listdir(dir_path) if os.path.isfile(os.path.join(dir_path, f))]
    candidates = [f for f in files if os.path.splitext(f)[1].lower() in exts]
    if not candidates:
        return None
    for f in candidates:
        if any(h in f.lower() for h in hints):
            return os.path.join(dir_path, f)
    return os.path.join(dir_path, candidates[0])


def _journal(session: Session, job: BookMediaImportJob, results: list[dict]) -> None:
    # 成功/失败/跳过全量保留（最多 5000）；前端可按状态筛选、导出 CSV
    job.result_json = json.dumps(results[:5000], ensure_ascii=False)
    job.heartbeat_at = datetime.now()
    session.commit()


def process_zip_sync(job_id: int, zip_path: str) -> None:
    """解压并逐本处理（独立 session；线程与测试共用）。"""
    from backend.common.system_actor import system_actor
    from backend.database import get_session
    from backend.domain.catalog.constants import clean_isbn
    from backend.domain.catalog.service import BookService

    with get_session() as session:
        job = session.get(BookMediaImportJob, job_id)
        if job is None:
            return
        job.assert_transition(BookMediaImportJob.STATUS_RUNNING)
        job.status = BookMediaImportJob.STATUS_RUNNING
        job.started_at = datetime.now()
        job.heartbeat_at = datetime.now()
        session.commit()
        actor = system_actor(f"批量导入封面/音频（#{job.id}）")
        results: list[dict] = []
        tmp = tempfile.mkdtemp(prefix="book-media-import-")
        try:
            _safe_extract(zip_path, tmp)
            pairs = _isbn_dirs(tmp)
            job.total = len(pairs)
            session.commit()
            service = BookService(session)
            cancelled = False
            for index, (folder, dir_path) in enumerate(pairs, start=1):
                if (
                    session.query(BookMediaImportJob.cancel_requested)
                    .filter(BookMediaImportJob.id == job.id)
                    .scalar()
                ):
                    cancelled = True
                    break
                isbn = clean_isbn(folder) or ""
                job.current_isbn = folder[:32]
                entry = {"isbn": folder, "status": "skipped", "reason": ""}
                try:
                    book = (
                        session.query(Book).filter(Book.isbn == isbn, Book.is_deleted == 0).first()
                        if isbn
                        else None
                    )
                    if book is None:
                        entry["reason"] = "未找到在用书目" if isbn else "文件夹名不是合法 ISBN"
                    else:
                        cover = _pick(dir_path, COVER_EXTS, COVER_HINT)
                        audio = _pick(dir_path, AUDIO_EXTS, AUDIO_HINT)
                        if cover is None and audio is None:
                            entry["reason"] = "没有封面/音频文件"
                        else:
                            if cover:
                                with open(cover, "rb") as fh:
                                    service.upload_cover(
                                        actor, book.id, fh.read(), os.path.splitext(cover)[1]
                                    )
                            if audio:
                                service.upload_audio(actor, book.id, audio, os.path.basename(audio))
                            entry["status"] = "succeeded"
                            entry["reason"] = (
                                "封面+音频"
                                if cover and audio
                                else ("仅封面" if cover else "仅音频")
                            )
                except Exception as exc:  # 单本失败不影响整批
                    # 批 282（七维 P1-6）：DB 异常会让 session 进 PendingRollback，后续 _journal
                    # 直接炸、任务永卡 running。先回滚到上一本已提交状态，再重新取 job 继续。
                    session.rollback()
                    job = session.get(BookMediaImportJob, job_id)
                    if job is None:
                        raise
                    entry["status"] = "failed"
                    entry["reason"] = f"{type(exc).__name__}: {exc}"[:200]
                results.append(entry)
                if entry["status"] == "succeeded":
                    job.succeeded += 1
                elif entry["status"] == "failed":
                    job.failed += 1
                else:
                    job.skipped += 1
                job.processed = index
                # 每本都落库：前端 1.5s 轮询能看到真实进度与最近心跳（否则转码 20s 像卡死）
                _journal(session, job, results)
            job.current_isbn = ""
            target_status = (
                BookMediaImportJob.STATUS_CANCELLED if cancelled else BookMediaImportJob.STATUS_DONE
            )
            job.assert_transition(target_status)
            job.status = target_status
            job.finished_at = datetime.now()
            _journal(session, job, results)
        except Exception as exc:
            # 批 282（七维 P1-6）：失败路径**先 rollback 再落状态**。旧代码在 session 已损坏时
            # 直接 commit，抛 PendingRollbackError 后线程退出，任务永远 running。
            session.rollback()
            job = session.get(BookMediaImportJob, job_id)
            if job is None:
                return
            job.assert_transition(BookMediaImportJob.STATUS_FAILED)
            job.status = BookMediaImportJob.STATUS_FAILED
            job.error = f"{type(exc).__name__}: {exc}"[:500]
            job.finished_at = datetime.now()
            session.commit()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                os.remove(zip_path)
            except OSError:
                pass


def start_job(db: Session, admin, zip_path: str, filename: str) -> BookMediaImportJob:
    """建任务并起后台线程；zip 由线程处理完删除。"""
    # 批 282：新建前先清扫僵尸任务，保证列表里不会同时挂着"永远进行中"的旧任务
    fail_stale_running_jobs(db)
    job = BookMediaImportJob(
        status=BookMediaImportJob.STATUS_QUEUED,
        source_name=(filename or "")[:255],
        actor_id=getattr(admin, "id", None),
        actor_name=(getattr(admin, "display_name", None) or getattr(admin, "username", ""))[:64],
        result_json="[]",
        error="",
    )
    db.add(job)
    db.commit()
    thread = threading.Thread(
        target=process_zip_sync, args=(job.id, zip_path), daemon=True, name=f"media-import-{job.id}"
    )
    thread.start()
    return job


def save_zip_upload(upload) -> tuple[str, str]:
    """把上传流写成临时 zip（≤2GB），返回 (路径, 文件名)；失败即清理。"""
    from backend.common.exceptions import ValidationError
    from backend.config import get_settings

    filename = (upload.filename or "upload.zip")[:255]
    if not filename.lower().endswith(".zip"):
        raise ValidationError("只支持 .zip 文件（请把 ISBN 文件夹打成 zip 后上传）")
    upload_dir = os.path.join(get_settings().UPLOADS_DIR, ".imports")
    os.makedirs(upload_dir, exist_ok=True)
    out = tempfile.NamedTemporaryFile(delete=False, suffix=".zip", dir=upload_dir)
    size = 0
    try:
        while True:
            chunk = upload.file.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_ZIP_BYTES:
                raise ValidationError("zip 超过 2GB，请分批导入")
            out.write(chunk)
        out.close()
    except Exception:
        out.close()
        try:
            os.remove(out.name)
        except OSError:
            pass
        raise
    return out.name, filename


def latest_job(db: Session) -> BookMediaImportJob | None:
    return db.query(BookMediaImportJob).order_by(BookMediaImportJob.id.desc()).first()


def get_job(db: Session, job_id: int) -> BookMediaImportJob:
    from backend.common.exceptions import NotFoundError

    job = db.get(BookMediaImportJob, job_id)
    if job is None:
        raise NotFoundError("导入任务不存在")
    return job


def request_cancel(db: Session, job_id: int) -> BookMediaImportJob:
    from backend.common.exceptions import ValidationError

    job = get_job(db, job_id)
    if job.status not in (BookMediaImportJob.STATUS_QUEUED, BookMediaImportJob.STATUS_RUNNING):
        raise ValidationError("任务已结束，无需取消")
    job.cancel_requested = 1
    db.commit()
    return job
