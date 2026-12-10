# tests/unit/test_batch269_cleanup_audit_20261209.py — B-42 清理动作写审计（批 269）
"""调度器自动清理曾只写 `TaskRunLog`，而它 30 天后自身被清 → "哪天删了什么"无持久证据。

本文件钉住三条清理的审计口径：
1. `task_log.purge`：删除行数 + 保留天数，actor_id=0（系统任务），0 删除不写；
2. `circle.image_cleanup`：删除帖数 + 文件数 + 保留天数，与删除同事务；
3. `media.purge_expired`：purged/restored/bytes，与文件操作同事务。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.common.notification_models import TaskRunLog
from backend.config import get_settings
from backend.database import get_session
from backend.domain.admin.media_models import MediaTrashEntry
from backend.domain.admin.media_service import MediaHealthService
from backend.domain.admin.models import AuditLog
from backend.domain.admin.task_log_retention import purge_task_logs
from backend.domain.reading_circle.admin_service import CircleImageCleanupService
from backend.domain.reading_circle.models import CirclePost


def _audit(action: str) -> dict:
    with get_session() as db:
        row = (
            db.query(AuditLog)
            .filter(AuditLog.action == action)
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert row is not None, f"缺少审计 {action}"
        return {
            "actor_id": row.actor_id,
            "actor_name": row.actor_name,
            "target_id": row.target_id,
            "detail": json.loads(row.detail),
        }


def _write(rel: str, content: bytes = b"x") -> str:
    root = get_settings().UPLOADS_DIR
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as fh:
        fh.write(content)
    return full


def test_task_log_purge_writes_durable_audit(client: TestClient):
    now = datetime(2026, 12, 9, 12, 0, 0)
    with get_session() as db:
        db.add_all(
            [
                TaskRunLog(task_name="old_success", started_at=now - timedelta(days=40)),
                TaskRunLog(
                    task_name="old_failed",
                    started_at=now - timedelta(days=40),
                    status=TaskRunLog.STATUS_FAILED,
                ),
                TaskRunLog(task_name="recent", started_at=now - timedelta(days=1)),
            ]
        )
        db.commit()

    with get_session() as db:
        deleted = purge_task_logs(db, keep_days=30, keep_failed_days=90, now=now)
    assert deleted == 1, "失败记录 40 天 < 90 天，不该被删；成功记录 40 天应删"

    audit = _audit("task_log.purge")
    assert audit["actor_id"] == 0 and audit["actor_name"] == "系统任务"
    assert audit["target_id"] == "task_log_retention"
    assert audit["detail"] == {
        "deleted": 1,
        "keep_days": 30,
        "keep_failed_days": 90,
    }


def test_circle_image_cleanup_writes_durable_audit(client: TestClient):
    rel = "circle/audit-cleanup-269.jpg"
    full = _write(rel)
    with get_session() as db:
        post = CirclePost(
            parent_id=1,
            child_id=1,
            card_type=CirclePost.CARD_MILESTONE,
            ref_id=1,
            image_path=rel,
            is_deleted=1,
        )
        # `update_time` 由 BaseModel 默认填充；显式改成 40 天前模拟到期
        post.update_time = datetime.now() - timedelta(days=40)
        db.add(post)
        db.commit()
        post_id = post.id

    with get_session() as db:
        removed = CircleImageCleanupService(db).cleanup_orphan_images()
    assert removed == 1
    assert not os.path.exists(full), "到期卡片图应被物理删除"

    audit = _audit("circle.image_cleanup")
    assert audit["actor_id"] == 0 and audit["target_id"] == "batch"
    assert audit["detail"]["removed_posts"] == 1
    assert audit["detail"]["files_removed"] == 1
    assert audit["detail"]["retention_days"] == CircleImageCleanupService.RETENTION_DAYS
    assert post_id > 0


def test_media_purge_expired_writes_durable_audit(client: TestClient):
    rel = "cover/9999/audit-expired-269.jpg"
    _write(rel, b"abc")
    batch = "20260101000000"
    trash_rel = os.path.join(".trash", batch, rel)
    _write(trash_rel, b"abc")
    with get_session() as db:
        db.add(
            MediaTrashEntry(
                rel_path=rel,
                bucket="cover",
                bytes=3,
                batch=batch,
                state=MediaTrashEntry.STATE_TRASHED,
                restore_until=datetime.now() - timedelta(days=1),
            )
        )
        db.commit()

    with get_session() as db:
        outcome = MediaHealthService(db).purge_expired()
    assert outcome["purged"] >= 1

    audit = _audit("media.purge_expired")
    assert audit["actor_id"] == 0 and audit["target_id"] == "scheduled"
    assert audit["detail"]["purged"] >= 1
    assert audit["detail"]["purged_bytes"] >= 3
