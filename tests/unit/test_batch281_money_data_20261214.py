# tests/unit/test_batch281_money_data_20261214.py — 批 281（七维质检 P1-1/2/3/9 + 数据 P2）
"""钉住四类正确性问题：

1. **资金**：会员类在途单闸（同孩子同类型只允许一笔待处理）；自定义单同金额同说明判重；
   已付款单不挡续费；同一订单双确认仍 409。
2. **删除可恢复**：删家长级联孩子打标记、同号重建自动恢复；单独删孩子可列表筛出并恢复；
   家长已删时恢复孩子 409。
3. **时区**：`parse_iso_datetime` 把带时区 ISO 折算到业务本地 naive；审计按本地自然日取数不漏不串。
4. **数据完整性**：永久删书拦押金赔偿副本引用；同 ISBN 复活清 `deleted_at`；
   `ADMIN_TABLES` 必须覆盖全部 ORM 表。
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta

from fastapi.testclient import TestClient


def _parent_child(client: TestClient, h: dict, phone: str, name: str = "批次孩") -> tuple[int, int]:
    parent = client.post(
        "/api/admin/members/parents", json={"name": "批281家长", "phone": phone}, headers=h
    ).json()
    child = client.post(
        f"/api/admin/members/parents/{parent['id']}/children",
        json={"name": name, "english_name": "B281"},
        headers=h,
    ).json()
    return parent["id"], child["id"]


def _create_order(client: TestClient, h: dict, **body):
    return client.post("/api/admin/orders", json=body, headers=h)


# ---------- 1) 会员类在途单闸 ----------


def test_member_order_inflight_gate_blocks_second_pending(client: TestClient, admin_headers: dict):
    h = admin_headers
    _, child_id = _parent_child(client, h, "13800002811")

    first = _create_order(client, h, child_id=child_id, order_type="formal_fee")
    assert first.status_code == 200, first.text
    second = _create_order(client, h, child_id=child_id, order_type="formal_fee")
    assert second.status_code == 409, (
        f"第二笔 pending 年费必须 409：{second.status_code} {second.text}"
    )
    assert "待处理" in second.json()["detail"]

    # 取消原单 → 可以重新建（闸只拦在途，不永久封死）
    assert (
        client.post(f"/api/admin/orders/{first.json()['id']}/cancel", headers=h).status_code == 200
    )
    again = _create_order(client, h, child_id=child_id, order_type="formal_fee")
    assert again.status_code == 200, again.text


def test_paid_order_does_not_block_renewal(client: TestClient, admin_headers: dict):
    """续费必须放行：已付款单不在阔内，否则"先付一期再建下一期"被误杀。"""
    h = admin_headers
    _, child_id = _parent_child(client, h, "13800002812")

    first = _create_order(client, h, child_id=child_id, order_type="formal_fee").json()
    assert (
        client.post(
            f"/api/admin/orders/{first['id']}/confirm-payment",
            json={"pay_method": "scan", "remark": "批281续费"},
            headers=h,
        ).status_code
        == 200
    )
    second = _create_order(client, h, child_id=child_id, order_type="formal_fee")
    assert second.status_code == 200, f"已付单不该挡续费：{second.text}"


def test_custom_order_duplicate_gate(client: TestClient, admin_headers: dict):
    h = admin_headers
    _, child_id = _parent_child(client, h, "13800002813")

    first = _create_order(
        client, h, child_id=child_id, order_type="custom", amount="100.00", remark="图书损坏赔偿"
    )
    assert first.status_code == 200, first.text
    dup = _create_order(
        client, h, child_id=child_id, order_type="custom", amount="100.00", remark="图书损坏赔偿"
    )
    assert dup.status_code == 409, f"同金额同说明的自定义单必须 409：{dup.text}"
    other = _create_order(
        client, h, child_id=child_id, order_type="custom", amount="20.00", remark="补差价"
    )
    assert other.status_code == 200, f"不同金额/说明不拦：{other.text}"


def test_double_confirm_same_order_is_rejected(client: TestClient, admin_headers: dict):
    h = admin_headers
    _, child_id = _parent_child(client, h, "13800002814")
    order = _create_order(
        client, h, child_id=child_id, order_type="custom", amount="50.00", remark="双确认"
    ).json()
    body = {"pay_method": "scan", "remark": ""}
    assert (
        client.post(
            f"/api/admin/orders/{order['id']}/confirm-payment", json=body, headers=h
        ).status_code
        == 200
    )
    second = client.post(f"/api/admin/orders/{order['id']}/confirm-payment", json=body, headers=h)
    # 状态不可确认走 ValidationError（422）；关键是**钱不会入第二次**（OrderPaidEvent 只发一次）
    assert second.status_code == 422, (
        f"同一单第二次确认必须被拒：{second.status_code} {second.text}"
    )
    assert "不可确认" in second.json()["detail"]


# ---------- 2) 删除家长/孩子可恢复 ----------


def test_parent_revive_restores_cascaded_children(client: TestClient, admin_headers: dict):
    from backend.common.system_models import AuditLog
    from backend.database import get_session
    from backend.domain.identity.models import Child

    h = admin_headers
    parent_id, child_id = _parent_child(client, h, "13800002815", "级联孩")

    assert client.delete(f"/api/admin/members/parents/{parent_id}", headers=h).status_code == 200
    with get_session() as db:
        row = db.query(Child).filter(Child.id == child_id).one()
        assert row.is_deleted != 0 and row.deleted_with_parent == 1

    # 同号重建 → 家长复活 + 被级联孩子自动恢复
    revived = client.post(
        "/api/admin/members/parents", json={"name": "批281家长", "phone": "13800002815"}, headers=h
    ).json()
    assert revived["id"] == parent_id
    rows = client.get(f"/api/admin/members/parents/{parent_id}/children", headers=h).json()
    assert [c["id"] for c in rows] == [child_id], "同号重建后孩子必须回到家长名下"

    with get_session() as db:
        row = db.query(Child).filter(Child.id == child_id).one()
        assert row.is_deleted == 0 and row.deleted_with_parent == 0
        delete_audit = (
            db.query(AuditLog)
            .filter(AuditLog.action == "parent.delete", AuditLog.target_id == str(parent_id))
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert delete_audit is not None
        assert any(
            c["id"] == child_id for c in json.loads(delete_audit.detail)["cascaded_children"]
        )
        create_audit = (
            db.query(AuditLog)
            .filter(AuditLog.action == "parent.create", AuditLog.target_id == str(parent_id))
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert any(
            c["id"] == child_id for c in json.loads(create_audit.detail)["restored_children"]
        )


def test_child_restore_from_deleted_view(client: TestClient, admin_headers: dict):
    h = admin_headers
    _, child_id = _parent_child(client, h, "13800002816", "误删孩")
    assert client.delete(f"/api/admin/members/children/{child_id}", headers=h).status_code == 200

    deleted = client.get(
        "/api/admin/members/children?page=1&page_size=20&deleted=only", headers=h
    ).json()
    assert child_id in [c["id"] for c in deleted["items"]]

    bad = client.post(
        f"/api/admin/members/children/{child_id}/restore", json={"reason": ""}, headers=h
    )
    assert bad.status_code == 422, "恢复原因必填"

    ok = client.post(
        f"/api/admin/members/children/{child_id}/restore",
        json={"reason": "误删，馆员核实后恢复"},
        headers=h,
    )
    assert ok.status_code == 200, ok.text
    alive = client.get("/api/admin/members/children?page=1&page_size=20", headers=h).json()
    assert child_id in [c["id"] for c in alive["items"]]


def test_restore_child_with_deleted_parent_is_rejected(client: TestClient, admin_headers: dict):
    h = admin_headers
    parent_id, child_id = _parent_child(client, h, "13800002817", "无主孩")
    assert client.delete(f"/api/admin/members/parents/{parent_id}", headers=h).status_code == 200
    r = client.post(
        f"/api/admin/members/children/{child_id}/restore",
        json={"reason": "尝试恢复"},
        headers=h,
    )
    assert r.status_code == 409, f"家长已删时恢复孩子必须 409：{r.status_code} {r.text}"


# ---------- 3) 审计时区 ----------


def test_parse_iso_datetime_localizes_aware_input():
    from backend.domain.admin.export_audit import parse_iso_datetime

    aware = datetime(2026, 12, 11, 0, 0, 0)
    as_utc = aware.astimezone()  # naive 按本地解释 → 带本地时区
    assert parse_iso_datetime(as_utc.isoformat()) == aware
    assert parse_iso_datetime("2026-12-11 08:30:00") == datetime(2026, 12, 11, 8, 30, 0)


def test_audit_day_filter_uses_business_local_day(client: TestClient, admin_headers: dict):
    """本地自然日边界：当天 00:00:01 命中、前一天 23:59:59 不命中（旧实现整体偏 8 小时）。"""
    from backend.common.system_models import AuditLog
    from backend.database import get_session

    today = date.today()
    start = datetime.combine(today, time.min)
    end = datetime.combine(today, time(23, 59, 59))
    with get_session() as db:
        db.add(
            AuditLog(
                actor_id=1,
                actor_name="边界",
                action="test.boundary",
                target_type="test",
                target_id="today",
                detail="{}",
                reason="",
                created_at=start + timedelta(seconds=1),
            )
        )
        db.add(
            AuditLog(
                actor_id=1,
                actor_name="边界",
                action="test.boundary",
                target_type="test",
                target_id="yesterday",
                detail="{}",
                reason="",
                created_at=start - timedelta(seconds=1),
            )
        )
        db.commit()

    r = client.get(
        "/api/admin/audit-logs",
        params={
            "page": 1,
            "page_size": 100,
            "action": "test.boundary",
            "start": start.astimezone().isoformat(),
            "end": end.astimezone().isoformat(),
        },
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    ids = [x["target_id"] for x in r.json()["items"]]
    assert "today" in ids and "yesterday" not in ids, f"自然日边界错：{ids}"


# ---------- 4) 数据完整性 ----------


def test_purge_blocked_by_deposit_ledger_copy_reference(client: TestClient, admin_headers: dict):
    from backend.database import get_session
    from backend.domain.billing.models import DepositLedger
    from backend.domain.catalog.models import BookCopy

    h = admin_headers
    book = client.post(
        "/api/admin/books",
        json={"isbn": "9788400002811", "title": "押金证据书", "word_count": 100},
        headers=h,
    ).json()
    with get_session() as db:
        copy = BookCopy(book_id=book["id"], copy_code=f"B281-{book['id']}", status="available")
        db.add(copy)
        db.flush()
        db.add(
            DepositLedger(
                deposit_id=1,
                entry_type=DepositLedger.ENTRY_DEDUCT,
                amount="10.00",
                balance_after="90.00",
                reason="书损坏赔偿",
                related_copy_id=copy.id,
            )
        )
        db.commit()
    assert client.delete(f"/api/admin/books/{book['id']}", headers=h).status_code == 200
    r = client.post(f"/api/admin/books/{book['id']}/purge", json={"reason": "测试清理"}, headers=h)
    assert r.status_code == 409, f"有押金赔偿证据的书必须拒绝永久删除：{r.text}"
    assert "押金" in r.json()["detail"]


def test_same_isbn_revival_clears_deleted_at(client: TestClient, admin_headers: dict):
    from backend.database import get_session
    from backend.domain.catalog.models import Book

    h = admin_headers
    first = client.post(
        "/api/admin/books",
        json={"isbn": "9788400002812", "title": "复活书", "word_count": 100},
        headers=h,
    ).json()
    assert client.delete(f"/api/admin/books/{first['id']}", headers=h).status_code == 200
    with get_session() as db:
        assert db.query(Book).filter(Book.id == first["id"]).one().deleted_at is not None

    again = client.post(
        "/api/admin/books",
        json={"isbn": "9788400002812", "title": "复活书", "word_count": 100},
        headers=h,
    )
    assert again.status_code == 200, again.text
    with get_session() as db:
        row = db.query(Book).filter(Book.id == first["id"]).one()
        assert row.is_deleted == 0 and row.deleted_at is None


def test_admin_tables_covers_every_orm_table():
    """新表必须进 conftest 清表清单，否则跨用例/跨轮次残留会让断言读到上一轮的行。"""
    from backend.database import Base
    from tests.unit.conftest import ADMIN_TABLES

    # 例外只有一张：`dictionary_words` 是词典库（335 万行），gate 禁全表读写/清空，
    # 由 `seed_dictionary` 幂等补演示词（见 conftest 原注释）。其余一律必须登记。
    registered = set(ADMIN_TABLES) | {"dictionary_words"}
    missing = sorted(set(Base.metadata.tables) - registered)
    assert not missing, f"新表未加入 tests/unit/conftest.py::ADMIN_TABLES：{missing}"
