# tests/unit/test_batch289_inventory_ledger_invariants_20261217.py — 批 289 终审三项收口
"""外部终审 X-20 / X-21 / X-24 的回归判据（批 289，2026-12-17）。"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO

from fastapi.testclient import TestClient

from tests.unit.helpers import next_isbn
from tests.unit.test_wm5_circulation import _full_child
from tests.unit.test_wm10_concurrency import _db, _family, _h, _pay_deposit

# ---------- X-20：资金/库存恒等式每日任务 + 告警 ----------


def test_x20_invariant_definitions_shared_with_script():
    from backend.domain.admin.finance_invariants import INVARIANTS
    from scripts.probe_w3_invariants import INVARIANTS as SCRIPT_INVARIANTS

    assert SCRIPT_INVARIANTS is INVARIANTS, "脚本与任务必须共用同一份不变量定义"
    names = [n for n, _, _ in INVARIANTS]
    assert any(n.startswith("DEP-4") for n in names), "必须包含台账最新余额↔押金余额判据"
    assert len(INVARIANTS) == 12


def test_x20_task_clean_then_broken_alerts_and_restores(client: TestClient):
    from backend.common.admin_notification_models import AdminNotification
    from backend.domain.billing.models import Deposit
    from backend.tasks.registry import TASKS, run_task

    h = _h(client)
    _p, c, _mini = _family(client, h, "13800002901", "恒等式孩")
    _pay_deposit(client, h, c["id"])

    spec = TASKS["finance_invariant_check"]
    assert spec.group == "资金"
    assert spec.cron_expr == "0 3 * * *"
    assert spec.interval_seconds == 86400

    # 无运行记录 → 告警项 unknown（不假装健康）
    before = client.get("/api/admin/alerts/status", headers=h).json()
    item0 = next(i for i in before["items"] if i["key"] == "finance_invariants")
    assert item0["level"] == "unknown"

    # 最新记录 running → unknown「正在运行」（不能误报成已通过）
    from backend.common.notification_models import TaskRunLog

    with _db() as db:
        db.add(
            TaskRunLog(
                task_name="finance_invariant_check",
                status=TaskRunLog.STATUS_RUNNING,
            )
        )
        db.commit()
    running = next(
        i
        for i in client.get("/api/admin/alerts/status", headers=h).json()["items"]
        if i["key"] == "finance_invariants"
    )
    assert running["level"] == "unknown" and "正在运行" in running["summary"]

    # 干净库：任务成功 processed=0，告警项 ok
    clean = run_task("finance_invariant_check")
    assert clean["status"] == "success", clean
    assert clean["processed"] == 0, clean
    ok = next(
        i
        for i in client.get("/api/admin/alerts/status", headers=h).json()["items"]
        if i["key"] == "finance_invariants"
    )
    assert ok["level"] == "ok", ok

    # 注入恒等式破坏：押金可用余额 +1（DEP-2 / DEP-4 必红）
    with _db() as db:
        dep = db.query(Deposit).filter(Deposit.child_id == c["id"]).first()
        original = dep.available_amount
        dep.available_amount = original + Decimal("1.00")
        db.commit()

    broken = run_task("finance_invariant_check")
    assert broken["status"] == "failed", broken
    assert "DEP-" in (broken.get("error") or ""), broken

    crit = next(
        i
        for i in client.get("/api/admin/alerts/status", headers=h).json()["items"]
        if i["key"] == "finance_invariants"
    )
    assert crit["level"] == "critical", crit
    with _db() as db:
        todo = (
            db.query(AdminNotification)
            .filter(
                AdminNotification.scene == AdminNotification.SCENE_PAYMENT_ANOMALY,
                AdminNotification.is_deleted == 0,
            )
            .order_by(AdminNotification.id.desc())
            .first()
        )
        assert todo is not None, "恒等式反例必须写入管理待办（资金异常场景）"
        assert "恒等式" in todo.title and "DEP-" in todo.content

        # 还原数据后重跑 → 成功，告警回到 ok
        dep = db.query(Deposit).filter(Deposit.child_id == c["id"]).first()
        dep.available_amount = original
        db.commit()

    restored = run_task("finance_invariant_check")
    assert restored["status"] == "success", restored
    assert (
        next(
            i
            for i in client.get("/api/admin/alerts/status", headers=h).json()["items"]
            if i["key"] == "finance_invariants"
        )["level"]
        == "ok"
    )


# ---------- X-21：押金台账导出 + 家长端全量可读流水 ----------


def test_x21_parent_view_returns_all_ledgers_with_readable_text(client: TestClient):
    from backend.domain.billing.models import Deposit, DepositLedger

    h = _h(client)
    _p, c, mini = _family(client, h, "13800002902", "全量流水孩")
    _pay_deposit(client, h, c["id"])
    with _db() as db:
        dep = db.query(Deposit).filter(Deposit.child_id == c["id"]).first()
        for i in range(25):
            db.add(
                DepositLedger(
                    deposit_id=dep.id,
                    entry_type=DepositLedger.ENTRY_SUPPLEMENT,
                    amount=Decimal("1.00"),
                    balance_after=dep.available_amount + Decimal(i + 1),
                    reason=f"测试补录 {i}",
                )
            )
        # 契约上的最新流水余额与押金可用余额保持一致（避免刚写完就破坏 DEP-4）
        dep.available_amount = dep.available_amount + Decimal("25.00")
        db.commit()
        total = (
            db.query(DepositLedger)
            .filter(DepositLedger.deposit_id == dep.id, DepositLedger.is_deleted == 0)
            .count()
        )

    body = client.get("/api/miniapp/deposits", params={"child_id": c["id"]}, headers=mini).json()
    assert body["ledger_total"] == total >= 26
    assert len(body["ledger"]) == total, "家长端不再只返回最近 20 条"
    first = body["ledger"][0]
    assert first["entry_label"] == "补缴"
    assert "补缴押金" in first["readable"] and "余额" in first["readable"]


def test_x21_admin_export_two_sheets_filter_footer_and_audit(client: TestClient):
    from openpyxl import load_workbook

    from backend.domain.admin.models import AuditLog

    h = _h(client)
    _p1, c1, _m1 = _family(client, h, "13800002903", "导出甲孩")
    _p2, c2, _m2 = _family(client, h, "13800002904", "导出乙孩")
    _pay_deposit(client, h, c1["id"])
    _pay_deposit(client, h, c2["id"])
    ded = client.post(
        f"/api/admin/deposits/children/{c1['id']}/deduct",
        json={"amount": "68", "reason": "书页损坏", "client_request_id": "x21-export-deduct"},
        headers=h,
    )
    assert ded.status_code == 200, ded.text

    r = client.get(
        "/api/admin/deposits/ledgers/export",
        params={"child_id": c1["id"]},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert "spreadsheetml" in r.headers["content-type"]
    wb = load_workbook(BytesIO(r.content))
    assert wb.sheetnames == ["押金台账", "监护人可读版"]
    ws = wb["押金台账"]
    values = [list(row) for row in ws.iter_rows(values_only=True)]
    text = " | ".join(str(v) for row in values for v in row if v is not None)
    assert "导出甲孩" in text and "导出乙孩" not in text, "必须按 child_id 筛选"
    assert "因图书损坏/遗失扣除押金" in text
    footer = " ".join(str(v) for row in values[-6:] for v in row if v is not None)
    assert "导出人：" in footer and "筛选条件：" in footer and "行数：" in footer
    ws2 = wb["监护人可读版"]
    ws2_text = " | ".join(
        str(v) for row in ws2.iter_rows(values_only=True) for v in row if v is not None
    )
    assert "缴纳押金" in ws2_text and "退还" not in ws2_text
    assert "导出人：" in ws2_text

    with _db() as db:
        log = (
            db.query(AuditLog)
            .filter(AuditLog.action == "deposit.ledger_export")
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert log is not None, "导出押金台账必须留痕"
    assert (
        client.get(
            "/api/admin/deposits/ledgers/export",
            params={"entry_type": "bogus"},
            headers=h,
        ).status_code
        == 422
    )


# ---------- X-24：副本作废 + 扫码确认（后端行为） ----------


def test_x24_void_copy_success_soft_deletes_and_audits(client: TestClient):
    import json

    from backend.domain.admin.models import AuditLog
    from backend.domain.catalog.models import BookCopy

    h = _h(client)
    book = client.post(
        "/api/admin/books",
        json={"isbn": next_isbn(), "title": "作废测试书", "word_count": 100, "copy_count": 2},
        headers=h,
    ).json()
    copies = client.get(f"/api/admin/books/{book['id']}/copies", headers=h).json()
    assert len(copies) == 2
    target = copies[0]

    r = client.post(
        f"/api/admin/copies/{target['id']}/void",
        json={"reason": "条码破损无法借阅"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    left = client.get(f"/api/admin/books/{book['id']}/copies", headers=h).json()
    assert [c["id"] for c in left] == [copies[1]["id"]]
    assert client.get(f"/api/admin/books/{book['id']}", headers=h).json()["copy_count"] == 1
    with _db() as db:
        row = db.query(BookCopy).filter(BookCopy.id == target["id"]).first()
        assert row is not None and row.is_deleted == 1, "必须软删保留历史证据"
        log = (
            db.query(AuditLog)
            .filter(AuditLog.action == "copy.void", AuditLog.target_id == str(target["id"]))
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert log is not None
        detail = json.loads(log.detail or "{}")
        assert detail["copy_code"] == target["copy_code"]
        assert detail["old_status"] == "available"
        assert detail["remaining_copies"] == 1


def test_x24_void_copy_guards_and_validation(client: TestClient):
    from backend.domain.catalog.models import BookCopy
    from backend.domain.reading.models import Reservation

    h = _h(client)
    # 1) 原因不合法 / 副本不存在
    c, book = _full_child(client, h, "13800002905", "作废拦截孩", next_isbn())
    copies = client.get(f"/api/admin/books/{book['id']}/copies", headers=h).json()
    copy_id = copies[0]["id"]
    assert (
        client.post(
            f"/api/admin/copies/{copy_id}/void", json={"reason": "x"}, headers=h
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/admin/copies/{copy_id}/void", json={"reason": "   "}, headers=h
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/admin/copies/9999999/void", json={"reason": "不存在"}, headers=h
        ).status_code
        == 404
    )

    # 2) 在借 / 已报损但借阅仍 active → 409，且不软删
    borrowed = client.post(
        "/api/admin/circulation/borrow",
        json={"child_id": c["id"], "copy_id": copy_id},
        headers=h,
    )
    assert borrowed.status_code == 200, borrowed.text
    r = client.post(f"/api/admin/copies/{copy_id}/void", json={"reason": "在借作废"}, headers=h)
    assert r.status_code == 409, r.text
    assert "未结清借阅" in r.json()["detail"]

    client.post(
        f"/api/admin/copies/{copy_id}/report-damage",
        json={"kind": "damage", "reason": "书页破损"},
        headers=h,
    )
    r2 = client.post(f"/api/admin/copies/{copy_id}/void", json={"reason": "报损后作废"}, headers=h)
    assert r2.status_code == 409, "已报损但借阅仍 active 时也不许作废"
    with _db() as db:
        assert db.query(BookCopy).filter(BookCopy.id == copy_id).first().is_deleted == 0

    # 归还（有效条件 maintenance）后借阅结清 → 可作废
    ret = client.post(
        "/api/admin/circulation/return",
        json={"copy_id": copy_id, "condition": "normal"},
        headers=h,
    )
    assert ret.status_code == 200, ret.text

    # 3) 进行中预约 → 409（造一条 active 预约占住副本）
    book2 = client.post(
        "/api/admin/books",
        json={"isbn": next_isbn(), "title": "预约锁定书", "word_count": 100, "copy_count": 1},
        headers=h,
    ).json()
    c2_id = client.get(f"/api/admin/books/{book2['id']}/copies", headers=h).json()[0]["id"]
    with _db() as db:
        db.add(
            Reservation(
                child_id=c["id"],
                book_id=book2["id"],
                copy_id=c2_id,
                expires_at=datetime.now() + timedelta(hours=24),
                status=Reservation.STATUS_ACTIVE,
            )
        )
        db.commit()
    r3 = client.post(f"/api/admin/copies/{c2_id}/void", json={"reason": "预约中作废"}, headers=h)
    assert r3.status_code == 409, r3.text
    assert "预约" in r3.json()["detail"]

    # 4) 借阅结清且无预约的报损副本可作废
    ok = client.post(f"/api/admin/copies/{copy_id}/void", json={"reason": "报损报废"}, headers=h)
    assert ok.status_code == 200, ok.text
