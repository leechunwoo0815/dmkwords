# tests/unit/test_batch270_alerts_20261210.py — P2 监控阈值 + 通知投递失败（批 270）
"""告警中心补两条可见性判据（只读聚合，不发告警）：

1. `resources`：CPU/内存/inode 从最新 `system_metrics` 读；内存 ≥95% 异常、≥90% 注意；
   采样过期 >10 分钟或无采样 = 未知（采样器停摆不能假装健康）。
2. `notification_failures`：`wechat_status=failed` 近 24h 0=正常、1–5=注意、>5=异常；
   detail 带通道开关与最后错误；通道关闭时文案明说「仅站内信」。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.common.notification_models import Notification
from backend.database import get_session
from backend.domain.admin.alert_service import AlertStatusService
from backend.domain.admin.models import SystemMetric


def _items() -> dict[str, dict]:
    with get_session() as db:
        body = AlertStatusService(db).status()
    return {item["key"]: item for item in body["items"]}


def test_resources_high_memory_is_critical(client: TestClient):
    with get_session() as db:
        db.query(SystemMetric).delete()
        db.add(
            SystemMetric(
                collected_at=datetime.now(),
                cpu_percent=12.0,
                mem_total_mb=1000,
                mem_used_mb=960,
                inode_percent=10.0,
            )
        )
        db.commit()

    item = _items()["resources"]
    assert item["level"] == "critical", item
    assert item["detail"]["mem_percent"] == 96.0
    assert item["detail"]["thresholds"]["mem_critical"] == 95


def test_resources_stale_sample_is_unknown(client: TestClient):
    with get_session() as db:
        db.query(SystemMetric).delete()
        db.add(
            SystemMetric(
                collected_at=datetime.now() - timedelta(minutes=20),
                cpu_percent=1.0,
                mem_total_mb=1000,
                mem_used_mb=100,
                inode_percent=1.0,
            )
        )
        db.commit()

    item = _items()["resources"]
    assert item["level"] == "unknown", item
    assert "过期" in item["summary"]


def test_notification_failures_warn_then_critical(client: TestClient):
    now = datetime.now()
    with get_session() as db:
        db.query(Notification).delete()
        for i in range(3):
            db.add(
                Notification(
                    parent_id=1,
                    scene=f"audit.failed.{i}",
                    title="投递失败",
                    wechat_status=Notification.WECHAT_FAILED,
                    wechat_error="43004 require subscribe",
                    dedup_key=f"k{i}",
                    create_time=now - timedelta(hours=1),
                )
            )
        db.add(
            Notification(
                parent_id=1,
                scene="audit.failed.old",
                title="一周前失败",
                wechat_status=Notification.WECHAT_FAILED,
                wechat_error="old",
                dedup_key="old",
                create_time=now - timedelta(days=8),
            )
        )
        db.commit()

    item = _items()["notification_failures"]
    assert item["level"] == "warn", item
    assert item["detail"]["failed_24h"] == 3
    assert item["detail"]["failed_7d"] == 3, "8 天前那条不计入 7 天窗口"
    assert item["detail"]["channel_enabled"] is False
    assert "仅站内信" in item["summary"]
    assert "43004" in item["detail"]["last_error"]

    with get_session() as db:
        for i in range(5):
            db.add(
                Notification(
                    parent_id=1,
                    scene=f"audit.failed.more.{i}",
                    title="投递失败",
                    wechat_status=Notification.WECHAT_FAILED,
                    wechat_error="timeout",
                    dedup_key=f"m{i}",
                    create_time=now - timedelta(minutes=30),
                )
            )
        db.commit()

    item = _items()["notification_failures"]
    assert item["level"] == "critical", item
    assert item["detail"]["failed_24h"] == 8
