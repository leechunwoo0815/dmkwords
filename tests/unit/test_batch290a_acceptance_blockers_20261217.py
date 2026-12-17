# tests/unit/test_batch290a_acceptance_blockers_20261217.py — 批 290A 验收阻断缺陷收口
"""S600–S696 端到端模拟审查 P0-03～P0-14 的后端回归判据（批 290A，2026-12-17）。"""

from __future__ import annotations

from datetime import datetime, timedelta
from io import BytesIO

from fastapi.testclient import TestClient

from tests.unit.test_wm10_concurrency import _db, _family, _h, _pay_deposit


def test_p0_03_audit_logs_child_id_aggregates_related_targets(client: TestClient):
    """S628：档案抽屉时间线按 child_id 聚合订单/押金等关联对象审计，不串到别的孩子。"""
    h = _h(client)
    _p, c, _mini = _family(client, h, "13800029001", "时间线孩")
    _p2, c2, _m2 = _family(client, h, "13800029002", "时间线别孩")
    o = client.post(
        "/api/admin/orders",
        json={"child_id": c["id"], "order_type": "observation_fee"},
        headers=h,
    ).json()
    assert (
        client.post(
            f"/api/admin/orders/{o['id']}/confirm-payment",
            json={"pay_method": "scan"},
            headers=h,
        ).status_code
        == 200
    )
    _pay_deposit(client, h, c["id"])

    r = client.get(
        "/api/admin/audit-logs",
        params={"child_id": c["id"], "page_size": 100},
        headers=h,
    )
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    actions = {i["action"] for i in items}
    assert {"child.create", "order.create", "order.confirm_payment", "deposit.pay"} <= actions
    targets = {(i["target_type"], i["target_id"]) for i in items}
    assert ("child", str(c["id"])) in targets
    assert ("order", o["order_no"]) in targets
    assert ("child", str(c2["id"])) not in targets, "不得混入其他孩子的审计"
    assert all(i["target_id"] != str(c2["id"]) for i in items)


def test_p0_04_media_import_cleanup_periodic_task(db):
    """S652：周期任务把心跳超 30 分钟的 running 导入任务置 failed，未超时不动。"""
    from backend.domain.catalog.models import BookMediaImportJob
    from backend.tasks.registry import TASKS, cleanup_stale_media_imports

    spec = TASKS["media_import_cleanup"]
    assert spec.group == "系统"
    assert spec.interval_seconds == 300
    assert spec.fn is cleanup_stale_media_imports
    now = datetime.now()
    stale = BookMediaImportJob(
        status=BookMediaImportJob.STATUS_RUNNING,
        source_name="stale-290a.zip",
        result_json="[]",
        heartbeat_at=now - timedelta(minutes=31),
    )
    fresh = BookMediaImportJob(
        status=BookMediaImportJob.STATUS_RUNNING,
        source_name="fresh-290a.zip",
        result_json="[]",
        heartbeat_at=now - timedelta(minutes=29),
    )
    db.add_all([stale, fresh])
    db.commit()

    assert spec.fn(db) == 1
    db.expire_all()
    assert db.get(BookMediaImportJob, stale.id).status == BookMediaImportJob.STATUS_FAILED
    assert db.get(BookMediaImportJob, fresh.id).status == BookMediaImportJob.STATUS_RUNNING
    assert "心跳超时" in (db.get(BookMediaImportJob, stale.id).error or "")


