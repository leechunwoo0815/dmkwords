# tests/unit/test_batch290c_admin_docs_20261217.py — 批 290C 管理端/运维/文档收口回归
from __future__ import annotations

from datetime import date
from io import BytesIO

from fastapi.testclient import TestClient

from tests.unit.test_batch267_inherited_copies_20261209 import _create, _delete
from tests.unit.test_wm10_concurrency import _family, _h


def test_p1_01_revive_book_response_copy_count_includes_inherited(
    client: TestClient, admin_headers
):
    h = admin_headers
    created = _create(client, h, "9782901000001", "S613 复活计数", 2)
    _delete(client, h, created["id"])
    revived = _create(client, h, "9782901000001", "S613 复活计数（重建）", 1)
    assert revived["id"] == created["id"]
    assert len(revived["inherited_copies"]) == 2
    assert revived["copy_count"] == 3, "响应 copy_count 必须是库内在册总数（2 继承 + 1 新增）"


def test_p1_14_order_counts_returns_server_today(client: TestClient):
    h = _h(client)
    body = client.get("/api/admin/orders/counts", headers=h).json()
    assert body["today"] == date.today().isoformat()


def test_p1_03_order_export_over_limit_writes_first_row_notice(client: TestClient, monkeypatch):
    from openpyxl import load_workbook

    from backend.domain.identity import order_export

    h = _h(client)
    _p, child, _mini = _family(client, h, "13800290101", "导出超限孩")
    # 两个不同订单类型，避免会员类在途单闸把第二笔拦成 409
    for order_type in ("observation_fee", "deposit"):
        r = client.post(
            "/api/admin/orders",
            json={"child_id": child["id"], "order_type": order_type},
            headers=h,
        )
        assert r.status_code == 200, r.text
    monkeypatch.setattr(order_export, "ORDER_EXPORT_LIMIT", 1)
    r = client.get(f"/api/admin/orders/export?child_id={child['id']}", headers=h)
    assert r.status_code == 200, r.text
    wb = load_workbook(BytesIO(r.content))
    ws = wb["订单"]
    values = [list(row) for row in ws.iter_rows(values_only=True)]
    assert "注意：" in str(values[0][0]), f"首行应是超限提示：{values[0][:1]}"
    assert "仅导出最新 1 条" in str(values[0][0])
    footer = " ".join(str(v) for row in values[-5:] for v in row if v is not None)
    assert "已达上限" in footer, footer


def test_p1_13_alert_summary_carries_last_error_and_ui_expands_detail():
    from backend.common.notification_models import Notification
    from backend.database import get_session
    from backend.domain.admin.alert_service import AlertStatusService
    from backend.domain.identity.models import Parent

    with get_session() as db:
        parent = Parent(name="告警家长", phone="13800290102", wechat_openid="openid-alert")
        db.add(parent)
        db.commit()
        db.add(
            Notification(
                parent_id=parent.id,
                scene="p290c.alert.fail",
                category=Notification.CATEGORY_OTHER,
                title="失败通知",
                content="内容",
                dedup_key="p290c",
                wechat_status=Notification.WECHAT_FAILED,
                wechat_error="43004 用户未授权",
            )
        )
        db.commit()
        service = AlertStatusService(db)
        item = next(i for i in service.status()["items"] if i["key"] == "notification_failures")
        assert "最后错误" in item["summary"] and "43004" in item["summary"]
        assert item["detail"]["last_error"].startswith("43004")

    ui = (
        __import__("pathlib").Path(__file__).resolve().parents[2]
        / "admin-web/src/pages/OpsAlerts.tsx"
    ).read_text(encoding="utf-8")
    assert "expandable={{" in ui and "JSON.stringify(record.detail" in ui


def test_p1_17_r13_local_gate_and_admin_fixes_present():
    root = __import__("pathlib").Path(__file__).resolve().parents[2]
    purge = (root / "admin-web/src/pages/book/PurgeModal.tsx").read_text(encoding="utf-8")
    assert 'user?.role !== "superadmin"' in purge
    dead = (root / "admin-web/src/components/DeadLetterPanel.tsx").read_text(encoding="utf-8")
    assert 'hasPermission(permissions, "ops.view")' in dead
    actions = (root / "admin-web/src/pages/member/useMemberActions.tsx").read_text(encoding="utf-8")
    assert "仅超级管理员可发起退款申请" in actions
    modal = (root / "admin-web/src/pages/book/InheritedCopiesModal.tsx").read_text(encoding="utf-8")
    assert "const closeModal = () => {\n    onDone();" in modal
    assert "    onDone();\n  };" not in modal.split("const closeModal")[0]
    saved = (root / "admin-web/src/components/SavedViews.tsx").read_text(encoding="utf-8")
    assert "if (def && claimDefaultViewApplication" in saved
    deploy = (root / "scripts/deploy.sh").read_text(encoding="utf-8")
    assert "Cache-Control 含 immutable" in deploy
    assert "[dry-run] 注意：本地 HEAD" in deploy
