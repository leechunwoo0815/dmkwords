# tests/unit/test_batch262_inventory_races_20261209.py — 批 262（P1-01 删书守卫 / P1-06 管理端竞态）
"""判据：

P1-01：报损/遗失会把副本改成 maintenance/lost，但**不动借阅记录**。删书守卫若只数
`BookCopy.status == borrowed`，会删掉仍有 active/overdue 借阅的书目（还书/赔偿义务一起消失）。
判据：两种副本状态 × 两种未结清借阅状态 = 204/409 全拦；结案（returned）后可删。

P1-06：退会结算预览与开卡请求必须带"最后目标"序号守卫（A/B 逆序响应不得覆盖）。
前端组件行为由手测 S589 覆盖；这里钉住"守卫没有被删掉/退回旧写法"。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from backend.domain.catalog.models import BookCopy
from backend.domain.circulation.models import BorrowRecord
from tests.unit.helpers import next_isbn


def _family(client, admin_headers, phone: str) -> dict:
    p = client.post(
        "/api/admin/members/parents",
        json={"name": "批262家长", "phone": phone},
        headers=admin_headers,
    )
    assert p.status_code == 200, p.text
    c = client.post(
        f"/api/admin/members/parents/{p.json()['id']}/children",
        json={"name": "批262孩"},
        headers=admin_headers,
    )
    assert c.status_code == 200, c.text
    return c.json()


def _book(client, admin_headers, title: str) -> dict:
    r = client.post(
        "/api/admin/books",
        json={"isbn": next_isbn(), "title": title, "word_count": 100},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("copy_status", [BookCopy.STATUS_MAINTENANCE, BookCopy.STATUS_LOST])
@pytest.mark.parametrize("borrow_status", [BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE])
def test_delete_blocked_by_open_borrow_even_if_copy_damaged(
    client, admin_headers, db, copy_status, borrow_status
):
    child = _family(client, admin_headers, "13900009801")
    book = _book(client, admin_headers, "报损后删书")
    copy = BookCopy(book_id=book["id"], copy_code=f"C-{book['id']:05d}", status=copy_status)
    db.add(copy)
    db.flush()
    db.add(
        BorrowRecord(
            child_id=child["id"],
            copy_id=copy.id,
            book_id=book["id"],
            status=borrow_status,
            due_at=datetime.now() + timedelta(days=7),
        )
    )
    db.commit()

    r = client.delete(f"/api/admin/books/{book['id']}", headers=admin_headers)
    assert r.status_code == 409, f"{copy_status}/{borrow_status} 应拒绝删除：{r.text}"
    assert "未结清借阅" in r.text, r.text


def test_delete_allowed_after_borrow_closed(client, admin_headers, db):
    child = _family(client, admin_headers, "13900009802")
    book = _book(client, admin_headers, "结案后可删")
    copy = BookCopy(
        book_id=book["id"], copy_code=f"C-{book['id']:05d}", status=BookCopy.STATUS_MAINTENANCE
    )
    db.add(copy)
    db.flush()
    db.add(
        BorrowRecord(
            child_id=child["id"],
            copy_id=copy.id,
            book_id=book["id"],
            status=BorrowRecord.STATUS_RETURNED,
            due_at=datetime.now() + timedelta(days=7),
            returned_at=datetime.now(),
        )
    )
    db.commit()

    r = client.delete(f"/api/admin/books/{book['id']}", headers=admin_headers)
    assert r.status_code == 200, r.text


def test_admin_race_guards_are_wired():
    """P1-06 + 批 293（P2-10）：序号/目标守卫改为纯函数行为判据（不再读 TSX 源码字符串）。"""
    import pathlib
    import subprocess

    root = pathlib.Path(__file__).resolve().parents[2]
    probe = (
        "import assert from 'node:assert/strict';"
        "import { isCurrentSeq, isCurrentSeqAndTarget } from './admin-web/src/utils/requestRace.ts';"
        "assert.equal(isCurrentSeq(1, 1), true);"
        "assert.equal(isCurrentSeq(1, 2), false);"
        "assert.equal(isCurrentSeqAndTarget(1, 1, 7, 7), true);"
        "assert.equal(isCurrentSeqAndTarget(1, 2, 7, 7), false);"
        "assert.equal(isCurrentSeqAndTarget(1, 1, 7, 8), false);"
        "assert.equal(isCurrentSeqAndTarget(1, 1, null, null), false);"
        "console.log('race-ok');"
    )
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--input-type=module", "-e", probe],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0 and "race-ok" in proc.stdout, proc.stdout + proc.stderr
