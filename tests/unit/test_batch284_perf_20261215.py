# tests/unit/test_batch284_perf_20261215.py — 批 284（七维 P2 查询/聚合）
"""钉住四项性能修复：

1. 首页推荐 SQL 候选上限（不再全量 `.all()`）；
2. todo-counts 只查参与计数的场景 + 投影 5 列（里程碑不进查询）；
3. 退会/转让台账批量取孩子（O(N) → O(1)）；
4. 仪表盘 charts 60s TTL 缓存 + overview TTL 60s。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import event

from backend.database import engine


def _capture_sql():
    statements: list[str] = []

    def _before(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _before)
    return statements, _before


def _stop_capture(hook) -> None:
    event.remove(engine, "before_cursor_execute", hook)


def test_home_recommend_candidate_cap(db, monkeypatch):
    from backend.domain.catalog import home_recommend as hr
    from backend.domain.catalog.models import Book

    for i in range(5):
        db.add(
            Book(
                title=f"近档{i}",
                word_count=100,
                status=Book.STATUS_ON,
                ar_min=1.0,
                ar_max=1.0,
            )
        )
    for i in range(5):
        db.add(
            Book(
                title=f"远档{i}",
                word_count=100,
                status=Book.STATUS_ON,
                ar_min=3.0,
                ar_max=3.0,
            )
        )
    db.commit()

    monkeypatch.setattr(hr, "MAX_CANDIDATES", 3)
    rows = hr._auto_books(
        db,
        child_id=1,
        child_ar=1.0,
        window=2.0,
        excluded=set(),
        skip_ids=set(),
        need=10,
        day=date.today(),
    )
    assert len(rows) == 3, f"候选上限 3 应只取 3 本，实 {len(rows)}"
    assert all(hr._distance(b, 1.0) == 0 for b in rows), "候选窗必须优先最近档，不能被远档挤占"


def test_todo_counts_excludes_notice_scenes(client, admin_headers, db):
    from backend.common.admin_notification_models import AdminNotification

    db.add(
        AdminNotification(
            scene=AdminNotification.SCENE_MILESTONE_ACHIEVED,
            title="里程碑知会",
            ref_type="child",
            ref_id="1",
        )
    )
    db.commit()

    statements, hook = _capture_sql()
    try:
        r = client.get("/api/admin/todo-counts", headers=admin_headers)
    finally:
        _stop_capture(hook)
    assert r.status_code == 200, r.text
    assert not any("admin.milestone_achieved" in s for s in statements), (
        "里程碑知会不应进入 todo-counts 查询（它永不销项，会把历史全量读回来）"
    )


def test_withdrawal_admin_list_batches_children(db):
    from backend.domain.identity.models import Child, Parent, WithdrawalRequest
    from backend.domain.identity.wm10_withdrawal_service import WithdrawalService

    parent = Parent(name="批量家长", phone="13900002841")
    db.add(parent)
    db.flush()
    children = [Child(parent_id=parent.id, name=f"退会孩{i}") for i in range(10)]
    db.add_all(children)
    db.flush()
    now = datetime.now()
    db.add_all(
        [
            WithdrawalRequest(
                child_id=c.id, status=WithdrawalRequest.STATUS_APPLYING, created_at=now
            )
            for c in children
        ]
    )
    db.commit()

    statements, hook = _capture_sql()
    try:
        rows, total = WithdrawalService(db).admin_list()
    finally:
        _stop_capture(hook)
    assert total == 10 and len(rows) == 10
    child_selects = [s for s in statements if "FROM children" in s]
    assert len(child_selects) == 1, f"10 行台账应只批量查一次孩子，实 {len(child_selects)} 次"


def test_transfer_admin_list_batches_children(db):
    from backend.domain.identity.models import Child, Parent, TransferRequest
    from backend.domain.identity.transfer_service import TransferService

    parent = Parent(name="转让家长", phone="13900002842")
    db.add(parent)
    db.flush()
    children = [Child(parent_id=parent.id, name=f"转让孩{i}") for i in range(6)]
    db.add_all(children)
    db.flush()
    db.add_all(
        [
            TransferRequest(
                source_child_id=children[i].id,
                target_child_id=children[i + 1].id,
                status=TransferRequest.STATUS_PENDING,
                expires_at=datetime.now() + timedelta(hours=72),
            )
            for i in range(5)
        ]
    )
    db.commit()

    statements, hook = _capture_sql()
    try:
        rows, total = TransferService(db).admin_list()
    finally:
        _stop_capture(hook)
    assert total == 5 and len(rows) == 5
    child_selects = [s for s in statements if "FROM children" in s]
    assert len(child_selects) == 1, f"5 行转让台账应只批量查一次孩子，实 {len(child_selects)} 次"


def test_dashboard_charts_cache_and_ttl(monkeypatch):
    from backend.database import get_session
    from backend.domain.admin.charts_service import (
        CHARTS_TTL_SECONDS,
        DashboardChartsService,
        invalidate_charts_cache,
    )
    from backend.domain.admin.service import DASHBOARD_TTL_SECONDS, invalidate_dashboard_cache

    assert CHARTS_TTL_SECONDS == 60
    assert DASHBOARD_TTL_SECONDS == 60

    calls = {"n": 0}
    original = DashboardChartsService._charts_uncached

    def wrapped(self, days, top):
        calls["n"] += 1
        return original(self, days, top)

    monkeypatch.setattr(DashboardChartsService, "_charts_uncached", wrapped)
    invalidate_charts_cache()
    with get_session() as db:
        svc = DashboardChartsService(db)
        svc.charts(days=14, top=5)
        svc.charts(days=14, top=5)
        assert calls["n"] == 1, "60s 内同参数应命中缓存"
        invalidate_dashboard_cache()  # 统一失效函数必须同时清 charts
        svc.charts(days=14, top=5)
        assert calls["n"] == 2, "失效后应重算"
