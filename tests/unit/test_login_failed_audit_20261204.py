# tests/unit/test_login_failed_audit_20261204.py — B-03：登录失败必须留痕
"""外部商业化审查 P1（B-03）：审计里只有成功的 `login`，**失败的登录一次都不记**。

后果：口令喷洒/暴力破解在审计里完全看不见——恰恰"谁在试"只在失败时最需要。本用例钉住：
1. 密码错 → 401，且写一条 `login_failed`（`detail.reason=bad_password`、`actor_id` = 该账号 id）；
2. 用户名不存在 → 401，同样留痕（`actor_id=0`、`reason=unknown_user`），**响应文案与密码错一致**
   （不泄露用户名是否存在）；
3. 账号禁用 → 403，留痕 `reason=disabled`；
4. 成功登录仍只写 `login`（不误报失败），且失败条目带来源 IP 字段（有值/可为 unknown）。
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.admin.models import AuditLog


def _failed_rows(username: str) -> list[AuditLog]:
    with get_session() as db:
        return (
            db.query(AuditLog)
            .filter(AuditLog.action == AuditLog.ACTION_LOGIN_FAILED)
            .order_by(AuditLog.id)
            .all()
        )


def _detail(row: AuditLog) -> dict:
    return json.loads(row.detail or "{}")


def test_wrong_password_is_audited(client: TestClient):
    r = client.post("/api/admin/login", json={"username": "admin", "password": "definitely-wrong"})
    assert r.status_code == 401
    rows = [row for row in _failed_rows("admin") if _detail(row)["username"] == "admin"]
    assert rows, "密码错也必须留痕（B-03）"
    row = rows[-1]
    assert _detail(row)["reason"] == "bad_password"
    assert row.actor_id == 1, "已知账号要记到该账号头上"
    assert "ip" in _detail(row)


def test_unknown_username_is_audited_without_enumeration(client: TestClient):
    r = client.post("/api/admin/login", json={"username": "ghost_user", "password": "whatever"})
    assert r.status_code == 401
    # 响应文案与"密码错"完全一致（不泄露用户名是否存在）
    r2 = client.post("/api/admin/login", json={"username": "admin", "password": "wrong"})
    assert r.json()["detail"] == r2.json()["detail"]

    rows = [row for row in _failed_rows("ghost_user") if _detail(row)["username"] == "ghost_user"]
    assert rows, "未知用户名也要留痕（口令喷洒的第一现场）"
    row = rows[-1]
    assert row.actor_id == 0, "用户名不存在时没有可归属的账号"
    assert row.actor_name == "ghost_user"
    assert _detail(row)["reason"] == "unknown_user"


def test_disabled_account_is_audited(client: TestClient, admin_headers: dict):
    created = client.post(
        "/api/admin/staff",
        json={
            "username": "b03_disabled",
            "password": "dmkwords-dev-only",
            "display_name": "停用测试员",
            "role": "staff",
        },
        headers=admin_headers,
    )
    assert created.status_code == 200, created.text
    staff_id = created.json()["id"]
    off = client.put(
        f"/api/admin/staff/{staff_id}/status", json={"status": 0}, headers=admin_headers
    )
    assert off.status_code == 200, off.text

    r = client.post(
        "/api/admin/login", json={"username": "b03_disabled", "password": "dmkwords-dev-only"}
    )
    assert r.status_code == 403
    rows = [
        row for row in _failed_rows("b03_disabled") if _detail(row)["username"] == "b03_disabled"
    ]
    assert rows and _detail(rows[-1])["reason"] == "disabled"
    assert rows[-1].actor_id == staff_id


def test_successful_login_is_not_marked_failed(client: TestClient):
    before = len([row for row in _failed_rows("admin") if _detail(row).get("username") == "admin"])
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    assert r.status_code == 200
    after = [row for row in _failed_rows("admin") if _detail(row).get("username") == "admin"]
    assert len(after) == before, "成功登录不得写 login_failed"
    with get_session() as db:
        assert db.query(AuditLog).filter(AuditLog.action == AuditLog.ACTION_LOGIN).count() >= 1, (
            "成功登录仍写 login"
        )
