# tests/unit/test_batch267_inherited_copies_20261209.py — B-47 幽灵副本（批 267）
"""外部复审 B-47 / 终审 X-22：软删只动 `books`、不动 `book_copies`，同 ISBN 复活或恢复时
旧副本原样回来——实体书若已丢失/报废，旧副本仍 available = 幽灵库存。

本文件钉住四条口径：
1. **同 ISBN 复活**：响应 `inherited_copies` 列出旧副本（码/状态），且这些副本仍在册；
2. **软删恢复**：恢复响应同样列出继承副本（与复活同口径）；
3. **审计留痕**：`book.create` / `book.restore` 的 detail 带 `inherited_count` 与清单；
4. **审计裁剪**：超过 50 本时 detail 只带 50 条并标 `truncated`（响应仍给全量）。

管理端「一键标维护」只调既有 `PUT /api/admin/copies/{id}/status`（原因固定），
其状态机行为已由副本用例覆盖；本文件只验证继承清单本身。
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.admin.models import AuditLog


def _create(client: TestClient, h: dict, isbn: str, title: str, copies: int) -> dict:
    r = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 1200, "copy_count": copies},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _delete(client: TestClient, h: dict, book_id: int) -> None:
    r = client.delete(f"/api/admin/books/{book_id}", headers=h)
    assert r.status_code == 200, r.text


def _audit_detail(action: str, book_id: int) -> dict:
    with get_session() as db:
        row = (
            db.query(AuditLog)
            .filter(AuditLog.action == action, AuditLog.target_id == str(book_id))
            .order_by(AuditLog.id.desc())
            .first()
        )
    assert row is not None, f"缺少审计 {action} target_id={book_id}"
    return json.loads(row.detail)


def test_recreate_same_isbn_returns_and_audits_inherited_copies(
    client: TestClient, admin_headers: dict
):
    h = admin_headers
    created = _create(client, h, "9782670000001", "B47 复活回归", 2)
    old_codes = [
        c["copy_code"]
        for c in client.get(f"/api/admin/books/{created['id']}/copies", headers=h).json()
    ]
    assert len(old_codes) == 2
    _delete(client, h, created["id"])

    revived = _create(client, h, "9782670000001", "B47 复活回归（重建）", 1)
    assert revived["id"] == created["id"], "同 ISBN 应复活同一 Book 行"
    inherited = revived["inherited_copies"]
    assert [c["copy_code"] for c in inherited] == old_codes
    assert all(c["status"] == "available" for c in inherited)

    copies = client.get(f"/api/admin/books/{revived['id']}/copies", headers=h).json()
    assert len(copies) == 3, "2 本继承 + 1 本本次新增"

    detail = _audit_detail("book.create", revived["id"])
    assert detail["inherited_count"] == 2
    assert [c["copy_code"] for c in detail["inherited_copies"]] == old_codes
    assert "truncated" not in detail


def test_restore_returns_and_audits_inherited_copies(client: TestClient, admin_headers: dict):
    h = admin_headers
    created = _create(client, h, "9782670000002", "B47 恢复回归", 2)
    _delete(client, h, created["id"])

    restored = client.post(f"/api/admin/books/{created['id']}/restore", headers=h)
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["status"] == 0, "恢复后仍是下架"
    assert len(body["inherited_copies"]) == 2
    assert all(c["status"] == "available" for c in body["inherited_copies"])

    detail = _audit_detail("book.restore", created["id"])
    assert detail["inherited_count"] == 2
    assert len(detail["inherited_copies"]) == 2


def test_inherited_audit_is_capped_at_50(client: TestClient, admin_headers: dict):
    h = admin_headers
    created = _create(client, h, "9782670000003", "B47 裁剪回归", 51)
    _delete(client, h, created["id"])

    revived = _create(client, h, "9782670000003", "B47 裁剪回归（重建）", 1)
    assert len(revived["inherited_copies"]) == 51, "响应给全量，前端才能逐本核对"

    detail = _audit_detail("book.create", revived["id"])
    assert detail["inherited_count"] == 51
    assert len(detail["inherited_copies"]) == 50, "审计 detail 最多 50 条"
    assert detail["truncated"] is True
