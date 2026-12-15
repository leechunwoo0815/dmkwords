# tests/unit/test_system_monitor_window_20261202.py — 监控「自定义时间窗」（2026-12-02）
"""甲方要求：监控图不能只有 10 分钟，要能自由选 1 小时 / 12 小时 / 24 小时。

实现：`GET /api/admin/system/history?minutes=45`（5–1440），服务端按窗口长度自适应粒度，
响应带 `window_minutes` 作为窗口唯一口径。判据三条（去掉任一条即红）：
1. `minutes=45` → `window_minutes=45`、`step_seconds=60`（45 分钟窗口取 1 分钟粒度）；
2. 越界夹紧：`minutes=1` → 15？不——接口层 422（Query ge/le）；服务层夹 5–1440；
3. 不传 `minutes` 时行为不变（`hours=12` → `window_minutes=720`），旧调用方不被影响。
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.domain.admin.monitor_service import SystemMonitorService, _auto_step_seconds


def test_history_accepts_minute_window(client: TestClient, admin_headers):
    r = client.get("/api/admin/system/history", params={"minutes": 45}, headers=admin_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["window_minutes"] == 45, f"45 分钟窗口应回显 45，实 {body.get('window_minutes')}"
    assert body["step_seconds"] == 60, f"45 分钟应取 1 分钟粒度，实 {body['step_seconds']}"
    assert isinstance(body["points"], list)


def test_history_rejects_out_of_range_minutes(client: TestClient, admin_headers):
    for bad in (4, 1441):
        r = client.get("/api/admin/system/history", params={"minutes": bad}, headers=admin_headers)
        assert r.status_code == 422, f"minutes={bad} 应被接口拒绝，实 {r.status_code}"


def test_history_hours_path_unchanged(client: TestClient, admin_headers):
    r = client.get("/api/admin/system/history", params={"hours": 12}, headers=admin_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["window_minutes"] == 720, (
        f"hours=12 应等价 720 分钟，实 {body.get('window_minutes')}"
    )
    assert body["step_seconds"] == 300, f"12 小时应取 5 分钟粒度，实 {body['step_seconds']}"


def test_auto_step_seconds_boundaries():
    """粒度边界：点数不超 300 时的最小步长（60/120/300）。"""
    assert _auto_step_seconds(15 * 60) == 60
    assert _auto_step_seconds(60 * 60) == 60
    # 5h/60s = 300 点**恰好不超**上限 → 仍取 1 分钟（边界值按 ≤ 判，不是 <）
    assert _auto_step_seconds(5 * 3600) == 60
    assert _auto_step_seconds(5 * 3600 + 1) == 120
    assert _auto_step_seconds(6 * 3600) == 120
    assert _auto_step_seconds(12 * 3600) == 300
    assert _auto_step_seconds(24 * 3600) == 300


def test_service_clamps_minutes(client: TestClient):
    """服务层兜底：绕过接口直接调用也要夹在 5–1440。"""
    from backend.database import SessionLocal

    db = SessionLocal()
    try:
        low = SystemMonitorService(db).history(minutes=1)
        high = SystemMonitorService(db).history(minutes=9999)
        assert low["window_minutes"] == 5, low["window_minutes"]
        assert high["window_minutes"] == 1440, high["window_minutes"]
    finally:
        db.close()
