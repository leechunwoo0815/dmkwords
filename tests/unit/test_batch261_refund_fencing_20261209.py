# tests/unit/test_batch261_refund_fencing_20261209.py — 批 261 P0-01（退款提交指纹）
"""2026-12-09 专家审计 P0-01 的回归判据。

竞态链（修复前）：
  1. 管理员 A 执行退款：置 `processing`、写 `out_refund_no=RF{id}-1-1`，锁外调微信；
  2. 管理员 B 同时查单：微信尚未受理 → `NOT_FOUND` → `resolve_unknown` 把该单置 `failed`；
  3. B 换号重提（`RF{id}-2-1`），第二笔钱开始走；
  4. A 的首次响应（SUCCESS）迟到：Phase 3 只判"状态不是 refunded"就直接 finalize，
     把 **attempt 2** 结算为已退款；attempt 2 的回调又被幂等忽略 → 两个单号各出款一次。

修复：Phase 1 落 `gateway_submitting_at`（在途指纹）；在途 TTL 内查单返回 `SUBMITTING`；
Phase 3 锁内先核对"响应仍属于当前 attempt"，不一致只写 `refund.submit_stale_ignored`。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from backend.common.system_models import AuditLog
from backend.domain.identity.models import Order, RefundRequest
from backend.domain.identity.refund_online import SUBMIT_INFLIGHT_TTL
from tests.unit.test_wm12_payment import _h
from tests.unit.test_wm12_refund_reconcile import (
    _apply_refund,
    _approve,
    _execute,
    _online_paid_order,
    _refund_row,
    _stub_gateway,
)
from tests.unit.test_wm12_review_fixes import _fail_gateway


def _unknown_refund(client, db, monkeypatch, phone: str):
    """造一张"网关超时 → 未知态"的线上退款单。"""
    stub = _fail_gateway(monkeypatch, fail_times=1, query_found=False)
    _parent, child, mh, order = _online_paid_order(client, db, phone=phone)
    applied = _apply_refund(client, mh, order, child["id"])
    h = _h(client)
    _approve(client, h, applied["id"])
    _execute(client, h, applied["id"], remark="原路退")
    req = _refund_row(db, applied["id"])
    assert req.gateway_unknown_at is not None, "前置：网关超时必须进入未知态"
    assert req.gateway_submitting_at is None, "响应已收口（异常也算收口），在途指纹必须清掉"
    return h, child, order, applied, req, stub


def test_query_refused_while_submit_in_flight(client, db, monkeypatch):
    """P0-01：首次提交在途时查单必须返回 SUBMITTING，且不得调网关/不得落 failed。"""
    h, _child, _order, applied, req, stub = _unknown_refund(client, db, monkeypatch, "13800009971")
    req.gateway_submitting_at = datetime.now()
    db.commit()

    q = client.post(f"/api/admin/refund-requests/{applied['id']}/query-gateway", headers=h)
    assert q.status_code == 200, q.text
    body = q.json()
    assert body["gateway_state"] == "SUBMITTING", body
    assert body["resolved"] is False, body
    assert "在途" in body["note"], body
    assert stub.query_calls == 0, "在途期间不得调外部查单"

    fresh = _refund_row(db, applied["id"])
    assert fresh.status == RefundRequest.STATUS_PROCESSING, "不得把在途单判 failed"
    assert fresh.out_refund_no == req.out_refund_no
    assert fresh.gateway_unknown_at is not None, "未知态保持"


def test_query_allowed_after_inflight_ttl(client, db, monkeypatch):
    """P0-01：在途指纹过期（进程崩溃残留）后，查单必须能恢复。"""
    h, _child, _order, applied, _req, stub = _unknown_refund(client, db, monkeypatch, "13800009972")
    row = _refund_row(db, applied["id"])
    row.gateway_submitting_at = datetime.now() - SUBMIT_INFLIGHT_TTL - timedelta(minutes=1)
    db.commit()

    q = client.post(f"/api/admin/refund-requests/{applied['id']}/query-gateway", headers=h)
    assert q.status_code == 200, q.text
    assert q.json()["gateway_state"] == "NOT_FOUND", q.text
    assert stub.query_calls == 1
    assert _refund_row(db, applied["id"]).status == RefundRequest.STATUS_FAILED


def test_submit_response_does_not_settle_new_attempt(client, db, monkeypatch):
    """P0-01：提交期间换号 → 旧 SUCCESS 只写审计，不结算新 attempt、不动订单。"""
    import backend.common.async_utils as au

    _stub_gateway(monkeypatch, state="SUCCESS")
    _parent, child, mh, order = _online_paid_order(client, db, phone="13800009973")
    applied = _apply_refund(client, mh, order, child["id"])
    h = _h(client)
    _approve(client, h, applied["id"])
    req = _refund_row(db, applied["id"])
    retried_no = f"RF{req.id}-9-1"
    orig_run = au.run_coro

    def run_and_retry(coro):
        # 模拟"首次提交还没返回、管理员已查单判 failed 并换号重提"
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

    res = _execute(client, h, applied["id"], remark="首次提交（将迟到）")
    assert res["channel"] == "wechat", res

    fresh = _refund_row(db, applied["id"])
    assert fresh.out_refund_no == retried_no, "旧响应不得把单号改回去"
    assert fresh.status == RefundRequest.STATUS_PROCESSING, "新 attempt 不得被旧响应结算"
    db.refresh(order)
    assert order.status == Order.STATUS_PAID, "钱还在路上，订单不得显示已退款"

    db.commit()
    audits = (
        db.query(AuditLog)
        .filter(
            AuditLog.action == "refund.submit_stale_ignored",
            AuditLog.target_id == str(req.id),
        )
        .all()
    )
    assert audits, "旧响应迟到必须留审计（不许静默吞掉）"
    assert any('"submitted"' in (a.detail or "") for a in audits)


def test_successful_submit_clears_inflight_marker(client, db, monkeypatch):
    """P0-01 正向：正常成功路径照旧结算，并在 Phase 3 清掉在途指纹。"""
    _stub_gateway(monkeypatch, state="SUCCESS")
    _parent, child, mh, order = _online_paid_order(client, db, phone="13800009974")
    applied = _apply_refund(client, mh, order, child["id"])
    h = _h(client)
    _approve(client, h, applied["id"])
    _execute(client, h, applied["id"], remark="正常原路退")

    fresh = _refund_row(db, applied["id"])
    assert fresh.status == RefundRequest.STATUS_REFUNDED
    assert fresh.gateway_submitting_at is None
    db.refresh(order)
    assert order.status == Order.STATUS_REFUNDED
