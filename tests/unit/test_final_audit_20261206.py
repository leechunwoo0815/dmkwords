# tests/unit/test_final_audit_20261206.py — 2026-12-06 终审（NO-GO）整改批的判据
"""外部终审报告 P0/P1 的**可执行判据**（每条都去修复即红）。

覆盖：
- X-01 口令字面量清零：仓库扫描器能命中注入样本；种子口令只来自 env/开发态常量。
- X-02 演示登录：`DEMO_LOGIN_ENABLED` 默认关（只填手机号不再开启）；演示会话读阅读圈名片
  → 姓名打码/头像不下发/生日彩蛋关闭/会员态不暴露；海报 404。
- X-03 押金退款被拒后重新发起（超管端点，原因必填、审计、幂等）。
- X-04 执行失败的押金退款单可废弃（→cancelled，押金从 refunding 复位，审计）。
- X-12 看板押金负债含在途退款，并单列 `deposit_refunding_amount`。
- X-28 任务手动触发/死信销项挂 `ops.view`（staff 403）。
- X-31 借还记录导出：手机号打码 + 页脚写明导出人 + 写 `circulation.record_export` 审计。
- X-39 订单按金额排序时 id 兜底（跨页不重不漏）。
- X-10 同意前置：生产态/`CONSENT_ENFORCE` 下未同意写操作 403 `consent_required`。
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from backend.config import get_settings
from backend.database import get_session
from backend.domain.admin.models import AuditLog
from backend.domain.billing.models import Deposit
from backend.domain.identity.models import Child, Parent, RefundRequest
from tests.unit.helpers import force_book_on

# ---------- 小工具 ----------


def _parent_child(phone: str = "13980000001", name: str = "终审孩", **child_kw) -> tuple[int, int]:
    with get_session() as db:
        p = Parent(name="终审家长", phone=phone)
        db.add(p)
        db.flush()
        c = Child(parent_id=p.id, name=name)
        for key, value in child_kw.items():
            setattr(c, key, value)
        db.add(c)
        db.commit()
        return p.id, c.id


def _deposit(child_id: int, amount: str = "200.00", status: str = Deposit.STATUS_PAID) -> int:
    with get_session() as db:
        dep = Deposit(
            child_id=child_id,
            amount=Decimal(amount),
            available_amount=Decimal(amount),
            deducted_amount=Decimal("0"),
            unpaid_balance=Decimal("0"),
            status=status,
        )
        db.add(dep)
        db.commit()
        return dep.id


def _refund(
    child_id: int, deposit_id: int, amount: str, status: str, kind=RefundRequest.KIND_DEPOSIT
) -> int:
    with get_session() as db:
        rr = RefundRequest(
            kind=kind,
            deposit_id=deposit_id,
            child_id=child_id,
            amount=Decimal(amount),
            reason="终审用例",
            status=status,
        )
        db.add(rr)
        db.commit()
        return rr.id


def _audit(action: str) -> AuditLog | None:
    with get_session() as db:
        return (
            db.query(AuditLog)
            .filter(AuditLog.action == action)
            .order_by(AuditLog.id.desc())
            .first()
        )


# ---------- X-01 口令 ----------


def test_secret_leak_scanner_catches_injected_sample():
    from scripts.check_secret_leaks import leaked_tokens, scan_text

    tokens = leaked_tokens()
    assert tokens, "denylist 不能为空（空 = 判据恒绿）"
    plain = tokens[0].decode()
    assert scan_text("README.md", f"password={plain}", tokens), "含已泄露口令必须判红"
    assert not scan_text("README.md", "没有机密", tokens), "干净文本不许误报"
    assert scan_text(".env", "DB_PASSWORD=x", tokens), ".env 被跟踪必须判红"


def test_seed_admin_password_comes_from_env(monkeypatch):
    from backend.seeds import seed_admin

    monkeypatch.setattr(get_settings(), "SEED_ADMIN_PASSWORD", "env-only-pass-2026")
    assert seed_admin._password() == "env-only-pass-2026"
    monkeypatch.setattr(get_settings(), "SEED_ADMIN_PASSWORD", "")
    assert seed_admin._password() == seed_admin.DEV_SEED_PASSWORD
    assert seed_admin.DEV_SEED_PASSWORD != "", "开发态回落值不能为空（否则种子写空口令）"


# ---------- X-02 演示登录 ----------


def test_demo_requires_explicit_switch(client: TestClient, monkeypatch):
    phone = "13980000002"
    _parent_child(phone=phone)
    settings = get_settings()
    monkeypatch.setattr(settings, "DEMO_LOGIN_PHONE", phone)
    monkeypatch.setattr(settings, "DEMO_LOGIN_ENABLED", False)

    opts = client.get("/api/miniapp/login/options").json()
    assert opts["demo_enabled"] is False, "只填手机号不再等于开启（X-02）"
    assert client.post("/api/miniapp/login/demo").status_code == 422

    monkeypatch.setattr(settings, "DEMO_LOGIN_ENABLED", True)
    assert client.get("/api/miniapp/login/options").json()["demo_enabled"] is True
    assert client.post("/api/miniapp/login/demo").status_code == 200


def test_demo_session_masks_circle_profile_and_poster(client: TestClient, monkeypatch):
    phone = "13980000003"
    _parent_child(phone=phone, name="演示家长")
    target_parent, target_child = _parent_child(
        phone="13980000004",
        name="被看孩子",
        english_name="Alice",
        avatar="cat_sun",
        member_status=Child.MEMBER_FORMAL,
        birthday=date(datetime.now().year, datetime.now().month, datetime.now().day),
    )
    settings = get_settings()
    monkeypatch.setattr(settings, "DEMO_LOGIN_PHONE", phone)
    monkeypatch.setattr(settings, "DEMO_LOGIN_ENABLED", True)
    demo = client.post("/api/miniapp/login/demo").json()
    h = {"Authorization": f"Bearer {demo['token']}"}

    prof = client.get(f"/api/miniapp/circle/children/{target_child}/profile", headers=h)
    assert prof.status_code == 200, prof.text
    body = prof.json()
    assert body["english_name"] != "Alice" and "*" in body["english_name"], "演示态姓名必须打码"
    assert body["avatar"] is None, "演示态头像不下发"
    assert body["is_birthday"] is False, "演示态不许暴露生日彩蛋（可逐日推断生日）"
    assert body["member_status"] is None, "演示态不暴露会员状态"
    assert body["child_id"] == target_child

    poster = client.get(f"/api/miniapp/circle/children/{target_child}/poster?token={demo['token']}")
    assert poster.status_code == 404, "名片海报是图片，演示态一律 404"

    # 非演示会话（目标孩子自己的家长）仍看真实值——脱敏只属于演示会话
    parent = client.post("/api/miniapp/login", json={"phone": "13980000004", "code": "1234"}).json()
    real = client.get(
        f"/api/miniapp/circle/children/{target_child}/profile",
        headers={"Authorization": f"Bearer {parent['token']}"},
    ).json()
    assert real["english_name"] == "Alice"
    assert real["avatar"] == "cat_sun"


# ---------- X-12 押金负债含在途退款 ----------


def test_deposit_balance_includes_refunding(client: TestClient, admin_headers: dict):
    _, child = _parent_child(phone="13980000005")
    dep = _deposit(child, "300.00", status=Deposit.STATUS_REFUNDING)

    body = client.get(
        "/api/admin/dashboard", params={"fresh": "true"}, headers=admin_headers
    ).json()
    assert body["deposit_refunding_amount"] == "300.00", "在途退款必须单列"
    assert Decimal(body["deposit_balance_total"]) >= Decimal("300.00"), "在途退款必须计入负债"
    assert dep > 0


# ---------- X-03 重新发起押金退款 ----------


def test_reissue_deposit_refund_after_rejection(client: TestClient, admin_headers: dict):
    _, child = _parent_child(phone="13980000006")
    deposit_id = _deposit(child, "200.00", status=Deposit.STATUS_PAID)
    old = _refund(child, deposit_id, "200.00", RefundRequest.STATUS_REJECTED)

    r = client.post(
        f"/api/admin/children/{child}/deposit-refund/reissue",
        json={"reason": "家长要求重新退款"},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == RefundRequest.STATUS_PENDING
    assert body["amount"] == "200.00"
    assert body["id"] != old

    with get_session() as db:
        dep = db.query(Deposit).filter(Deposit.id == deposit_id).first()
        assert dep.status == Deposit.STATUS_REFUNDING, "新单在途 → 押金必须回 refunding"

    row = _audit("deposit_refund.reissue")
    assert row is not None and row.target_id == str(child)
    assert "重新退款" in (row.reason or "")

    # 已有在途押金单 → 幂等拒绝（不重复出款）
    again = client.post(
        f"/api/admin/children/{child}/deposit-refund/reissue",
        json={"reason": "再来一次"},
        headers=admin_headers,
    )
    assert again.status_code == 422
    assert "进行中" in again.text


def test_reissue_requires_reason_and_balance(client: TestClient, admin_headers: dict):
    _, child = _parent_child(phone="13980000007")
    assert (
        client.post(
            f"/api/admin/children/{child}/deposit-refund/reissue",
            json={"reason": "x"},
            headers=admin_headers,
        ).status_code
        == 422
    ), "没有押金账户 → 422"
    _deposit(child, "100.00", status=Deposit.STATUS_PAID)
    assert (
        client.post(
            f"/api/admin/children/{child}/deposit-refund/reissue",
            json={},
            headers=admin_headers,
        ).status_code
        == 422
    ), "原因必填"


# ---------- X-04 废弃执行失败的押金退款单 ----------


def test_abandon_failed_deposit_refund_restores_deposit(client: TestClient, admin_headers: dict):
    _, child = _parent_child(phone="13980000008")
    deposit_id = _deposit(child, "400.00", status=Deposit.STATUS_REFUNDING)
    rid = _refund(child, deposit_id, "400.00", RefundRequest.STATUS_FAILED)

    r = client.post(
        f"/api/admin/refund-requests/{rid}/abandon",
        json={"reason": "线下打款失败，家长同意暂不退"},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == RefundRequest.STATUS_CANCELLED

    with get_session() as db:
        dep = db.query(Deposit).filter(Deposit.id == deposit_id).first()
        assert dep.status == Deposit.STATUS_PAID, "钱没出去 → 押金必须复位（否则永久冻结）"
    assert _audit("refund.abandon") is not None

    # 只有 failed 的押金单可废弃（pending 必须走审核）
    rid2 = _refund(child, deposit_id, "400.00", RefundRequest.STATUS_PENDING)
    assert (
        client.post(
            f"/api/admin/refund-requests/{rid2}/abandon",
            json={"reason": "试试"},
            headers=admin_headers,
        ).status_code
        == 422
    )


# ---------- X-28 运维权限 ----------


def test_task_run_and_dead_letter_require_ops_view(
    client: TestClient, staff_headers: dict, admin_headers: dict
):
    assert client.get("/api/admin/dead-letters", headers=staff_headers).status_code == 403
    assert (
        client.post("/api/admin/tasks/task_log_cleanup/run", headers=staff_headers).status_code
        == 403
    )
    assert client.get("/api/admin/dead-letters", headers=admin_headers).status_code == 200


# ---------- X-31 借还导出 ----------


def _ready_child(client: TestClient, h: dict, phone: str, name: str) -> dict:
    p = client.post("/api/admin/members/parents", json={"name": name, "phone": phone}, headers=h)
    assert p.status_code == 200, p.text
    c = client.post(
        f"/api/admin/members/parents/{p.json()['id']}/children", json={"name": name}, headers=h
    )
    assert c.status_code == 200, c.text
    return c.json()


def test_records_export_masks_phone_footer_and_audit(client: TestClient, admin_headers: dict):
    from io import BytesIO

    from openpyxl import load_workbook

    h = admin_headers
    from tests.unit.test_wm10_concurrency import _family, _pay, _pay_deposit

    _p, c, _mini = _family(client, h, "13981016099", "导出门禁孩")
    _pay(client, h, c["id"], "observation_fee")
    _pay_deposit(client, h, c["id"])
    child = c
    book = client.post(
        "/api/admin/books",
        json={"isbn": "9780000009911", "title": "导出门禁书", "word_count": 1000},
        headers=h,
    ).json()
    force_book_on(client, h, book["id"])  # R-30：新书默认下架，扫码借阅需上架
    scan = client.post(
        "/api/admin/circulation/scan",
        json={"child_id": child["id"], "code": book["isbn"]},
        headers=h,
    )
    assert scan.status_code == 200, scan.text

    r = client.get("/api/admin/circulation/records/export", headers=h)
    assert r.status_code == 200, r.text
    ws = load_workbook(BytesIO(r.content)).active
    phones = [ws.cell(row=i, column=3).value for i in range(2, ws.max_row + 1)]
    masked = [v for v in phones if v]
    assert masked, "导出应有数据行"
    assert all("*" in str(v) for v in masked), f"手机号必须打码，实得 {masked[:3]}"
    tail = str(ws.cell(row=ws.max_row, column=1).value or "")
    assert "导出人" in tail and "打码" in tail, "页脚必须写明导出人与打码说明"
    assert _audit("circulation.record_export") is not None, "借还记录导出必须留痕"


# ---------- X-39 排序稳定 ----------


def test_order_amount_sort_has_id_tiebreak(client: TestClient, admin_headers: dict):
    h = admin_headers
    child = _ready_child(client, h, "13981016100", "排序孩")
    ids = []
    for _i in range(3):
        o = client.post(
            "/api/admin/orders",
            json={
                "child_id": child["id"],
                "order_type": "custom",
                "amount": "100.00",
                # 批 281：自定义单同金额同说明判重（双击闸）——排序探针要保持同额，
                # 用不同说明区分三笔，避免撞重复提交闸。
                "remark": f"排序探针{_i}",
            },
            headers=h,
        )
        assert o.status_code == 200, o.text
        ids.append(o.json()["id"])

    page1 = client.get(
        "/api/admin/orders",
        params={"order_by": "amount_desc", "page": 1, "page_size": 2},
        headers=h,
    ).json()
    page2 = client.get(
        "/api/admin/orders",
        params={"order_by": "amount_desc", "page": 2, "page_size": 2},
        headers=h,
    ).json()
    got = [row["id"] for row in page1["items"]] + [row["id"] for row in page2["items"]]
    assert len(got) == len(set(got)), "同金额跨页必须不重复（id 兜底排序）"
    assert set(ids).issubset(set(got)), "三条同额订单必须都能翻到"


# ---------- X-10 同意前置 ----------


def _post_request(path: str = "/api/miniapp/orders") -> Request:
    return Request({"type": "http", "method": "POST", "path": path, "headers": []})


def test_consent_required_for_writes_when_enforced(client: TestClient, monkeypatch):
    from backend.common.exceptions import ForbiddenError
    from backend.domain.identity import auth as auth_mod

    phone = "13980000009"
    parent_id, _ = _parent_child(phone=phone)
    token = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"}).json()["token"]
    monkeypatch.setattr(get_settings(), "CONSENT_ENFORCE", True)

    with get_session() as db:
        with pytest.raises(ForbiddenError) as exc:
            auth_mod.get_current_parent_ctx(_post_request(), f"Bearer {token}", db)
        assert exc.value.error_code == "consent_required"
        # 同意上报本身必须放行（否则用户永远出不来）
        parent, _, _ = auth_mod.get_current_parent_ctx(
            _post_request("/api/miniapp/consent"), f"Bearer {token}", db
        )
        assert parent.id == parent_id
        # GET 永远放行
        auth_mod.get_current_parent_ctx(
            Request(
                {"type": "http", "method": "GET", "path": "/api/miniapp/orders", "headers": []}
            ),
            f"Bearer {token}",
            db,
        )

    # 记录当前版本同意后，写操作放行
    client.post(
        "/api/miniapp/consent",
        json={"action": "grant", "source": "settings"},
        headers={"Authorization": f"Bearer {token}"},
    )
    with get_session() as db:
        parent, _, payload = auth_mod.get_current_parent_ctx(_post_request(), f"Bearer {token}", db)
        assert parent.id == parent_id and "demo" not in payload


def test_consent_not_enforced_in_dev_by_default(client: TestClient):
    """开发/CI 默认不拦（夹具家长没有同意留痕；生产态才强制）——但开关本身必须存在。"""
    phone = "13980000010"
    _parent_child(phone=phone)
    token = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"}).json()["token"]
    from backend.domain.identity import auth as auth_mod

    with get_session() as db:
        parent, _, _ = auth_mod.get_current_parent_ctx(_post_request(), f"Bearer {token}", db)
        assert parent.phone == phone
    assert json.loads(json.dumps({"enforce": get_settings().CONSENT_ENFORCE}))["enforce"] in (
        True,
        False,
    )


# ---------- M 域变异存活点：两条资金守卫必须有判定用例 ----------


def test_execute_rejects_refund_not_approved(client: TestClient, admin_headers: dict):
    """变异存活点 1：`execute` 的 `status ∈ (approved, failed)` 状态闸。

    去掉这道闸，`pending`（还没审核）的押金退款单可以直接执行 → 绕过超管审核出款。
    """
    _, child = _parent_child(phone="13980000011")
    dep = _deposit(child, "200.00", status=Deposit.STATUS_PAID)
    rid = _refund(child, dep, "200.00", RefundRequest.STATUS_PENDING)

    r = client.post(
        f"/api/admin/refund-requests/{rid}/execute",
        json={"success": True, "remark": "跳过审核直接打款"},
        headers=admin_headers,
    )
    assert r.status_code == 422, r.text
    assert "审核" in r.text
    with get_session() as db:
        assert db.query(RefundRequest).filter(RefundRequest.id == rid).first().status == (
            RefundRequest.STATUS_PENDING
        ), "闸门拒绝时不许改状态"


def test_deposit_deduct_idempotency_key_prevents_double_deduction(
    client: TestClient, admin_headers: dict
):
    """变异存活点 2：押金扣款的幂等键重放分支（B1-5）。

    去掉"同 key 直接返回当前押金"这段，双击/超时重试会实打实扣两次钱。
    """
    from backend.domain.billing.models import DepositLedger
    from tests.unit.test_wm10_concurrency import _family, _pay_deposit

    h = admin_headers
    _p, c, _mini = _family(client, h, "13980000012", "幂等孩")
    _pay_deposit(client, h, c["id"])

    key = "deduct-idem-final-audit"
    body = {"amount": "50.00", "reason": "赔偿：图书损坏", "client_request_id": key}
    first = client.post(f"/api/admin/deposits/children/{c['id']}/deduct", json=body, headers=h)
    assert first.status_code == 200, first.text
    available = Decimal(first.json()["available_amount"])

    second = client.post(f"/api/admin/deposits/children/{c['id']}/deduct", json=body, headers=h)
    assert second.status_code == 200, second.text
    assert Decimal(second.json()["available_amount"]) == available, "同 key 重放不得二次扣款"

    with get_session() as db:
        rows = db.query(DepositLedger).filter(DepositLedger.client_request_id == key).all()
    assert len(rows) == 1, f"同一幂等键只允许一条台账，实得 {len(rows)} 条"


def test_consent_kill_switch_releases_writes(client: TestClient, monkeypatch):
    """X-10 应急开关：误拦时置 `CONSENT_DISABLE=true` 立即放行，不需要回滚代码。"""
    from backend.domain.identity import auth as auth_mod

    phone = "13980000013"
    _parent_child(phone=phone)
    token = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"}).json()["token"]
    monkeypatch.setattr(get_settings(), "CONSENT_ENFORCE", True)
    monkeypatch.setattr(get_settings(), "CONSENT_DISABLE", True)
    with get_session() as db:
        parent, _, _ = auth_mod.get_current_parent_ctx(_post_request(), f"Bearer {token}", db)
        assert parent.phone == phone
