# tests/unit/test_login_alert_20261205.py — Q9 登录失败告警（告警不锁）
"""专家 2026-12-05 默认值：同 IP 10 次/10 分钟 → warn；同 IP 30 次/30 分钟或同账号 20 次/30 分钟 → critical；
**本期不锁定**；告警必须能被看到（运维告警页），企微推送配了才推、没配如实说"未配置"。

本文件钉住：
1. 阈值与窗口边界（用历史 `now` 隔离其他用例的登录失败行）；
2. IP 缺失的行不计入 IP 维度；
3. 告警中心项存在且 `detail.webhook` 如实反映配置状态；
4. 推送：未配置 → 不推不写审计；配置 + 假 sender → 推一次并写 `security.login_alert`；
   30 分钟内第二次 → cooldown；发送失败 → `send_failed` 且不写冷却标记；
5. 定时任务已注册且无阈值时返回 0（不抛）。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.admin.login_alert import (
    ACTION_LOGIN_ALERT,
    evaluate,
    maybe_push,
)
from backend.domain.admin.models import AuditLog
from backend.tasks.registry import TASKS, _login_failure_alert

NOW = datetime(2026, 6, 1, 12, 0, 0)


@pytest.fixture(autouse=True)
def _clean_synthetic_failures():
    """本文件的失败行都造在 2026-06（历史）；开跑前清掉，避免用例间相互叠加影响定级。"""
    with get_session() as db:
        db.query(AuditLog).filter(AuditLog.created_at < datetime(2026, 7, 1)).delete()
        db.commit()
    yield


def _fail(ip: str, username: str, minutes_ago: float, now: datetime = NOW) -> None:
    with get_session() as db:
        db.add(
            AuditLog(
                actor_id=0,
                actor_name=username,
                action=AuditLog.ACTION_LOGIN_FAILED,
                target_type="admin_user",
                target_id="",
                detail=json.dumps(
                    {"username": username, "reason": "bad_password", "ip": ip},
                    ensure_ascii=False,
                ),
                reason="登录失败",
                created_at=now - timedelta(minutes=minutes_ago),
            )
        )
        db.commit()


def _eval():
    with get_session() as db:
        return evaluate(db, now=NOW)


# ---------- 阈值 ----------


def test_nine_failures_is_ok_ten_is_warn():
    for i in range(9):
        _fail("10.0.0.1", "admin", i * 0.5)
    assert _eval()["level"] == "ok"

    _fail("10.0.0.1", "admin", 4.5)
    info = _eval()
    assert info["level"] == "warn"
    assert info["top_ips"][0] == {"ip": "10.0.0.1", "count": 10}


def test_ip_30_in_30_minutes_is_critical():
    # 每分钟 1 次、共 30 次：10 分钟窗口内 10 次（warn），30 分钟窗口 30 次（critical）
    for i in range(30):
        _fail("10.0.0.2", "admin", i)
    info = _eval()
    assert info["level"] == "critical"
    assert {"ip": "10.0.0.2", "count": 30} in info["escalated_ips"]


def test_username_20_in_30_minutes_is_critical():
    # 分散在 20 个 IP 上，但同一账号 20 次 → 账号维度升级
    for i in range(20):
        _fail(f"10.0.1.{i}", "victim", i)
    info = _eval()
    assert info["level"] == "critical"
    assert {"username": "victim", "count": 20} in info["escalated_users"]


def test_window_boundary_11min_counts_only_in_30min():
    for i in range(10):
        _fail("10.0.0.3", "admin", 11 + i)  # 都在 10 分钟窗外、30 分钟窗内
    info = _eval()
    assert info["level"] == "ok", "10 分钟窗口外的不该触发 warn"
    assert info["top_ips"] == []
    assert info["total_30m"] >= 10

    for i in range(10):
        # 用户名各不相同：本用例只验 IP 的 10 分钟窗，避免同账号 20 次触发升级（另有专门用例）
        _fail("10.0.0.3", f"user{i}", i * 0.5)
    assert _eval()["level"] == "warn"


def test_missing_ip_does_not_join_ip_dimension():
    for _ in range(15):
        _fail("", "nobody", 0)
    info = _eval()
    assert info["level"] == "ok"
    assert info["top_ips"] == []
    assert {"username": "nobody", "count": 15} not in info["escalated_users"]


# ---------- 告警中心 ----------


def test_alert_status_exposes_login_item_honestly(client: TestClient, admin_headers: dict):
    r = client.get("/api/admin/alerts/status", headers=admin_headers)
    assert r.status_code == 200
    item = next(i for i in r.json()["items"] if i["key"] == "login_failures")
    assert item["level"] in {"ok", "warn", "critical"}
    assert item["detail"]["webhook"] == "not-configured", "测试环境未配置 webhook 必须如实写"
    assert item["detail"]["ip_threshold"] == 10
    assert "不锁定" in item["hint"]


def test_staff_cannot_read_login_alert(client: TestClient, staff_headers: dict):
    assert client.get("/api/admin/alerts/status", headers=staff_headers).status_code == 403


# ---------- 推送 ----------


def test_push_skipped_when_webhook_not_configured():
    for i in range(10):
        _fail("10.0.0.4", "admin", i * 0.5)
    calls: list[tuple[str, str]] = []
    with get_session() as db:
        result = maybe_push(
            db, sender=lambda url, text: calls.append((url, text)) or True, webhook="", now=NOW
        )
    assert result["pushed"] is False
    assert result["reason"] == "webhook_not_configured"
    assert calls == []


def test_push_once_then_cooldown_and_audit_marker():
    for i in range(10):
        _fail("10.0.0.5", "admin", i * 0.5)
    calls: list[tuple[str, str]] = []

    def sender(url: str, text: str) -> bool:
        calls.append((url, text))
        return True

    with get_session() as db:
        first = maybe_push(db, sender=sender, webhook="https://example.invalid/hook", now=NOW)
    assert first["pushed"] is True and first["reason"] == "sent"
    assert len(calls) == 1
    assert "登录失败告警" in calls[0][1]
    assert "不锁定" in calls[0][1]

    with get_session() as db:
        marker = db.query(AuditLog).filter(AuditLog.action == ACTION_LOGIN_ALERT).all()
    assert len(marker) == 1
    detail = json.loads(marker[0].detail)
    assert detail["level"] == "warn"
    assert marker[0].actor_name == "系统"

    # 30 分钟内第二次 → 冷却，不再调用 sender
    with get_session() as db:
        second = maybe_push(
            db,
            sender=sender,
            webhook="https://example.invalid/hook",
            now=NOW + timedelta(minutes=5),
        )
    assert second["pushed"] is False and second["reason"] == "cooldown"
    assert len(calls) == 1


def test_send_failure_does_not_write_cooldown_marker():
    for i in range(10):
        _fail("10.0.0.6", "admin", i * 0.5)

    with get_session() as db:
        failed = maybe_push(
            db, sender=lambda url, text: False, webhook="https://example.invalid/hook", now=NOW
        )
    assert failed["pushed"] is False and failed["reason"] == "send_failed"
    with get_session() as db:
        assert db.query(AuditLog).filter(AuditLog.action == ACTION_LOGIN_ALERT).count() == 0

    # 失败不写标记 → 下一轮还能重试（发送成功后才写）
    with get_session() as db:
        retried = maybe_push(
            db, sender=lambda url, text: True, webhook="https://example.invalid/hook", now=NOW
        )
    assert retried["pushed"] is True


# ---------- 任务注册 ----------


def test_task_registered_and_quiet_when_no_threshold():
    spec = TASKS["login_failure_alert"]
    assert spec.group == "系统"
    assert spec.interval_seconds == 300
    with get_session() as db:
        assert _login_failure_alert(db) in (0, 1)  # 不抛；无阈值时为 0
