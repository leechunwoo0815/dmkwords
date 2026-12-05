# tests/unit/test_export_footer_20261205.py — Q8：导出页脚 + 审计导出复用筛选
"""专家 2026-12-05 答复 Q8：导出文件**本身**要能回答"谁导的、什么时候导的、按什么条件导的"。

本文件钉住：
1. 三个导出（审计/看板/通知）末尾都有四行页脚，顺序固定、内容与当前操作人一致；
2. 审计导出接受与列表**同名同义**的筛选（action/target_type/keyword/start/end），
   文件里的数据行确实只有匹配记录，页脚摘要写的就是这组条件；
3. 非法时间 422（与列表同口径）；
4. 页脚不改变既有列结构（表头仍是原列名）；
5. 页脚不产生公式注入面（任何页脚单元格都不以 `=` 开头）。
"""

from __future__ import annotations

from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.database import get_session
from backend.domain.admin.models import AdminUser


def _sheet(content: bytes):
    return load_workbook(BytesIO(content)).active


def _rows(ws) -> list[list[str]]:
    return [[str(c.value) if c.value is not None else "" for c in row] for row in ws.iter_rows()]


def _footer(ws) -> list[str]:
    """页脚第一列（从"导出人："那行起连续四行）。"""
    rows = _rows(ws)
    start = next(i for i, row in enumerate(rows) if row and row[0].startswith("导出人："))
    return [rows[i][0] for i in range(start, start + 4)]


def _data_rows(ws) -> list[list[str]]:
    """表头（首个单元格为 ID）之后、页脚之前的行。"""
    rows = _rows(ws)
    header = next(i for i, row in enumerate(rows) if row and row[0] == "ID")
    start = next(i for i, row in enumerate(rows) if row and row[0].startswith("导出人："))
    # 页脚前有一行空行（不改变列结构），不计入数据行
    return [row for row in rows[header + 1 : start] if any(cell for cell in row)]


def test_audit_export_footer_and_filter_reuse(client: TestClient, admin_headers: dict):
    h = admin_headers
    # 造两条不同动作的审计：改配置 + 建书
    assert (
        client.put(
            "/api/admin/configs/borrow_limit", json={"value": "25", "reason": "Q8 用例"}, headers=h
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/admin/books",
            json={"isbn": "9780000000301", "title": "Q8 导出书", "word_count": 100},
            headers=h,
        ).status_code
        == 200
    )

    r = client.get(
        "/api/admin/audit-logs/export",
        params={
            "action": "config.update",
            "target_type": "system_config",
            "keyword": "borrow_limit",
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    ws = _sheet(r.content)

    data = _data_rows(ws)
    assert data, "筛选后应至少有一条（刚改过 borrow_limit）"
    for row in data:
        assert row[2] == "配置变更", f"动作列应为中文标签：{row}"
        assert row[3] == "系统配置"
        assert row[4] == "borrow_limit"

    footer = _footer(ws)
    assert footer[0] == "导出人：超级管理员"
    assert footer[1].startswith("导出时间：")
    assert footer[2] == "筛选条件：动作=配置变更；对象类型=系统配置；关键词=borrow_limit"
    assert footer[3].startswith(f"行数：{len(data)}（符合条件共 {len(data)} 条；上限 10000）")

    # 还原业务值
    client.put(
        "/api/admin/configs/borrow_limit", json={"value": "30", "reason": "Q8 用例复原"}, headers=h
    )


def test_audit_export_without_filters_says_all(client: TestClient, admin_headers: dict):
    r = client.get("/api/admin/audit-logs/export", headers=admin_headers)
    assert r.status_code == 200
    footer = _footer(_sheet(r.content))
    assert footer[2] == "筛选条件：全部记录"


def test_dashboard_and_notification_exports_have_footer(client: TestClient, admin_headers: dict):
    for path, _name in (
        ("/api/admin/dashboard/export", "dashboard"),
        ("/api/admin/notifications/export", "notifications"),
    ):
        r = client.get(path, headers=admin_headers)
        assert r.status_code == 200, (path, r.text)
        footer = _footer(_sheet(r.content))
        assert footer[0] == "导出人：超级管理员", path
        assert footer[1].startswith("导出时间："), path
        assert footer[2] == "筛选条件：全部记录", path
        assert footer[3].startswith("行数："), path


def test_export_rejects_bad_datetime(client: TestClient, admin_headers: dict):
    r = client.get(
        "/api/admin/audit-logs/export",
        params={"start": "2026-13-99"},
        headers=admin_headers,
    )
    assert r.status_code == 422, r.text


def test_export_footer_keeps_column_structure(client: TestClient, admin_headers: dict):
    """页脚追加在末尾——表头仍是原有列名（客户已有的 Excel 解析不能被破坏）。"""
    r = client.get("/api/admin/audit-logs/export", headers=admin_headers)
    rows = _rows(_sheet(r.content))
    header = next(row for row in rows if row and row[0] == "ID")
    assert header[:8] == ["ID", "操作人", "动作", "对象类型", "对象ID", "详情", "原因", "时间"]


def test_footer_never_starts_with_formula_prefix(client: TestClient, admin_headers: dict):
    """导出人/筛选值都带中文标签前缀，页脚任何单元格都不以 `=` 等公式字符开头。"""
    with get_session() as db:
        row = db.query(AdminUser).filter(AdminUser.username == "admin").first()
        original = row.display_name
        row.display_name = "=1+1"
        db.commit()
    try:
        r = client.get("/api/admin/audit-logs/export", headers=admin_headers)
        assert r.status_code == 200
        footer = _footer(_sheet(r.content))
        for cell in footer:
            assert not cell.startswith(("=", "+", "-", "@")), cell
        assert "=1+1" in footer[0], "显示名原样保留在「导出人：」之后，不会被吞掉"
    finally:
        with get_session() as db:
            row = db.query(AdminUser).filter(AdminUser.username == "admin").first()
            row.display_name = original
            db.commit()
