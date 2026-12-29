# tests/unit/test_batch282_compliance_capacity_20261214.py — 批 282（七维 P1-6/7/8 + 索引）
"""钉住四件事：

1. 媒体导入结果列已是 MEDIUMTEXT（700 条 >64KB 可落库）；
2. 导入失败/异常不会把任务留在 running（失败落 failed；心跳超时启动清扫）；
3. 保留期清运按甲方 B 口径：只清通知/管理端通知/短信码，未读通知不动；
4. 孤儿巡检已进门禁（脚本接线判据）。
"""

from __future__ import annotations

import json
import shutil
import zipfile
from datetime import datetime, timedelta
from pathlib import Path


def _make_zip_with_traversal(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("../evil.jpg", b"x")


def test_media_import_result_json_holds_900_rows(db):
    from sqlalchemy import text

    from backend.domain.catalog.models import BookMediaImportJob

    rows = [
        {"isbn": f"97884028{i:05d}", "status": "failed", "reason": "未找到在用书目"}
        for i in range(900)
    ]
    payload = json.dumps(rows, ensure_ascii=False)
    assert len(payload.encode()) > 65535, "夹具本身必须超过 TEXT 的 64KB，否则测不出溢出"
    job = BookMediaImportJob(
        status=BookMediaImportJob.STATUS_DONE,
        source_name="900.zip",
        total=900,
        processed=900,
        result_json=payload,
    )
    db.add(job)
    db.commit()

    db.expire_all()
    stored = db.query(BookMediaImportJob).filter(BookMediaImportJob.id == job.id).one()
    assert len(stored.result_json.encode()) == len(payload.encode())
    col_type = db.execute(
        text(
            "SELECT DATA_TYPE FROM information_schema.COLUMNS"
            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'book_media_import_jobs'"
            " AND COLUMN_NAME = 'result_json'"
        )
    ).scalar()
    assert col_type == "mediumtext"


def test_media_import_failure_marks_failed_not_running(db, tmp_path):
    from backend.domain.catalog.media_import import process_zip_sync
    from backend.domain.catalog.models import BookMediaImportJob

    job = BookMediaImportJob(
        status=BookMediaImportJob.STATUS_QUEUED, source_name="bad.zip", result_json="[]"
    )
    db.add(job)
    db.commit()
    bad_zip = tmp_path / "bad.zip"
    _make_zip_with_traversal(bad_zip)

    process_zip_sync(job.id, str(bad_zip))

    db.expire_all()
    row = db.query(BookMediaImportJob).filter(BookMediaImportJob.id == job.id).one()
    assert row.status == BookMediaImportJob.STATUS_FAILED, "异常必须落 failed，不能停在 running"
    assert "非法路径" in (row.error or "")
    assert row.finished_at is not None


def test_fail_stale_running_jobs_only_touches_timeout(db):
    from backend.domain.catalog.media_import import fail_stale_running_jobs
    from backend.domain.catalog.models import BookMediaImportJob

    now = datetime.now()
    stale = BookMediaImportJob(
        status=BookMediaImportJob.STATUS_RUNNING,
        source_name="stale.zip",
        result_json="[]",
        heartbeat_at=now - timedelta(minutes=31),
    )
    fresh = BookMediaImportJob(
        status=BookMediaImportJob.STATUS_RUNNING,
        source_name="fresh.zip",
        result_json="[]",
        heartbeat_at=now - timedelta(minutes=29),
    )
    db.add_all([stale, fresh])
    db.commit()

    assert fail_stale_running_jobs(db, older_than_minutes=30) == 1
    db.expire_all()
    assert db.get(BookMediaImportJob, stale.id).status == BookMediaImportJob.STATUS_FAILED
    assert db.get(BookMediaImportJob, fresh.id).status == BookMediaImportJob.STATUS_RUNNING
    assert "心跳超时" in (db.get(BookMediaImportJob, stale.id).error or "")


def test_purge_policy_is_temp_data_only(db):
    from scripts.purge_soft_deleted import PURGE_POLICY, validate_policy

    # 批 325：新增 playback_traces（播放诊断轨迹，14 天清理；临时数据，非业务历史）
    assert set(PURGE_POLICY) == {
        "notifications",
        "admin_notifications",
        "sms_codes",
        "playback_traces",
    }
    assert PURGE_POLICY["playback_traces"]["retention_days"] == 14
    # 业务历史表必须已从策略表移除（B 口径：不自动清理，而不是"配了但永不命中"）
    for business in ("children", "parents", "orders", "deposits", "borrow_records"):
        assert business not in PURGE_POLICY
    assert validate_policy(db.get_bind()) == []


def test_purge_reads_only_read_or_deleted_notifications(db, tmp_path, monkeypatch):
    import scripts.purge_soft_deleted as purge
    from backend.common.notification_models import Notification

    old = datetime.now() - timedelta(days=181)
    recent = datetime.now() - timedelta(days=10)
    read_old = Notification(
        parent_id=1, scene="t.read_old", title="旧已读", read_at=old, create_time=old
    )
    unread_old = Notification(
        parent_id=1, scene="t.unread_old", title="旧未读", read_at=None, create_time=old
    )
    read_recent = Notification(
        parent_id=1, scene="t.read_new", title="新已读", read_at=recent, create_time=recent
    )
    db.add_all([read_old, unread_old, read_recent])
    db.commit()
    read_id, unread_id, recent_id = read_old.id, unread_old.id, read_recent.id
    ids = {read_id, unread_id, recent_id}

    monkeypatch.setattr(purge, "PROJECT_DIR", tmp_path)
    monkeypatch.setattr(
        "sys.argv", ["purge_soft_deleted.py", "--no-dry-run", "--table", "notifications"]
    )
    assert purge.main() == 0

    db.expire_all()
    left = {n.id for n in db.query(Notification).filter(Notification.id.in_(ids)).all()}
    assert read_id not in left, "已读 181 天必须清理"
    assert unread_id in left, "未读通知不许被静默清掉"
    assert recent_id in left, "保留期内必须保留"


def test_orphan_probe_is_wired_into_gate():
    gate = Path("scripts/gate.sh").read_text(encoding="utf-8")
    assert "probe_orphans.py" in gate, "孤儿巡检必须进 gate 第 6 步（七维 P1-7）"
    deploy = Path("scripts/deploy.sh").read_text(encoding="utf-8")
    for script in ("probe_orphans.py", "purge_soft_deleted.py"):
        assert script in deploy, f"{script} 必须进部署脚本白名单，否则服务器 cron 跑的是旧版"


def test_media_import_zip_cleanup(tmp_path):
    """失败路径也要删掉上传的 zip（旧实现只在 finally 删解压目录，zip 由外层删）。"""
    from backend.database import get_session
    from backend.domain.catalog.media_import import process_zip_sync
    from backend.domain.catalog.models import BookMediaImportJob

    with get_session() as db:
        job = BookMediaImportJob(
            status=BookMediaImportJob.STATUS_QUEUED, source_name="clean.zip", result_json="[]"
        )
        db.add(job)
        db.commit()
        job_id = job.id
    bad_zip = tmp_path / "clean.zip"
    _make_zip_with_traversal(bad_zip)
    process_zip_sync(job_id, str(bad_zip))
    assert not bad_zip.exists(), "导入结束（含失败）必须删除上传 zip"
    shutil.rmtree(tmp_path, ignore_errors=True)
