# tests/unit/test_system_monitor_20261124.py — FEAT-091 服务器资源监控
"""覆盖：权限、响应形状/脱敏、应用指标中间件排除面、采样写入/24h 清理、历史聚合。"""

from __future__ import annotations

from datetime import datetime, timedelta

from backend.database import SessionLocal
from backend.domain.admin.models import SystemMetric
from backend.domain.admin.monitor_sampler import sample_system_metrics
from backend.domain.admin.monitor_service import SystemMonitorService, collect_host_metrics
from backend.metrics import AppMetricsRegistry, app_metrics


def test_live_requires_auth_and_ops_view(client, admin_headers, staff_headers):
    """批 285：服务器监控属运维面（B-09），从 config.view 收到 ops.view（仅超管）。"""
    assert client.get("/api/admin/system/live").status_code == 401
    assert client.get("/api/admin/system/live", headers=staff_headers).status_code == 403
    resp = client.get("/api/admin/system/live", headers=admin_headers)
    assert resp.status_code == 200, resp.text


def test_live_shape_and_no_sensitive_fields(client, admin_headers):
    resp = client.get("/api/admin/system/live", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert set(body) == {
        "server_time",
        "host",
        "cpu",
        "memory",
        "disk",
        "network",
        "process_count",
        "processes",
        "mysql",
        "services",
        "app",
    }
    assert body["host"]["cpu_count"] >= 1
    assert body["memory"]["total_mb"] > 0
    assert body["disk"]["total_gb"] > 0
    assert set(body["app"]) == {
        "requests_1m",
        "errors_4xx_1m",
        "errors_5xx_1m",
        "p95_ms_1m",
        "window_seconds",
        "requests_today",
        "errors_today",
    }
    # 窗口长度必须落在 0–60 秒（轮转后立刻取会很小），前端据此折算「次/分」
    assert 0 <= body["app"]["window_seconds"] <= 60

    # 进程只允许 4 个字段；命令行/env 绝不能出现在响应里
    for proc in body["processes"]["top_cpu"] + body["processes"]["top_memory"]:
        assert set(proc) == {"pid", "name", "cpu_percent", "rss_mb"}
    assert "cmdline" not in resp.text
    assert "environ" not in resp.text


def test_app_metrics_registry_p95_and_reset():
    registry = AppMetricsRegistry()
    for _ in range(100):
        registry.record(200, 8)
    for _ in range(5):
        registry.record(500, 1200)

    snap = registry.snapshot()
    assert snap["requests"] == 105
    assert snap["errors_4xx"] == 0
    assert snap["errors_5xx"] == 5
    # 100/105 在 10ms 桶内 → P95 = 10ms（固定桶估算）
    assert snap["p95_ms"] == 10

    rotated = registry.snapshot_and_rotate()
    assert rotated["requests"] == 105
    assert registry.snapshot()["requests"] == 0
    assert registry.snapshot()["p95_ms"] == 0


def test_app_metrics_middleware_excludes_monitor_endpoints(client, admin_headers):
    app_metrics.reset()
    resp = client.get("/api/admin/system/live", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    assert app_metrics.snapshot()["requests"] == 0, "监控页自身请求不能计入应用指标"

    resp = client.get("/api/miniapp/configs")
    assert resp.status_code == 200, resp.text
    assert app_metrics.snapshot()["requests"] >= 1


def test_sampler_writes_and_purges_24h(monkeypatch):
    # 单测不跑调度器：把"逐次复核单实例锁"打桩为已持锁（锁丢失的路径见下一个用例）
    import backend.tasks.registry as registry_module

    monkeypatch.setattr(registry_module, "ensure_scheduler_lock", lambda: True)
    assert sample_system_metrics() == 1

    session = SessionLocal()
    try:
        row = session.query(SystemMetric).order_by(SystemMetric.id.desc()).first()
        assert row is not None
        assert row.mem_total_mb > 0
        assert row.collected_at is not None

        old = SystemMetric(collected_at=datetime.now() - timedelta(hours=25))
        session.add(old)
        session.commit()
        old_id = old.id
    finally:
        session.close()

    assert sample_system_metrics() == 1
    session = SessionLocal()
    try:
        assert session.get(SystemMetric, old_id) is None, "25 小时前的行必须被清理"
    finally:
        session.close()


def test_sampler_skips_when_scheduler_lock_lost(monkeypatch):
    """锁丢失时采样必须直接返回 0，否则两个副本会双写 system_metrics。"""
    import backend.tasks.registry as registry_module

    session = SessionLocal()
    try:
        before = session.query(SystemMetric).count()
    finally:
        session.close()

    monkeypatch.setattr(registry_module, "ensure_scheduler_lock", lambda: False)
    assert sample_system_metrics() == 0

    session = SessionLocal()
    try:
        assert session.query(SystemMetric).count() == before, "锁丢失时不允许写入采样"
    finally:
        session.close()


def test_history_aggregates_5_min_buckets():
    base = datetime.now().replace(second=0, microsecond=0)
    session = SessionLocal()
    try:
        for i in range(3):
            session.add(
                SystemMetric(
                    collected_at=base + timedelta(seconds=i * 10),
                    cpu_percent=10 + i,
                    app_requests=2,
                    app_4xx=0,
                    app_5xx=0,
                    app_p95_ms=30,
                )
            )
        session.add(
            SystemMetric(
                collected_at=base - timedelta(minutes=5),
                cpu_percent=50,
                app_requests=7,
                app_p95_ms=90,
            )
        )
        session.commit()
    finally:
        session.close()

    session = SessionLocal()
    try:
        data = SystemMonitorService(session).history(24)
        assert data["step_seconds"] == 300
        assert len(data["points"]) == 2
        assert data["points"][-1]["app_requests"] == 6
        assert data["points"][-1]["cpu_percent"] == 11.0
        assert data["points"][0]["app_requests"] == 7
        assert data["points"][0]["app_p95_ms"] == 90
    finally:
        session.close()


def test_history_hours_clamped():
    session = SessionLocal()
    try:
        service = SystemMonitorService(session)
        assert service.history(99)["hours"] == 24
        assert service.history(0)["hours"] == 1
    finally:
        session.close()


def test_rate_pair_guards_time_regression_and_counter_reset():
    """B1 回归：并发交错导致的时间回退 / 计数器重置不得产出假尖峰。"""
    from backend.domain.admin.monitor_service import _rate_pair

    # 正常：1 秒内 1024/2048 字节 → 1.0 / 2.0 kB/s
    r1, r2, base = _rate_pair(10.0, (9.0, 0, 0), 1024, 2048)
    assert round(r1, 2) == 1.0
    assert round(r2, 2) == 2.0
    assert base == (10.0, 1024, 2048)

    # 时间回退（后到的线程拿着更早的 now）：速率 0，基线保留时间更新的那一份
    r1, r2, base2 = _rate_pair(9.5, (10.0, 1024, 2048), 2048, 4096)
    assert (r1, r2) == (0.0, 0.0)
    assert base2 == (10.0, 1024, 2048)

    # 计数器重置（重启/网卡重建）：速率 0，基线换成新计数器
    r1, r2, base3 = _rate_pair(11.0, (10.0, 1024, 2048), 10, 20)
    assert (r1, r2) == (0.0, 0.0)
    assert base3 == (11.0, 10, 20)


def test_host_memory_breakdown_within_total():
    """used + cached 不得超过总量。

    Linux 上曾把 psutil.vm.used（= total - available，已含可回收缓存）再与
    buffers+cached 相加，生产 2G 机得到 61% + 45% = 106%，页面堆叠图把「空闲」挤成 0。
    这里锁死组成口径：used + cached <= total，且三者能铺满 100%。
    """
    mem = collect_host_metrics()["memory"]
    assert mem["total_mb"] > 0
    assert mem["used_mb"] >= 0
    assert mem["cached_mb"] >= 0
    assert mem["used_mb"] + mem["cached_mb"] <= mem["total_mb"], mem
    assert mem["available_mb"] <= mem["total_mb"]


def test_history_step_adapts_to_range():
    """回看越长聚合越粗：1h=60s、6h=120s、24h=300s（页面 30m/1h/6h/12h/24h 共用此端点）。"""
    session = SessionLocal()
    try:
        service = SystemMonitorService(session)
        assert service.history(1)["step_seconds"] == 60
        assert service.history(6)["step_seconds"] == 120
        assert service.history(12)["step_seconds"] == 300
        assert service.history(24)["step_seconds"] == 300
        # 点数上限 300：24h 仍是 300 秒粒度，不会退化成 60 秒 1440 点
        assert 24 * 3600 / service.history(24)["step_seconds"] <= 300
    finally:
        session.close()
