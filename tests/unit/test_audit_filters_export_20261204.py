# tests/unit/test_audit_filters_export_20261204.py — B-04 审计筛选 + B-15 导出留痕
"""外部商业化审查两条 P1：

- **B-04**：审计页只能按「谁（actor_id）/ 动作（action）」筛，回答不了"这张订单昨天下午被谁动过"
  ——缺对象类型、关键词、时间范围；
- **B-15**：审计 / 看板 / 通知三个导出端点**零留痕**。"谁在什么时候导出了全量审计"事后无法回答，
  而导出恰是最容易把数据带走的动作。

本文件钉住：三类筛选与组合、时间边界（含端点）、非法时间 422、以及三个导出各写一条审计（只记动作与体量）。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.admin.models import AuditLog


def _seed() -> datetime:
    """造三条可区分的审计行（不同人 / 对象类型 / 时间 / 原因）；返回"今天那条"的时间基准。"""
    now = datetime.now()
    rows = [
        {
            "actor_id": 1,
            "actor_name": "超级管理员",
            "action": "order.confirm_payment",
            "target_type": "order",
            "target_id": "DMK20261204001",
            "detail": json.dumps({"amount": "50.00"}, ensure_ascii=False),
            "reason": "人工收款确认",
            "created_at": now - timedelta(days=2),
        },
        {
            "actor_id": 2,
            "actor_name": "运营专员01",
            "action": "child.update_profile",
            "target_type": "child",
            "target_id": "77",
            "detail": json.dumps({"name": "小明"}, ensure_ascii=False),
            "reason": "家长电话更正",
            "created_at": now - timedelta(days=1),
        },
        {
            "actor_id": 2,
            "actor_name": "运营专员01",
            "action": "book.update",
            "target_type": "book",
            "target_id": "88",
            "detail": json.dumps({"title": "Charlotte's Web"}, ensure_ascii=False),
            "reason": "补 AR 档位",
            "created_at": now,
        },
    ]
    with get_session() as db:
        for r in rows:
            db.add(AuditLog(**r))
        db.commit()
    return now


def _ids(client: TestClient, h: dict, **params) -> list[str]:
    r = client.get("/api/admin/audit-logs", params={"page_size": 100, **params}, headers=h)
    assert r.status_code == 200, r.text
    return [row["target_id"] for row in r.json()["items"]]


def test_filter_by_target_type(client: TestClient, admin_headers: dict):
    _seed()
    assert _ids(client, admin_headers, target_type="order") == ["DMK20261204001"]
    assert _ids(client, admin_headers, target_type="child") == ["77"]
    # 未知类型不猜：命中 0 条（不是"筛出全部"）
    assert _ids(client, admin_headers, target_type="no_such_type") == []


def test_filter_by_keyword_hits_actor_target_and_reason(client: TestClient, admin_headers: dict):
    _seed()
    assert _ids(client, admin_headers, keyword="运营专员01") == ["88", "77"]  # 操作人
    assert _ids(client, admin_headers, keyword="DMK20261204001") == ["DMK20261204001"]  # 对象标识
    assert _ids(client, admin_headers, keyword="家长电话") == ["77"]  # 原因
    assert _ids(client, admin_headers, keyword="根本不存在") == []


def test_filter_by_time_range_is_inclusive(client: TestClient, admin_headers: dict):
    now = _seed()
    start = (now - timedelta(days=1, hours=1)).isoformat()
    end = (now - timedelta(days=1) + timedelta(hours=1)).isoformat()
    # 只覆盖"昨天那条"（child 77）
    assert _ids(client, admin_headers, start=start, end=end) == ["77"]
    # 边界含端点：起点早于记录时间 1 秒 → 记录必须还在（>= 而非 >）
    # 存储精度提醒：`audit_logs.created_at` 是 MySQL `DATETIME(0)`，写入时**小数秒会被取整**
    # （.5+ 会进位到下一秒），所以不能用"记录时间 ± 1 毫秒/1 秒"卡边界——那样会随毫秒数随机红/绿
    # （首轮 full 实测：单独跑绿、并行跑红，就是这条）。要么留足余量，要么显式断言往返值。
    exact_second = now.replace(microsecond=0)
    assert "88" in _ids(
        client, admin_headers, start=(exact_second - timedelta(seconds=1)).isoformat()
    )
    # 起点晚 3 秒（> 取整误差）→ 今天那条被排除（证明起点真的生效）
    assert "88" not in _ids(
        client, admin_headers, start=(exact_second + timedelta(seconds=3)).isoformat()
    )


def test_combined_filters_intersect(client: TestClient, admin_headers: dict):
    _seed()
    assert _ids(client, admin_headers, keyword="运营专员01", target_type="book") == ["88"]
    assert _ids(client, admin_headers, keyword="运营专员01", target_type="order") == []


def test_invalid_time_returns_422(client: TestClient, admin_headers: dict):
    r = client.get("/api/admin/audit-logs", params={"start": "昨天"}, headers=admin_headers)
    assert r.status_code == 422, r.text
    assert "时间格式不正确" in r.text


def test_staff_cannot_read_audit_logs(client: TestClient, staff_headers: dict):
    assert client.get("/api/admin/audit-logs", headers=staff_headers).status_code == 403


# ==================== B-15：导出留痕 ====================


def _export_rows(action: str) -> list[AuditLog]:
    with get_session() as db:
        return db.query(AuditLog).filter(AuditLog.action == action).all()


def test_audit_export_is_recorded(client: TestClient, admin_headers: dict):
    r = client.get("/api/admin/audit-logs/export", headers=admin_headers)
    assert r.status_code == 200
    rows = _export_rows("audit.export")
    assert rows, "导出审计日志必须留痕（B-15）"
    row = rows[-1]
    assert row.target_type == "audit_log"
    assert json.loads(row.detail)["bytes"] > 0, "至少记录体量，便于判断是否被批量带走"
    assert row.actor_id == 1


def test_dashboard_export_is_recorded(client: TestClient, admin_headers: dict):
    r = client.get("/api/admin/dashboard/export", headers=admin_headers)
    assert r.status_code == 200
    assert _export_rows("dashboard.export"), "导出经营看板必须留痕"


def test_notification_export_is_recorded(client: TestClient, admin_headers: dict):
    r = client.get("/api/admin/notifications/export", headers=admin_headers)
    assert r.status_code == 200
    assert _export_rows("notification.export_admin"), "导出通知记录必须留痕"


def test_export_does_not_store_content(client: TestClient, admin_headers: dict):
    """留痕只记动作与体量——不得把导出内容（家长姓名/手机号）二次写进审计。"""
    client.get("/api/admin/audit-logs/export", headers=admin_headers)
    row = _export_rows("audit.export")[-1]
    detail = json.loads(row.detail)
    assert set(detail.keys()) == {"bytes"}, f"detail 只该有体量，实际 {detail}"
