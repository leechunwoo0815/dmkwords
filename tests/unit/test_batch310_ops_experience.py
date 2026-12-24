# tests/unit/test_batch310_ops_experience.py — 批 310 运营体验六项修复
"""覆盖本轮可自动验证的行为：

- 孩子建档：生日与 AR 值提交后真实落库（列表回读），空 AR=None、非法 AR=422；
- 图书管理正向筛选：已传封面 / 已传音频 / 已有测验题（停用/已删题不计）可组合，导出同口径；
- 管理端源码回归：活动图文详情无独立保存按钮、随底部保存提交；批量导入建议 ≤200 本。
"""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image

from tests.unit.helpers import mp3_bytes, next_isbn

ROOT = Path(__file__).resolve().parent.parent.parent


def _h(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _create_book(client: TestClient, h: dict, title: str) -> dict:
    r = client.post(
        "/api/admin/books",
        json={
            "isbn": next_isbn(),
            "title": title,
            "word_count": 300,
            "copy_count": 1,
            "author": "A",
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _jpg_bytes() -> bytes:
    img = Image.new("RGB", (12, 12), color="blue")
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _upload_cover(client: TestClient, h: dict, book_id: int) -> None:
    r = client.post(
        f"/api/admin/books/{book_id}/cover",
        files={"file": ("c.jpg", io.BytesIO(_jpg_bytes()), "image/jpeg")},
        headers=h,
    )
    assert r.status_code == 200, r.text


def _upload_audio(client: TestClient, h: dict, book_id: int) -> None:
    r = client.post(
        f"/api/admin/books/{book_id}/audio",
        files={"file": ("a.mp3", io.BytesIO(mp3_bytes(2)), "audio/mpeg")},
        headers=h,
    )
    assert r.status_code == 200, r.text


def _add_question(client: TestClient, h: dict, book_id: int, text: str = "Q?") -> dict:
    r = client.post(
        f"/api/admin/books/{book_id}/questions",
        json={
            "question_type": "single",
            "question_text": text,
            "options": ["A", "B", "C", "D"],
            "answer": "A",
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_child_create_persists_birthday_and_ar_level(client: TestClient):
    """建档提交生日/AR → 响应与列表回读均落库；AR 留空=None，非法值 422。"""
    h = _h(client)
    p = client.post(
        "/api/admin/members/parents",
        json={"name": "建档家长", "phone": "13996100001"},
        headers=h,
    )
    assert p.status_code == 200, p.text
    pid = p.json()["id"]

    r = client.post(
        f"/api/admin/members/parents/{pid}/children",
        json={
            "name": "生日AR孩",
            "gender": 2,
            "birthday": "2020-06-15",
            "grade": "一年级",
            "ar_level": "3.5",
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["birthday"] == "2020-06-15", body
    assert body["ar_level"] == "3.5", body

    lr = client.get("/api/admin/members/children?keyword=生日AR孩&page=1&page_size=20", headers=h)
    assert lr.status_code == 200, lr.text
    row = next(i for i in lr.json()["items"] if i["id"] == body["id"])
    assert row["birthday"] == "2020-06-15", row
    assert row["ar_level"] == "3.5", row

    # 留空 = 未配置（不写空串）
    r_blank = client.post(
        f"/api/admin/members/parents/{pid}/children",
        json={"name": "无AR孩", "gender": 1, "ar_level": ""},
        headers=h,
    )
    assert r_blank.status_code == 200, r_blank.text
    assert r_blank.json()["ar_level"] is None, r_blank.json()

    # 非法 AR 应拒绝（400 族），不能把脏值落库
    for bad in ("abc", "-1"):
        bad_r = client.post(
            f"/api/admin/members/parents/{pid}/children",
            json={"name": f"坏AR-{bad}", "gender": 1, "ar_level": bad},
            headers=h,
        )
        assert bad_r.status_code == 422, f"{bad}: {bad_r.status_code} {bad_r.text}"


def test_book_positive_resource_filters_composable_and_export(client: TestClient):
    """has_cover / has_audio / has_quiz 可组合；停用/已删题不算已有测验题；导出与列表同口径。"""
    h = _h(client)
    b_cover = _create_book(client, h, "仅封面")
    b_audio = _create_book(client, h, "仅音频")
    b_quiz = _create_book(client, h, "仅测验")
    b_all = _create_book(client, h, "全套齐备")
    b_empty = _create_book(client, h, "啥也没有")
    b_inactive = _create_book(client, h, "仅停用或已删题")

    _upload_cover(client, h, b_cover["id"])
    _upload_audio(client, h, b_audio["id"])
    _add_question(client, h, b_quiz["id"], "有效题")
    _upload_cover(client, h, b_all["id"])
    _upload_audio(client, h, b_all["id"])
    _add_question(client, h, b_all["id"], "全套题")

    q_inactive = _add_question(client, h, b_inactive["id"], "将停用")
    assert (
        client.post(f"/api/admin/questions/{q_inactive['id']}/toggle-active", headers=h).status_code
        == 200
    )
    q_deleted = _add_question(client, h, b_inactive["id"], "将删除")
    assert client.delete(f"/api/admin/questions/{q_deleted['id']}", headers=h).status_code == 200

    def ids(params: dict[str, str]) -> set[int]:
        r = client.get("/api/admin/books", params={"page_size": 100, **params}, headers=h)
        assert r.status_code == 200, r.text
        return {i["id"] for i in r.json()["items"]}

    assert ids({"has_cover": "true"}) == {b_cover["id"], b_all["id"]}
    assert ids({"has_audio": "true"}) == {b_audio["id"], b_all["id"]}
    assert ids({"has_quiz": "true"}) == {b_quiz["id"], b_all["id"]}, "停用/已删题不能算已有测验题"
    assert ids({"has_cover": "true", "has_audio": "true"}) == {b_all["id"]}
    assert ids({"has_cover": "true", "has_quiz": "true"}) == {b_all["id"]}
    assert ids({"has_audio": "true", "has_quiz": "true"}) == {b_all["id"]}
    assert ids({"has_cover": "true", "has_audio": "true", "has_quiz": "true"}) == {b_all["id"]}
    # 全不勾选时不误过滤
    all_ids = ids({})
    assert {
        b_cover["id"],
        b_audio["id"],
        b_quiz["id"],
        b_all["id"],
        b_empty["id"],
        b_inactive["id"],
    } <= all_ids

    # 导出同口径 + 页脚写明筛选
    exp = client.get("/api/admin/books/export", params={"has_quiz": "true"}, headers=h)
    assert exp.status_code == 200, exp.text
    ws = load_workbook(io.BytesIO(exp.content), read_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    titles = {row[2] for row in rows[1:] if isinstance(row[2], str) and row[2].strip()}
    assert titles == {"仅测验", "全套齐备"}, titles
    assert any("已有测验题" in str(cell) for row in rows for cell in row if cell), (
        "导出页脚缺筛选口径"
    )


def test_frontend_regressions_for_activity_detail_media_copy_and_child_create():
    """源码级回归：活动图文无独立保存按钮、批量导入建议 200 本、建档提交生日/AR。"""
    activity = (ROOT / "admin-web/src/pages/ActivityManage.tsx").read_text(encoding="utf-8")
    assert "保存图文详情" not in activity, "独立「保存图文详情」按钮/文案应已移除"
    assert "apiSaveDetailBlocks(editTarget.id, detailBlocks)" in activity, (
        "图文详情应随底部保存提交"
    )
    media = (ROOT / "admin-web/src/pages/book/MediaImportModal.tsx").read_text(encoding="utf-8")
    assert "单次建议不超过 200 本" in media
    assert "2000 本" not in media
    child = (ROOT / "admin-web/src/pages/member/ChildModals.tsx").read_text(encoding="utf-8")
    assert 'birthday: v.birthday ? dayjs(v.birthday).format("YYYY-MM-DD")' in child
    assert "ar_level: v.ar_level || undefined" in child
    assert 'name="ar_level"' in child
