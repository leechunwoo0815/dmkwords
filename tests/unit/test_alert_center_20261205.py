# tests/unit/test_alert_center_20261205.py — F-04/B-07：运维告警中心（只读聚合）
"""外部审查 F-04/B-07：三条运维告警（磁盘 / 备份新鲜度 / 日志）此前**只推企业微信**，
管理端看不到任何状态——"备份还新不新""演练今天过没过"只能去服务器翻 cron 日志。

判据（与运维脚本同口径，改一处必须同步另一处）：
- 全量备份 > 26 小时 = warn、> 52 小时 = critical；一份都没有 = critical；
- binlog > 2 小时 = warn；没启用 = unknown（不假装健康）；
- 恢复演练最后一条结论：通过 = ok、失败 = critical、没记录 = unknown；
- 磁盘按 85% 阈值分 warn/critical；
- **告警通道**只报"脚本是否就位"，webhook 在 cron 行内注入、应用读不到 → 永不假装知道。
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings


@pytest.fixture()
def project(tmp_path, monkeypatch):
    """造一个假的部署根：<root>/uploads + <root>/backups + <root>/scripts。"""
    root = tmp_path / "proj"
    (root / "uploads").mkdir(parents=True)
    (root / "backups").mkdir()
    (root / "scripts").mkdir()
    monkeypatch.setattr(get_settings(), "UPLOADS_DIR", str(root / "uploads"))
    return root


def _dump(root: Path, name: str, hours_ago: float) -> Path:
    path = root / "backups" / name
    path.write_bytes(b"x")
    ts = (datetime.now() - timedelta(hours=hours_ago)).timestamp()
    os.utime(path, (ts, ts))
    return path


def _fetch(client: TestClient, h: dict) -> dict:
    r = client.get("/api/admin/alerts/status", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _item(data: dict, key: str) -> dict:
    return next(i for i in data["items"] if i["key"] == key)


def test_staff_cannot_read_alerts(client: TestClient, staff_headers: dict):
    """运维面（ops.view）仅超管 —— 告警页里有服务器路径与备份文件名。"""
    assert client.get("/api/admin/alerts/status", headers=staff_headers).status_code == 403


def test_fresh_backup_and_passed_drill_is_ok(
    client: TestClient, admin_headers: dict, project: Path
):
    _dump(project, "dmkwords_full_20261205_031000.sql.gz", hours_ago=3)
    (project / "backups" / "binlog").mkdir()
    _dump(project, "binlog/binlog.000123", hours_ago=0.5)  # 真实文件名（F-07）
    # 演练记录必须是"刚跑过"——写死日期会撞 X-37 的 7 天时效判据（2026-12-14 实际踩红：
    # 固定 2026-12-05 的记录到第 8 天变成 warn），所以时间戳一律相对现在生成。
    (project / "backups" / "restore-check.log").write_text(
        f"[{datetime.now():%Y-%m-%d %H:%M:%S}] ✅ 恢复演练通过（备份可恢复且数据一致）\n",
        encoding="utf-8",
    )
    for name in ("disk_alert.sh", "backup_status.sh", "log_alert.sh"):
        (project / "scripts" / name).write_text("#!/bin/bash\n", encoding="utf-8")

    data = _fetch(client, admin_headers)
    assert _item(data, "backup_full")["level"] == "ok"
    assert _item(data, "backup_binlog")["level"] == "ok"
    assert _item(data, "restore_check")["level"] == "ok"
    assert _item(data, "alert_channel")["level"] == "ok"
    assert data["overall"] == "ok"


def test_stale_backup_warns_then_critical(client: TestClient, admin_headers: dict, project: Path):
    _dump(project, "dmkwords_full_old.sql.gz", hours_ago=30)
    item = _item(_fetch(client, admin_headers), "backup_full")
    assert item["level"] == "warn", item
    assert item["detail"]["age_hours"] >= 26

    # 只有当**最新一份**也过期时才算 critical —— 先把 30 小时那份挪走
    (project / "backups" / "dmkwords_full_old.sql.gz").unlink()
    _dump(project, "dmkwords_full_ancient.sql.gz", hours_ago=60)
    item = _item(_fetch(client, admin_headers), "backup_full")
    assert item["level"] == "critical", item


def test_missing_backup_is_critical(client: TestClient, admin_headers: dict, project: Path):
    item = _item(_fetch(client, admin_headers), "backup_full")
    assert item["level"] == "critical"
    assert "找不到任何全量备份" in item["summary"]


def test_binlog_absent_is_unknown_not_ok(client: TestClient, admin_headers: dict, project: Path):
    """没启用 binlog 备份不许报"健康"——未知就是未知。"""
    item = _item(_fetch(client, admin_headers), "backup_binlog")
    assert item["level"] == "unknown"
    assert "可能未启用" in item["summary"]


def test_stale_binlog_warns(client: TestClient, admin_headers: dict, project: Path):
    (project / "backups" / "binlog").mkdir()
    _dump(project, "binlog/mysql-bin.000124", hours_ago=5)  # 另一种真实前缀
    assert _item(_fetch(client, admin_headers), "backup_binlog")["level"] == "warn"


def test_failed_drill_is_critical(client: TestClient, admin_headers: dict, project: Path):
    (project / "backups" / "restore-check.log").write_text(
        "[2026-12-05 02:00:00] ✅ 恢复演练通过\n[2026-12-05 03:00:00] ❌ 恢复演练失败\n",
        encoding="utf-8",
    )
    item = _item(_fetch(client, admin_headers), "restore_check")
    assert item["level"] == "critical"
    assert item["detail"]["passed"] is False
    assert item["detail"]["at"] == "2026-12-05 03:00:00"


def test_missing_drill_log_is_unknown(client: TestClient, admin_headers: dict, project: Path):
    item = _item(_fetch(client, admin_headers), "restore_check")
    assert item["level"] == "unknown"
    assert "还没有演练记录" in item["summary"]


def test_missing_alert_scripts_warn_but_do_not_claim_channel(
    client: TestClient, admin_headers: dict, project: Path
):
    item = _item(_fetch(client, admin_headers), "alert_channel")
    assert item["level"] == "warn"
    # 关键：不得假装知道 webhook 通不通
    assert item["detail"]["webhook"] == "cron-injected"
    assert "应用侧不可见" in item["hint"]


def test_disk_item_reports_threshold(client: TestClient, admin_headers: dict, project: Path):
    item = _item(_fetch(client, admin_headers), "disk")
    assert item["detail"]["threshold"] == 85
    assert 0 <= item["detail"]["used_percent"] <= 100
    assert item["level"] in {"ok", "warn", "critical"}


def test_overall_takes_worst_but_ignores_unknown(
    client: TestClient, admin_headers: dict, project: Path
):
    """unknown（未启用）不该把 overall 拉成异常；warn/critical 取最差。"""
    _dump(project, "dmkwords_full_x.sql.gz", hours_ago=3)  # ok
    # 同上：演练记录用当前时间，否则超过 7 天会从 ok 变 warn（X-37）
    (project / "backups" / "restore-check.log").write_text(
        f"[{datetime.now():%Y-%m-%d %H:%M:%S}] ✅ 恢复演练通过\n", encoding="utf-8"
    )
    for name in ("disk_alert.sh", "backup_status.sh", "log_alert.sh"):
        (project / "scripts" / name).write_text("#!/bin/bash\n", encoding="utf-8")
    data = _fetch(client, admin_headers)
    # binlog 缺 → unknown，但 overall 不应是 unknown
    assert _item(data, "backup_binlog")["level"] == "unknown"
    assert data["overall"] in {"ok", "warn"}  # 磁盘可能是 warn（机器水位取决于本机）


def test_stale_passed_drill_warns(client: TestClient, admin_headers: dict, project: Path):
    """X-37：三个月前"通过"不能一直是绿的——超过 7 天未再演练 → warn（记录仍如实展示）。"""
    from datetime import datetime, timedelta

    old = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S")
    (project / "backups" / "restore-check.log").write_text(
        f"[{old}] ✅ 恢复演练通过（备份可恢复且数据一致）\n", encoding="utf-8"
    )
    item = _item(_fetch(client, admin_headers), "restore_check")
    assert item["level"] == "warn", item
    assert item["detail"]["age_days"] >= 9
    assert "未再演练" in item["summary"]


def test_unresolved_dead_letter_is_critical(client: TestClient, admin_headers: dict):
    """X-38：未销项死信直接红——跨域副作用失败就是数据静默缺失。"""
    from backend.common.notification_models import DeadLetter
    from backend.database import get_session

    with get_session() as db:
        db.add(DeadLetter(event_type="audit.requested", handler_name="x", error="boom"))
        db.commit()
    item = _item(_fetch(client, admin_headers), "dead_letters")
    assert item["level"] == "critical"
    assert item["detail"]["unresolved"] == 1

    with get_session() as db:
        row = db.query(DeadLetter).first()
        row.handled_at = __import__("datetime").datetime.now()
        db.commit()
    assert _item(_fetch(client, admin_headers), "dead_letters")["level"] == "ok"