def test_p0_05_write_invalidates_dashboard_cache_and_charts_fresh(client: TestClient, monkeypatch):
    """S660：成功写请求清 overview/charts 缓存；charts `?fresh=1` 立即重算并清 overview。"""
    from backend.domain.admin.charts_service import DashboardChartsService
    from backend.domain.admin.service import DashboardService, invalidate_dashboard_cache

    h = _h(client)
    calls = {"overview": 0, "charts": 0}
    orig_overview = DashboardService._overview_uncached
    orig_charts = DashboardChartsService._charts_uncached

    def wrapped_overview(self):
        calls["overview"] += 1
        return orig_overview(self)

    def wrapped_charts(self, days, top):
        calls["charts"] += 1
        return orig_charts(self, days, top)

    monkeypatch.setattr(DashboardService, "_overview_uncached", wrapped_overview)
    monkeypatch.setattr(DashboardChartsService, "_charts_uncached", wrapped_charts)
    invalidate_dashboard_cache()

    assert client.get("/api/admin/dashboard", headers=h).status_code == 200
    assert client.get("/api/admin/dashboard/charts", headers=h).status_code == 200
    base = dict(calls)
    # 读请求 60s 内命中缓存
    client.get("/api/admin/dashboard", headers=h)
    client.get("/api/admin/dashboard/charts", headers=h)
    assert calls == base, "读请求不得清仪表盘缓存"

    # 成功写请求 → 两处缓存立即失效
    created = client.post(
        "/api/admin/members/parents",
        json={"name": "缓存家长", "phone": "13800029003"},
        headers=h,
    )
    assert created.status_code == 200, created.text
    client.get("/api/admin/dashboard", headers=h)
    client.get("/api/admin/dashboard/charts", headers=h)
    assert calls["overview"] == base["overview"] + 1, "写后 overview 必须重算"
    assert calls["charts"] == base["charts"] + 1, "写后 charts 必须重算"

    # charts ?fresh=1 立即重算（并顺带清 overview）
    after_write = dict(calls)
    client.get("/api/admin/dashboard", headers=h)
    client.get("/api/admin/dashboard/charts", headers=h)
    assert calls == after_write, "刚重算后应再次命中缓存"
    r = client.get("/api/admin/dashboard/charts", params={"fresh": "true"}, headers=h)
    assert r.status_code == 200, r.text
    assert calls["charts"] == after_write["charts"] + 1, "charts ?fresh=1 必须强制重算"
    client.get("/api/admin/dashboard", headers=h)
    assert calls["overview"] == after_write["overview"] + 1, "charts fresh 也应清 overview"


def test_p0_06_dispatch_exception_keeps_pending_for_retry(monkeypatch):
    """S663：微信派发抛异常保持 pending + 记录原因，补偿任务可重派（不再静默丢失）。"""
    from backend.common import notifications as notif
    from backend.common.notification_models import Notification
    from backend.database import get_session
    from backend.domain.identity.models import Parent
    from backend.tasks import wechat_pending_retry as retry_mod

    monkeypatch.setattr(notif, "_dispatch_pending", lambda pending: None)
    with get_session() as db:
        parent = Parent(name="待重试家长", phone="13800029004", wechat_openid="openid-290a")
        db.add(parent)
        db.commit()
        parent_id = parent.id
        assert notif.NotificationService(db).send(
            parent_id=parent_id,
            scene="p290a.dispatch.pending",
            title="待派发",
            content="内容",
            category=Notification.CATEGORY_OTHER,
            openid="openid-290a",
        )
        db.commit()
        row = db.query(Notification).filter(Notification.scene == "p290a.dispatch.pending").one()
        assert row.wechat_status == Notification.WECHAT_PENDING
        nid = row.id

    def boom(*args, **kwargs):
        raise RuntimeError("微信网关不可达")

    monkeypatch.setattr("backend.integrations.wechat.subscribe.push_subscribe_message", boom)
    with get_session() as db:
        notif._dispatch_wechat(db, nid, "待派发", "内容", "openid-290a", "p290a.dispatch.pending")
        db.commit()
        db.expire_all()
        row = db.query(Notification).filter(Notification.id == nid).one()
        assert row.wechat_status == Notification.WECHAT_PENDING, "异常后必须保持 pending 等补偿"
        assert "微信网关不可达" in (row.wechat_error or "")
        assert "待重试" in (row.wechat_error or "")
        row.create_time = datetime.now() - timedelta(seconds=120)
        db.commit()

    captured: list = []
    monkeypatch.setattr(retry_mod, "_dispatch_pending", lambda pending: captured.extend(pending))
    with get_session() as db:
        assert retry_mod.retry_pending_wechat(db, min_age_seconds=60) >= 1
        assert any(item[0] == nid for item in captured), "补偿任务必须捡起 pending 行重派"


