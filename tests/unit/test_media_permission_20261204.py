# tests/unit/test_media_permission_20261204.py — B-01(P0)/B-09(P1) 运维面权限收口
"""外部审查 v2 的唯一 P0：`/api/admin/media/file` 只要 admin JWT 有效就下发，且不判保护目录
→ 任何 staff 拿到（或猜到）路径即可读 `voucher/`（收款凭证）、`observation/`（评估报告图）、
`.trash/`（回收站）里的文件。以及 B-09：文件管理页（备份路径/发布快照/日志/磁盘/凭证清点）
跟着 `dashboard.view` 一起发给了 staff。

本文件钉住的判据（口径见 `docs/任务包-20261204-运维权限收口B01B09.md`）：
1. `ops.view` 是**仅超管**码：staff 恒 403、超管放行；
2. staff（无 ops.view）打 `/media/storage`、`/media/files`、`/media/file` 全部 403；
3. **受保护目录判据**（防御纵深）：即使某天把 ops.view 发给 staff，`voucher/`、`observation/`、
   `.trash/` 对非超管仍 404；`cover/../voucher/x.jpg` 这类解析后仍落在 uploads 内的绕过也 404；
4. 超管照旧可预览（含 `?token=` 下行通道——FileManager 的 `<img>`/`<audio>` 带不了 Authorization 头）；
5. 回收站「还原」按钮的数据前提：`/media/files?category=trash` 的 `trash_entry_id` **必须非空**
   （2026-12-04 验收实测 239/239 全 null，按钮永不渲染）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import backend.domain.admin.service as admin_service
from backend.config import get_settings
from backend.domain.admin.models import AdminUser


def _touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture()
def uploads(tmp_path, monkeypatch):
    root = tmp_path / "uploads"
    root.mkdir()
    monkeypatch.setattr(get_settings(), "UPLOADS_DIR", str(root))
    return root


@pytest.fixture()
def staff_with_ops_view(monkeypatch):
    """模拟"将来把 ops.view 发给 staff"——让受保护目录 404 那条判据真的被执行到。

    现状 ops.view 仅超管，staff 连门都进不去（403），保护目录分支走不到；本条夹具把 staff 目录
    临时补上 ops.view，证明**即使权限放宽，保护目录也不会跟着漏**。
    """
    monkeypatch.setattr(
        admin_service, "STAFF_PERMISSIONS", [*admin_service.STAFF_PERMISSIONS, "ops.view"]
    )
    return None


def test_ops_view_is_super_admin_only():
    assert admin_service.role_has_permission(AdminUser.ROLE_SUPER_ADMIN, "ops.view") is True
    assert admin_service.role_has_permission("staff", "ops.view") is False
    # 目录层断言：它必须出现在"仅超管"目录里（否则就是又把运维面发给了 staff）
    assert "ops.view" in admin_service.SUPER_ADMIN_ONLY_PERMISSIONS
    assert "ops.view" not in admin_service.STAFF_PERMISSIONS


def test_staff_cannot_reach_file_manager(client: TestClient, uploads: Path, staff_headers: dict):
    _touch(uploads / "cover/9780/x.jpg")
    for url, params in (
        ("/api/admin/media/storage", None),
        ("/api/admin/media/files", {"category": "book_cover"}),
        ("/api/admin/media/file", {"path": "cover/9780/x.jpg"}),
    ):
        r = client.get(url, params=params, headers=staff_headers)
        assert r.status_code == 403, f"{url} 应 403（staff 无 ops.view），实际 {r.status_code}"
        assert "权限不足" in r.text


def test_super_admin_can_preview_with_header_and_query_token(
    client: TestClient, uploads: Path, admin_headers: dict
):
    _touch(uploads / "cover/9780/x.jpg", b"cover-bytes")
    r = client.get(
        "/api/admin/media/file", params={"path": "cover/9780/x.jpg"}, headers=admin_headers
    )
    assert r.status_code == 200
    assert r.content == b"cover-bytes"
    # 下行通道：`<img src>` / `<audio src>` 带不了 Authorization 头，只带 ?token=
    token = admin_headers["Authorization"].removeprefix("Bearer ")
    r2 = client.get("/api/admin/media/file", params={"path": "cover/9780/x.jpg", "token": token})
    assert r2.status_code == 200
    assert r2.content == b"cover-bytes"


def test_no_token_is_401(client: TestClient, uploads: Path):
    _touch(uploads / "cover/9780/x.jpg")
    r = client.get("/api/admin/media/file", params={"path": "cover/9780/x.jpg"})
    assert r.status_code == 401


def test_super_admin_may_read_protected_dirs(
    client: TestClient, uploads: Path, admin_headers: dict
):
    """超管放行保护目录（回收站预览是还原前的刚需）。"""
    _touch(uploads / "voucher/DMK1_aaaa.jpg", b"voucher")
    _touch(uploads / ".trash/20261203-120000/cover/9780/old.jpg", b"old")
    for rel in ("voucher/DMK1_aaaa.jpg", ".trash/20261203-120000/cover/9780/old.jpg"):
        r = client.get("/api/admin/media/file", params={"path": rel}, headers=admin_headers)
        assert r.status_code == 200, f"{rel} 超管应可读，实际 {r.status_code}"


@pytest.mark.usefixtures("staff_with_ops_view")
def test_protected_dirs_are_404_for_non_super_even_with_ops_view(
    client: TestClient, uploads: Path, staff_headers: dict
):
    """防御纵深：权限放宽到 staff 也只会看到业务媒体，保护目录与回收站仍取不到。"""
    _touch(uploads / "voucher/DMK1_aaaa.jpg", b"voucher")
    _touch(uploads / "observation/child_1_aaaa.png", b"obs")
    _touch(uploads / ".trash/20261203-120000/cover/9780/old.jpg", b"old")
    _touch(uploads / "cover/9780/ok.jpg", b"ok")
    for rel in (
        "voucher/DMK1_aaaa.jpg",
        "observation/child_1_aaaa.png",
        ".trash/20261203-120000/cover/9780/old.jpg",
        # 解析后落在 uploads 内、但目标是保护目录（2026-10-12 修过的同一类绕过）
        "cover/../voucher/DMK1_aaaa.jpg",
    ):
        r = client.get("/api/admin/media/file", params={"path": rel}, headers=staff_headers)
        assert r.status_code == 404, f"{rel} 非超管应 404，实际 {r.status_code}"
        assert "文件不存在" in r.text
    # 普通业务媒体不受影响
    r = client.get(
        "/api/admin/media/file", params={"path": "cover/9780/ok.jpg"}, headers=staff_headers
    )
    assert r.status_code == 200


@pytest.mark.usefixtures("staff_with_ops_view")
def test_traversal_outside_uploads_is_404(client: TestClient, uploads: Path, staff_headers: dict):
    for rel in ("../../../etc/passwd", "/etc/passwd", "cover\\..\\..\\etc\\passwd"):
        r = client.get("/api/admin/media/file", params={"path": rel}, headers=staff_headers)
        assert r.status_code == 404, f"{rel} 应 404，实际 {r.status_code}"


def test_trash_entry_id_is_exposed_for_restore(
    client: TestClient, uploads: Path, admin_headers: dict
):
    """回收站行必须带 trash_entry_id，否则前端「还原」按钮永不渲染（P2 实测 239/239 null）。"""
    from backend.database import get_session
    from backend.domain.admin.media_models import MediaTrashEntry

    batch = "20261203-120000"
    _touch(uploads / f".trash/{batch}/cover/9780/old.jpg", b"old")
    _touch(uploads / f".trash/{batch}/voucher/DMK1_bbbb.jpg", b"voucher")
    with get_session() as db:
        for rel, bucket in (
            ("cover/9780/old.jpg", "cover/"),
            ("voucher/DMK1_bbbb.jpg", "voucher/"),
        ):
            db.add(
                MediaTrashEntry(
                    rel_path=rel,
                    bucket=bucket,
                    bytes=3,
                    batch=batch,
                    state=MediaTrashEntry.STATE_TRASHED,
                    actor_id=1,
                    actor_name="管理员",
                )
            )
        db.commit()
        want = {e.rel_path: e.id for e in db.query(MediaTrashEntry).all()}

    rows = client.get(
        "/api/admin/media/files", params={"category": "trash"}, headers=admin_headers
    ).json()
    mapping = {row["rel_path"]: row["trash_entry_id"] for row in rows["items"]}
    assert mapping[f".trash/{batch}/cover/9780/old.jpg"] == want["cover/9780/old.jpg"]
    assert mapping[f".trash/{batch}/voucher/DMK1_bbbb.jpg"] == want["voucher/DMK1_bbbb.jpg"]

    # 端到端：拿列表给的 id 真能还原（不是造一个假 id 骗前端）
    entry_id = mapping[f".trash/{batch}/cover/9780/old.jpg"]
    r = client.post(f"/api/admin/media/trash/{entry_id}/restore", headers=admin_headers)
    assert r.status_code == 200, r.text
    assert (uploads / "cover/9780/old.jpg").is_file()
    assert not (uploads / f".trash/{batch}/cover/9780/old.jpg").exists()


def test_trash_entry_id_maps_historical_prefixed_form(
    client: TestClient, uploads: Path, admin_headers: dict
):
    """历史形态兜底：`rel_path` 本身已带 `.trash/` 前缀的条目也要能指到。"""
    from backend.database import get_session
    from backend.domain.admin.media_models import MediaTrashEntry

    rel = ".trash/20261201-090000/circle/card_x.jpg"
    _touch(uploads / rel, b"card")
    with get_session() as db:
        db.add(
            MediaTrashEntry(
                rel_path=rel,
                bucket=".trash/",
                bytes=4,
                batch="",
                state=MediaTrashEntry.STATE_TRASHED,
                actor_id=1,
                actor_name="管理员",
            )
        )
        db.commit()
        entry_id = db.query(MediaTrashEntry).one().id

    rows = client.get(
        "/api/admin/media/files", params={"category": "trash"}, headers=admin_headers
    ).json()
    mapping = {row["rel_path"]: row["trash_entry_id"] for row in rows["items"]}
    assert mapping[rel] == entry_id
