# tests/unit/test_batch266_book_entry_time_20261209.py — 批 266（甲方 2026-12-09）
"""两条甲方新需求的回归判据。

1. **图书录入时间**：管理端列表/详情必须能看到 `books.create_time`。
   现状核实（开工前）：书目时间字段是 `BaseModel.create_time`，**没有 created_at 列**；
   该字段此前未进 `BookResponse`，前端拿不到。本文件钉住：
   - 创建响应带 `create_time`；
   - 列表与详情返回同一值，且与库内 `books.create_time` 逐秒一致；
   - 历史数据不为空（schema 必填，缺字段会 500/校验失败）。
2. **阅读页书名换行**：`reader.wxss` 的 `.book-title` 不得再 `white-space: nowrap`；
   必须是最多 2 行（`-webkit-line-clamp: 2`）且长英文单词可断行。
   小程序样式无 Python 运行时，只能读文本核对；行为面由 `docs/04` S612 真机验收兜底。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.catalog.models import Book

ROOT = Path(__file__).resolve().parents[2]


def _create(client: TestClient, h: dict, isbn: str, title: str) -> dict:
    r = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 1200},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_entry_time_is_returned_by_create_list_and_detail(client: TestClient, admin_headers: dict):
    title = "批266 录入时间回归书"
    created = _create(client, admin_headers, "9782660000001", title)
    created_at = created.get("create_time")
    assert created_at, f"创建响应缺 create_time：{created}"
    assert created_at[:16].count("-") == 2 and "T" in created_at, created_at

    detail = client.get(f"/api/admin/books/{created['id']}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    detail_at = detail.json()["create_time"]

    listing = client.get(
        "/api/admin/books",
        params={"keyword": title, "page_size": 100},
        headers=admin_headers,
    )
    assert listing.status_code == 200, listing.text
    item = next(x for x in listing.json()["items"] if x["id"] == created["id"])
    assert item["create_time"] == detail_at

    # 列表/详情读的是库内值（同源）；创建响应来自提交前的 ORM 对象，MySQL DATETIME(0)
    # 会把微秒四舍五入到秒（如 .820209 → 下一秒），故只要求 ±1s。
    with get_session() as db:
        row = db.get(Book, created["id"])
        assert row is not None
        assert datetime.fromisoformat(detail_at) == row.create_time
        skew = abs((datetime.fromisoformat(created_at) - row.create_time).total_seconds())
        assert skew <= 1, f"创建响应与库内值相差 {skew}s：{created_at} vs {row.create_time}"


def test_reader_book_title_wraps_two_lines_and_breaks_long_words():
    css = (ROOT / "miniapp/pages/reading-pkg/reader/reader.wxss").read_text(encoding="utf-8")
    assert ".book-title {" in css
    block = css.split(".book-title {", 1)[1].split("}", 1)[0]

    assert "white-space: nowrap" not in block, "书名不得再 nowrap 硬截断"
    assert "-webkit-line-clamp: 2" in block, "书名最多 2 行、超出省略"
    assert "-webkit-box-orient: vertical" in block
    # 父容器 align-items:center：不钉宽度时标题按 max-content 撑开，两端同时溢出
    assert "width: 100%" in block, "标题必须钉住宽度，否则居中的长书名两端仍会被裁"
    assert "overflow-wrap: break-word" in block, "长英文单词必须允许断行"
    assert "word-break: break-word" in block
