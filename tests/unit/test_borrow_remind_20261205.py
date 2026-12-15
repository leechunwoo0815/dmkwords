# tests/unit/test_borrow_remind_20261205.py — F-02/B-19：馆员手动催还
"""逾期名单此前**只读**：状态推进与通知全靠 `overdue_mark` 定时任务（每 300 秒一轮、按到期日去重）。
馆员在借阅台看到某本特别急的书想立刻提醒家长，没有任何入口——只能等下一轮任务或打电话。

本文件钉住四条口径（缺一条都会被滥用或被静默吞掉）：
1. 只对**真逾期**生效：未逾期 422、已归还未处理 422、不存在的记录 404；
2. **每天每行最多一次**：第二次调用 `sent=false`（不是报错），且不新增通知行；
3. 与定时任务的去重键**不同**（`manual:日期` vs `overdue:到期日`）——任务发过当天，人工仍可再催一次；
4. **必留审计**（`borrow.remind`）：谁、什么时候、催了哪条、是否真的发出。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.admin.models import AuditLog
from backend.domain.circulation.models import BorrowRecord
from backend.domain.identity.models import Child


def _overdue_record(
    client: TestClient, h: dict, phone: str, *, days_ago: int = 3
) -> tuple[int, int]:
    """造一个已逾期的借阅记录（孩子 + 押金 + 书 + 借出），返回 (record_id, child_id)。"""
    from tests.unit.helpers import ensure_book_on
    from tests.unit.test_d1_member_gates import _borrow, _formal_child, _pay_deposit

    # 正式会员 + 押金缴清才允许借书（观察期要开"未入会临时借书"开关，与本用例无关）
    child = _formal_child(client, h, phone, "催还测试孩")
    _pay_deposit(client, h, child["id"])
    body = {"isbn": f"9780000{phone[-6:]}", "title": "催还测试书", "word_count": 500}
    created = client.post("/api/admin/books", json=body, headers=h).json()
    ensure_book_on(client, h, created["id"])
    r = _borrow(client, h, child["id"], body["isbn"])
    assert r.status_code == 200, r.text
    record_id = r.json()["id"]

    # 把到期日改成过去 → 造逾期（不动状态：ACTIVE 也算逾期，与借阅台口径一致）
    with get_session() as db:
        rec = db.get(BorrowRecord, record_id)
        rec.due_at = datetime.now() - timedelta(days=days_ago)
        db.commit()
    return record_id, child["id"]


def _remind(client: TestClient, h: dict, record_id: int, reason: str = "") -> dict:
    r = client.post(
        f"/api/admin/circulation/records/{record_id}/remind",
        json={"reason": reason},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _notifications(child_id: int) -> list[dict]:
    from backend.common.notification_models import Notification

    with get_session() as db:
        rows = (
            db.query(Notification)
            .filter(Notification.child_id == child_id, Notification.scene == "borrow.overdue")
            .all()
        )
        return [
            {"dedup_key": r.dedup_key, "title": r.title, "content": r.content, "ref_id": r.ref_id}
            for r in rows
        ]


def test_remind_sends_notification_with_daily_dedup(client: TestClient, admin_headers: dict):
    record_id, child_id = _overdue_record(client, admin_headers, "13800000101")
    first = _remind(client, admin_headers, record_id, "家长说本周会来")
    assert first["sent"] is True
    assert first["overdue_days"] >= 2

    rows = _notifications(child_id)
    assert len(rows) == 1
    assert rows[0]["dedup_key"].startswith("manual:")
    assert rows[0]["title"] == "图书逾期提醒（馆员催还）"
    assert "逾期" in rows[0]["content"]

    # 同一天再催 → 不新增通知，但**不报错**（如实告知"今天已催过"）
    second = _remind(client, admin_headers, record_id)
    assert second["sent"] is False
    assert "今天已催过" in second["detail"]
    assert len(_notifications(child_id)) == 1


def test_remind_writes_audit(client: TestClient, admin_headers: dict):
    record_id, child_id = _overdue_record(client, admin_headers, "13800000102")
    _remind(client, admin_headers, record_id, "加急")
    with get_session() as db:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.action == "borrow.remind", AuditLog.target_id == str(record_id))
            .all()
        )
    assert rows, "催还必须留痕（borrow.remind）"
    detail = json.loads(rows[-1].detail)
    assert detail["child_id"] == child_id
    assert detail["sent"] is True
    assert rows[-1].reason == "加急"


def test_remind_rejects_not_yet_due(client: TestClient, admin_headers: dict):
    from tests.unit.helpers import ensure_book_on
    from tests.unit.test_d1_member_gates import _borrow, _formal_child, _pay_deposit

    child = _formal_child(client, admin_headers, "13800000103", "未逾期孩")
    _pay_deposit(client, admin_headers, child["id"])
    body = {"isbn": "9780000011030", "title": "未逾期书", "word_count": 500}
    created = client.post("/api/admin/books", json=body, headers=admin_headers).json()
    ensure_book_on(client, admin_headers, created["id"])
    record_id = _borrow(client, admin_headers, child["id"], body["isbn"]).json()["id"]

    r = client.post(
        f"/api/admin/circulation/records/{record_id}/remind", json={}, headers=admin_headers
    )
    assert r.status_code == 422, r.text
    assert "尚未逾期" in r.text


def test_remind_rejects_returned_record(client: TestClient, admin_headers: dict):
    record_id, _ = _overdue_record(client, admin_headers, "13800000104")
    with get_session() as db:
        rec = db.get(BorrowRecord, record_id)
        copy_id = rec.copy_id
    rr = client.post(
        "/api/admin/circulation/return",
        json={"copy_id": copy_id, "condition": "normal"},
        headers=admin_headers,
    )
    assert rr.status_code == 200, rr.text
    r = client.post(
        f"/api/admin/circulation/records/{record_id}/remind", json={}, headers=admin_headers
    )
    assert r.status_code == 422, r.text
    assert "无需催还" in r.text


def test_remind_unknown_record_is_404(client: TestClient, admin_headers: dict):
    r = client.post(
        "/api/admin/circulation/records/99999999/remind", json={}, headers=admin_headers
    )
    assert r.status_code == 404


def test_remind_coexists_with_task_dedup_key(client: TestClient, admin_headers: dict):
    """定时任务按「到期日」去重，人工按「日期」——两套键互不吞并（人工催还可补任务那一条）。"""
    record_id, child_id = _overdue_record(client, admin_headers, "13800000105")
    with get_session() as db:
        rec = db.get(BorrowRecord, record_id)
        key = f"overdue:{rec.due_at:%Y%m%d}"
    from backend.common.notification_models import Notification
    from backend.common.notifications import NotificationService

    child = None
    with get_session() as db:
        child = db.get(Child, child_id)
        NotificationService(db).send(
            parent_id=child.parent_id,
            scene="borrow.overdue",
            title="图书已逾期",
            content="定时任务发的",
            category=Notification.CATEGORY_BORROW,
            child_id=child_id,
            ref_type="borrow_record",
            ref_id=str(record_id),
            dedup_key=key,
        )
        db.commit()

    # 任务已发过 → 人工仍能再发一条（键不同），不会挤掉彼此
    assert _remind(client, admin_headers, record_id)["sent"] is True
    keys = [row["dedup_key"] for row in _notifications(child_id)]
    assert len(keys) == 2
    assert any(k.startswith("overdue:") for k in keys)
    assert any(k.startswith("manual:") for k in keys)
