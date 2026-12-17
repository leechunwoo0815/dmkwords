# tests/unit/test_batch291_invariants_and_probe_20261217.py — 批 291 生产不变量热修
"""上线前最终审查 P1-01 / P1-02 / P2-01 的回归判据（批 291，2026-12-17）。

- P1-01：BRW-2 不得把「副本已报损/遗失（maintenance/lost）+ 借阅仍 active/overdue」判违规
  （`report_copy_damage` 明确不动在借记录，X-23 同口径）；
- P1-02：DEP-2 不得在「退会退款 → 重新入会押金归零复位、尚未再缴」窗口误报；
- P2-01：`deploy.sh` 的 OPS_SCRIPTS 白名单必须同步 `probe_w3_invariants.py`。
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from tests.unit.helpers import next_isbn
from tests.unit.test_audit5_p1_batch4_20261018 import _settle_deposit_refund
from tests.unit.test_r313_guards import _withdrawn_child
from tests.unit.test_wm5_circulation import _full_child
from tests.unit.test_wm10_concurrency import _db, _h


def _counts() -> dict[str, int]:
    from backend.database import get_session
    from backend.domain.admin.finance_invariants import evaluate_invariants

    db = get_session()
    try:
        return {r["name"].split()[0]: r["count"] for r in evaluate_invariants(db)}
    finally:
        db.close()


def test_brw2_allows_reported_copy_with_active_or_overdue_borrow(client: TestClient):
    """P1-01：报损副本（maintenance/lost）不动借阅是合法状态，BRW-2 不得误报。"""
    from backend.domain.circulation.models import BorrowRecord

    h = _h(client)
    for idx, (phone, kind, exp_status, borrow_status) in enumerate(
        [
            ("13800002911", "damage", "maintenance", "active"),
            ("13800002912", "lost", "lost", "overdue"),
        ]
    ):
        _c, book = _full_child(client, h, phone, f"报损借阅孩{idx}", isbn=next_isbn())
        r = client.post(
            "/api/admin/circulation/borrow",
            json={"child_id": _c["id"], "isbn": book["isbn"]},
            headers=h,
        )
        assert r.status_code == 200, r.text
        rec = r.json()
        if borrow_status == "overdue":
            with _db() as db:
                db.query(BorrowRecord).filter(BorrowRecord.id == rec["id"]).update(
                    {BorrowRecord.status: BorrowRecord.STATUS_OVERDUE}
                )
                db.commit()
        dmg = client.post(
            f"/api/admin/copies/{rec['copy_id']}/report-damage",
            json={"kind": kind, "reason": f"批291 报损回归（{kind}）"},
            headers=h,
        )
        assert dmg.status_code == 200, dmg.text
        assert dmg.json()["status"] == exp_status

    counts = _counts()
    assert counts["BRW-2"] == 0, f"报损副本+在借/逾期借阅被误判：{counts}"

    # 反证：把已报损副本改回 available（同册可被二次借出）必须仍被 BRW-2 抓到
    from backend.domain.catalog.models import BookCopy

    with _db() as db:
        lost_copy = db.query(BookCopy).filter(BookCopy.status == "lost").first()
        assert lost_copy is not None
        lost_copy.status = BookCopy.STATUS_AVAILABLE
        db.commit()
    assert _counts()["BRW-2"] >= 1, "副本洗回 available 且借阅仍在借，BRW-2 必须报违规"


def test_dep2_allows_rejoin_reset_before_new_pay(client: TestClient):
    """P1-02：退押金后重新入会、尚未再缴的归零窗口不得触发 DEP-2 误报。"""
    from backend.domain.billing.models import Deposit

    h = _h(client)
    c, _mini = _withdrawn_child(client, h, "13800002913", "复位押金孩")
    _settle_deposit_refund(client, h, c["id"])
    with _db() as db:
        dep = db.query(Deposit).filter(Deposit.child_id == c["id"]).first()
        assert dep is not None and dep.status == "refunded"
        original_pay_count = dep.amount
        assert original_pay_count > 0

    # 重新入会：观察期费 → reset_refunded_on_rejoin 归零为 unpaid（旧 pay 流水保留）
    o = client.post(
        "/api/admin/orders",
        json={"child_id": c["id"], "order_type": "observation_fee"},
        headers=h,
    ).json()
    pay = client.post(
        f"/api/admin/orders/{o['id']}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    assert pay.status_code == 200, pay.text
    with _db() as db:
        dep = db.query(Deposit).filter(Deposit.child_id == c["id"]).first()
        assert dep.status == "unpaid"
        assert dep.amount == Decimal("0") and dep.available_amount == Decimal("0")
        assert dep.deducted_amount == Decimal("0") and dep.supplemented_total == Decimal("0")

    counts = _counts()
    assert counts["DEP-2"] == 0, f"重新入会归零窗口被误判 DEP-2：{counts}"

    # 反证：归零窗口内余额被改脏 +1 → DEP-2 必须报（防空洞断言）
    with _db() as db:
        dep = db.query(Deposit).filter(Deposit.child_id == c["id"]).first()
        dep.available_amount = dep.available_amount + Decimal("1.00")
        db.commit()
    assert _counts()["DEP-2"] >= 1, "归零窗口内可用余额被改脏，DEP-2 必须报违规"
    with _db() as db:
        dep = db.query(Deposit).filter(Deposit.child_id == c["id"]).first()
        dep.available_amount = Decimal("0")
        db.commit()

    # 新一笔押金缴纳 → 新周期按 pay 台账核对通过
    do = client.post(f"/api/admin/deposits/children/{c['id']}/orders", headers=h)
    assert do.status_code == 200, do.text
    conf = client.post(
        f"/api/admin/orders/{do.json()['order_id']}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    assert conf.status_code == 200, conf.text
    counts = _counts()
    assert counts["DEP-2"] == 0, f"重新入会后再缴押金的新周期被误判 DEP-2：{counts}"


def test_deploy_ops_scripts_includes_invariant_probe():
    """P2-01：运维脚本白名单必须同步不变量探针（生产旧 11 项与后端 12 项漂移）。"""
    text = Path("scripts/deploy.sh").read_text(encoding="utf-8")
    assert "OPS_SCRIPTS=(" in text
    block = text.split("OPS_SCRIPTS=(", 1)[1].split("\n)", 1)[0]
    assert "probe_w3_invariants.py" in block.split()
