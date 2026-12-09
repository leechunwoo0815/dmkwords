# tests/unit/test_batch260_payment_20261209.py — 审计 P1-03/P1-04（第两百六十批，2026-12-09）
"""2026-12-08 外部审计剩余两项的回归判据。

P1-03 网关查询在锁内
    `refund_online.resolve_unknown` 原先把 `query_refund`（外部 HTTP，默认 30s 超时）放在
    `Child/Order/RefundRequest` 行锁内。网关一慢，这些行被锁住，人工退款执行、退款回调、
    退会审核全部排队，一条慢查单能拖停整条资金链路。
    判据：查单进行中，另一个会话对同一 Child/RefundRequest 行做
    `SELECT ... FOR UPDATE NOWAIT` 必须**立刻成功**（旧实现会抛 3572/1205）。

P1-04 退款通知 TOCTOU
    通知侧的"单号 == 当前提交"是**快照读**；检查完到 `finalize_gateway_result` 拿到行锁之间，
    管理员可能因上一笔失败而换号重提。旧号的迟到通知若不复查，会把**新提交**判成
    已退款/失败（钱可能还在路上）。
    判据：锁内复查（`expected_out_refund_no`）不一致 → ignored + 审计 + 状态不动；
    查单期间换号 → 本次查单结果标 STALE、不落终态。
"""

from __future__ import annotations

from sqlalchemy import text

from backend.domain.identity.models import Order, RefundRequest
from tests.unit.test_wm12_payment import _h
from tests.unit.test_wm12_refund_reconcile import (
    _apply_refund,
    _approve,
    _execute,
    _online_paid_order,
    _refund_row,
)
from tests.unit.test_wm12_review_fixes import _fail_gateway


def _probe_row_locks(refund_id: int, child_id: int) -> None:
    """另一个会话立刻拿两行的写锁；被别的事务占着会抛 3572（NOWAIT）。"""
    from backend.database import get_session

    s = get_session()
    try:
        s.execute(
            text("SELECT id FROM refund_requests WHERE id=:i FOR UPDATE NOWAIT"),
            {"i": refund_id},
        )
        s.execute(
            text("SELECT id FROM children WHERE id=:i FOR UPDATE NOWAIT"),
            {"i": child_id},
        )
        s.rollback()
    finally:
        s.close()


def _unknown_refund(client, db, monkeypatch, phone: str, *, refund_state: str = "PROCESSING"):
    """造一张"网关超时 → 未知态"的线上退款单，返回 (child, order, applied, req)。"""
    stub = _fail_gateway(monkeypatch, fail_times=1, query_found=False, refund_state=refund_state)
    _parent, child, mh, order = _online_paid_order(client, db, phone=phone)
    applied = _apply_refund(client, mh, order, child["id"])
    h = _h(client)
    _approve(client, h, applied["id"])
    _execute(client, h, applied["id"], remark="原路退")
    req = _refund_row(db, applied["id"])
    assert req.gateway_unknown_at is not None, "前置：网关超时必须进入未知态"
    return h, child, order, applied, req, stub


def test_query_gateway_runs_outside_row_locks(client, db, monkeypatch):
    """P1-03：查单期间不得持有 Child/RefundRequest 行锁（另一会话 NOWAIT 必须成功）。"""
    h, child, _order, applied, req, stub = _unknown_refund(client, db, monkeypatch, "13800009981")

    probe = {"ok": False, "error": ""}
    orig = stub.query_refund

    async def query_refund(out_refund_no):
        try:
            _probe_row_locks(req.id, child["id"])
            probe["ok"] = True
        except Exception as exc:  # noqa: BLE001 — 锁冲突按判据失败上报
            probe["error"] = str(exc)[:300]
            raise
        return await orig(out_refund_no)

    stub.query_refund = query_refund

    q = client.post(f"/api/admin/refund-requests/{applied['id']}/query-gateway", headers=h)
    assert q.status_code == 200, q.text
    assert probe["ok"] is True, f"查单时仍持有行锁（P1-03 回归）：{probe['error']}"
    # 查单结论照常落库（NOT_FOUND → failed），证明锁外查询没有改变业务语义
    assert q.json()["gateway_state"] == "NOT_FOUND", q.text
    assert _refund_row(db, applied["id"]).status == RefundRequest.STATUS_FAILED


def test_refund_notify_stale_number_ignored_under_lock(client, db, monkeypatch):
    """P1-04：换号重提后，旧号的迟到成功通知必须在**锁内**被拒（不改状态、不动订单）。"""
    from backend.domain.identity import refund_online
    from backend.domain.identity.wm10_service import RefundService

    h, _child, order, applied, req, _stub = _unknown_refund(client, db, monkeypatch, "13800009982")
    old_no = req.out_refund_no
    # 查单确认"未受理" → failed → 管理员重提（换新单号，新一笔执行中）
    q = client.post(f"/api/admin/refund-requests/{applied['id']}/query-gateway", headers=h)
    assert q.json()["gateway_state"] == "NOT_FOUND", q.text
    _execute(client, h, applied["id"], remark="查单后重试")
    req = _refund_row(db, applied["id"])
    assert req.status == RefundRequest.STATUS_PROCESSING, req.status
    assert req.out_refund_no != old_no and req.out_refund_no.endswith("-2-1"), req.out_refund_no

    result = refund_online.finalize_gateway_result(
        db,
        req.id,
        success=True,
        remark="旧号迟到成功通知",
        finalize=RefundService(db)._finalize_refund,
        expected_out_refund_no=old_no,
    )
    assert result["ignored"] is True, result
    assert result["reason"] == "out_refund_no_changed", result
    fresh = _refund_row(db, applied["id"])
    assert fresh.status == RefundRequest.STATUS_PROCESSING, "旧通知不得推进新提交"
    db.refresh(order)
    assert order.status == Order.STATUS_PAID, "钱还在路上，订单不得显示已退款"


def test_query_gateway_stale_result_not_applied(client, db, monkeypatch):
    """P1-03 配套：查单进行中退款单被换号 → 本次结果标 STALE，不落终态。"""
    import backend.common.async_utils as au

    h, _child, _order, applied, req, _stub = _unknown_refund(client, db, monkeypatch, "13800009983")
    orig_run = au.run_coro
    retried_no = f"RF{req.id}-9-1"

    def run_and_retry(coro):
        # 模拟"外部查单还没回、管理员已经把这一笔换号重提"
        from backend.database import get_session

        s = get_session()
        try:
            row = s.query(RefundRequest).filter(RefundRequest.id == req.id).first()
            row.out_refund_no = retried_no
            s.commit()
        finally:
            s.close()
        return orig_run(coro)

    monkeypatch.setattr(au, "run_coro", run_and_retry)

    q = client.post(f"/api/admin/refund-requests/{applied['id']}/query-gateway", headers=h)
    assert q.status_code == 200, q.text
    body = q.json()
    assert body["gateway_state"] == "STALE", body
    assert body["resolved"] is False, body
    fresh = _refund_row(db, applied["id"])
    assert fresh.out_refund_no == retried_no, "不得把旧单号的结果写到新提交上"
    assert fresh.status == RefundRequest.STATUS_PROCESSING, fresh.status
    assert fresh.gateway_unknown_at is not None, "未知态保持（等人工按当前单号重新查单）"
