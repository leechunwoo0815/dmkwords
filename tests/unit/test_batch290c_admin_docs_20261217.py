# tests/unit/test_batch290c_admin_docs_20261217.py — 批 290C 管理端/运维/文档收口回归
"""批 293（P2-10）：原源码字符串断言改为行为/权限/部署演练行为判据。"""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import date
from io import BytesIO
from pathlib import Path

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
    """后端 summary/detail 行为（UI 展开行纯函数由 admin-web/tests/acceptanceBlockers.test.ts 覆盖）。"""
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


def test_p1_17_r13_local_gate_and_admin_fixes_present(client: TestClient, staff_headers, tmp_path):
    """P2-10：权限由真实中间件行为验证；deploy --dry-run 在临时干净仓库真跑验证。"""
    root = Path(__file__).resolve().parents[2]
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "admin-web" / "dist" / "assets").mkdir(parents=True)
    shutil.copy2(root / "scripts" / "deploy.sh", repo / "scripts" / "deploy.sh")
    (repo / "admin-web" / "dist" / "assets" / "index-dryrun.js").write_text(
        "// dry-run chunk placeholder", encoding="utf-8"
    )
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(
        ["git", "init", "-b", "main"], cwd=repo, check=True, env=git_env, capture_output=True
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, env=git_env, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "dry-run fixture"],
        cwd=repo,
        check=True,
        env=git_env,
        capture_output=True,
    )
    proc = subprocess.run(
        ["bash", "scripts/deploy.sh", "pre-293", "--dry-run", "--skip-build"],
        cwd=repo,
        env={**os.environ, "DMK_SKIP_CI_CHECK": "1"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "[dry-run] 注意：本地 HEAD" in proc.stdout, proc.stdout
    assert "dry-run 结束（生产未被修改）" in proc.stdout, proc.stdout

    # 超管/运维面接口：staff 一律 403（后端真实鉴权，非前端藏按钮）
    assert client.get("/api/admin/dead-letters", headers=staff_headers).status_code == 403
    assert client.get("/api/admin/books/purge-preview", headers=staff_headers).status_code == 403
    assert (
        client.post(
            "/api/admin/orders/1/refund", json={"remark": "越权"}, headers=staff_headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/admin/refund-requests/1/execute",
            json={"success": True},
            headers=staff_headers,
        ).status_code
        == 403
    )