def test_p0_12_ledger_export_status_child_filter_and_list_child_id(client: TestClient):
    """S692：押金导出按 child_id/status 过滤（所见即所导）；非法状态 422；列表支持 child_id。"""
    from openpyxl import load_workbook

    h = _h(client)
    _p1, c1, _m1 = _family(client, h, "13800029005", "导出状态甲孩")
    _p2, c2, _m2 = _family(client, h, "13800029006", "导出状态乙孩")
    _pay_deposit(client, h, c1["id"])
    _pay_deposit(client, h, c2["id"])
    ded = client.post(
        f"/api/admin/deposits/children/{c1['id']}/deduct",
        json={"amount": "10", "reason": "页角破损", "client_request_id": "p012-status-deduct"},
        headers=h,
    )
    assert ded.status_code == 200, ded.text

    listing = client.get("/api/admin/deposits", params={"child_id": c1["id"]}, headers=h)
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["total"] == 1 and body["items"][0]["child_id"] == c1["id"]

    def _export_rows(params: dict) -> list[list]:
        resp = client.get("/api/admin/deposits/ledgers/export", params=params, headers=h)
        assert resp.status_code == 200, resp.text
        wb = load_workbook(BytesIO(resp.content))
        ws = wb["押金台账"]
        values = [list(row) for row in ws.iter_rows(values_only=True)]
        return [row for row in values[1:] if isinstance(row[0], int)]

    # child_id + status 命中（c1 已扣款 → partially_deducted）
    rows = _export_rows({"child_id": c1["id"], "status": "partially_deducted"})
    assert rows and all(row[1] == "导出状态甲孩" for row in rows)
    # 同一孩子 + 不匹配状态 → 0 行（状态筛选真实生效）
    assert _export_rows({"child_id": c1["id"], "status": "paid"}) == []
    # c2 仍为 paid
    rows2 = _export_rows({"child_id": c2["id"], "status": "paid"})
    assert rows2 and all(row[1] == "导出状态乙孩" for row in rows2)
    # 非法状态 422
    bad = client.get("/api/admin/deposits/ledgers/export", params={"status": "bogus"}, headers=h)
    assert bad.status_code == 422, bad.text


def test_p0_13_async_refund_finalize_preserves_manual_override_audit(
    client: TestClient, monkeypatch
):
    """S686：走真实 execute(manual_override=True) 进入 processing → 网关回调落终态，
    `refund.execute` 审计的 manual_override=true 来自执行路径（批 293 P2-10：不再直接改库造字段）。"""
    import json

    from backend.domain.admin.models import AuditLog
    from backend.domain.identity import refund_online
    from backend.domain.identity.models import RefundRequest
    from backend.domain.identity.wm10_service import RefundService
    from tests.unit.test_wm12_refund_reconcile import _online_paid_order, _stub_gateway

    h = _h(client)
    with _db() as db:
        _parent, _child, mini, order_row = _online_paid_order(client, db, phone="13800029007")
        order_id = order_row.id
    rr = client.post(
        "/api/miniapp/refund-requests",
        json={"child_id": _child["id"], "order_id": order_id, "reason": "异步放行测试"},
        headers=mini,
    )
    assert rr.status_code == 200, rr.text
    rid = rr.json()["id"]
    assert (
        client.post(
            f"/api/admin/refund-requests/{rid}/review",
            json={"approve": True, "remark": "同意"},
            headers=h,
        ).status_code
        == 200
    )
    # 网关回 PROCESSING（已受理，钱在途）→ execute 用真实路径落 processing + manual_override=true
    _stub_gateway(monkeypatch, success=True, state="PROCESSING", refund_id="wx_manual_override")
    ex = client.post(
        f"/api/admin/refund-requests/{rid}/execute",
        json={"success": True, "remark": "人工放行", "manual_override": True},
        headers=h,
    )
    assert ex.status_code == 200, ex.text
    assert ex.json()["status"] == RefundRequest.STATUS_PROCESSING, ex.text
    with _db() as db:
        req = db.query(RefundRequest).filter(RefundRequest.id == rid).first()
        assert req.status == RefundRequest.STATUS_PROCESSING
        assert req.manual_override is True, "execute 路径必须把人工放行标记落库"
        out_no = req.out_refund_no
        assert out_no, "execute 路径必须落网关退款单号"

    with _db() as db:
        result = refund_online.finalize_gateway_result(
            db,
            rid,
            success=True,
            remark="微信退款到账（模拟）",
            finalize=RefundService(db)._finalize_refund,
            expected_out_refund_no=out_no,
        )
        assert result["status"] == RefundRequest.STATUS_REFUNDED, result

    with _db() as db:
        log = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == "refund.execute",
                AuditLog.target_id == str(rid),
                AuditLog.is_deleted == 0,
            )
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert log is not None
        detail = json.loads(log.detail) if isinstance(log.detail, str) else log.detail
        assert detail.get("manual_override") is True, f"异步终态审计丢失放行标记：{detail}"
