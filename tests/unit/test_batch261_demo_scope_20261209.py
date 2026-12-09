# tests/unit/test_batch261_demo_scope_20261209.py — 批 261 P0-02（演示数据边界）
"""2026-12-09 专家审计 P0-02 的回归判据。

背景：`login_demo` 按 `DEMO_LOGIN_PHONE` 复用**真实会员家庭**（音频门禁需要有效会员）。
只读（非 GET 一律 403）挡不住"看"：订单、退款、押金、通知、周报、观察报告、成长统计、
个人记录等 GET 原先没有 demo 判定，任何演示访问者都能读到真实儿童/家庭数据。

修复：`get_current_parent_ctx` 唯一鉴权口按 `demo_read_blocked()` 统一 403 `demo_scope`；
token 直连的两类图片（观察报告图、周报图）在端点内显式 404（与海报/帖子图同口径）。
"""

from __future__ import annotations

import pytest

from backend.config import get_settings
from backend.domain.identity.demo_mask import demo_read_blocked
from tests.unit.test_wm12_refund_reconcile import _online_paid_order


@pytest.fixture
def demo_phone(monkeypatch):
    """把演示手机号指向指定家庭（`get_settings()` 是 lru_cache，改完必须清）。"""

    def _set(phone: str) -> None:
        monkeypatch.setenv("DEMO_LOGIN_PHONE", phone)
        monkeypatch.setenv("DEMO_LOGIN_ENABLED", "true")
        get_settings.cache_clear()

    yield _set
    get_settings.cache_clear()


def _clear_rate_limit() -> None:
    from backend.middleware.rate_limit import _limiter

    _limiter._requests.clear()


def _demo_headers(client, db, phone: str, demo_phone) -> tuple[dict, int, int]:
    """建一个已支付家庭 → 开演示 → 返回 (demo headers, child_id, order_id)。"""
    _clear_rate_limit()
    _parent, child, _mh, order = _online_paid_order(client, db, phone=phone)
    demo_phone(phone)
    r = client.post("/api/miniapp/login/demo", json={})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}, child["id"], order.id


#: 演示态必须 403 的敏感 GET（查询参数只用于"参数齐全"，判定在依赖层先发生）
SENSITIVE_GETS = (
    "/api/miniapp/orders?child_id={child}",
    "/api/miniapp/notifications",
    "/api/miniapp/refund-preview?child_id={child}&order_id={order}",
    "/api/miniapp/refund-requests?child_id={child}",
    "/api/miniapp/withdrawals?child_id={child}",
    "/api/miniapp/deposits?child_id={child}",
    "/api/miniapp/enrollments?child_id={child}",
    "/api/miniapp/observation-reports?child_id={child}",
    "/api/miniapp/checkins?child_id={child}",
    "/api/miniapp/reservations?child_id={child}",
    "/api/miniapp/vocabulary?child_id={child}",
    "/api/miniapp/favorites?child_id={child}",
    "/api/miniapp/borrows?child_id={child}",
    "/api/miniapp/continue-listening?child_id={child}",
    "/api/miniapp/reading-records?child_id={child}",
    "/api/miniapp/books/1/progress?child_id={child}",
    "/api/miniapp/circle/my-cards?child_id={child}",
)


def test_demo_sensitive_gets_are_blocked(client, db, demo_phone):
    """演示态：订单/资金/报告/个人记录 GET 一律 403 `demo_scope`。"""
    h, child_id, order_id = _demo_headers(client, db, "13800009981", demo_phone)
    for tpl in SENSITIVE_GETS:
        path = tpl.format(child=child_id, order=order_id)
        r = client.get(path, headers=h)
        assert r.status_code == 403, f"{path} 应 403，实际 {r.status_code}: {r.text}"
        assert r.json().get("error_code") == "demo_scope", f"{path}: {r.text}"


def test_demo_browse_endpoints_still_work(client, db, demo_phone):
    """演示态：书城/孩子列表/转让规则等浏览类不被误伤。"""
    h, child_id, _order_id = _demo_headers(client, db, "13800009982", demo_phone)

    books = client.get("/api/miniapp/books?page=1&page_size=1", headers=h)
    assert books.status_code == 200, books.text

    children = client.get("/api/miniapp/children", headers=h)
    assert children.status_code == 200, children.text
    assert children.json()["children"], "演示态仍要能看到（已脱敏的）孩子列表"

    # R9 已按会话脱敏的成长/周报出口：不得再 403（否则误伤已闭环的演示功能）
    growth = client.get(f"/api/miniapp/growth/summary?child_id={child_id}", headers=h)
    assert growth.status_code == 200, growth.text

    # 词义查询是只读功能（演示态不写生词本），同样放行
    lookup = client.get(
        f"/api/miniapp/vocabulary/lookup?word=adventure&child_id={child_id}", headers=h
    )
    assert lookup.status_code == 200, lookup.text
    assert lookup.json()["recorded"] is False

    # 转让规则是纯规则，前缀命中 /transfers 但必须放行
    cond = client.get(
        f"/api/miniapp/transfers/conditions?source_child_id={child_id}&target_child_id={child_id}",
        headers=h,
    )
    assert cond.status_code != 403, f"纯规则接口不得被 demo 边界误伤：{cond.text}"


def test_normal_parent_sensitive_gets_not_affected(client, db, demo_phone):
    """正常家长 token：同一批敏感接口不被 demo 边界误伤（有数据 → 200）。"""
    _clear_rate_limit()
    _parent, child, mh, order = _online_paid_order(client, db, phone="13800009983")
    orders = client.get(f"/api/miniapp/orders?child_id={child['id']}", headers=mh)
    assert orders.status_code == 200, orders.text
    assert orders.json(), "正常家长必须能读到自己的订单"

    preview = client.get(
        f"/api/miniapp/refund-preview?child_id={child['id']}&order_id={order.id}",
        headers=mh,
    )
    assert preview.status_code == 200, preview.text


def test_demo_observation_image_404(client, db, demo_phone):
    """演示态：观察报告原图（token 直连、不经过依赖）一律 404；周报图已脱敏，放行。"""
    h, child_id, _order_id = _demo_headers(client, db, "13800009984", demo_phone)
    token = h["Authorization"].split(" ", 1)[1]

    obs = client.get(f"/api/miniapp/observation-images/any.jpg?token={token}")
    assert obs.status_code == 404, obs.text
    # 周报图走 report_data 的脱敏値（R9），不再额外 404
    rep = client.get(f"/api/miniapp/reports/weekly/image?child_id={child_id}&token={token}")
    assert rep.status_code != 403, rep.text


def test_demo_read_blocked_policy_covers_categories():
    """策略单测：关键前缀命中、纯规则例外放行、书进度按后缀命中。"""
    for path in (
        "/api/miniapp/orders",
        "/api/miniapp/refund-requests",
        "/api/miniapp/deposits",
        "/api/miniapp/notifications",
        "/api/miniapp/observation-reports",
        "/api/miniapp/observation-images/x.jpg",
        "/api/miniapp/books/12/progress",
        "/api/miniapp/circle/my-cards",
    ):
        assert demo_read_blocked(path), path
    for path in (
        "/api/miniapp/transfers/conditions",
        "/api/miniapp/vocabulary/lookup",
        "/api/miniapp/books",
        "/api/miniapp/books/12",
        "/api/miniapp/children",
        "/api/miniapp/payment/plans",
        "/api/miniapp/circle/posts",
        # R9 已脱敏的成长/周报出口
        "/api/miniapp/growth/summary",
        "/api/miniapp/points",
        "/api/miniapp/passport",
        "/api/miniapp/reports/weekly",
        "/api/miniapp/reports/weekly/image",
    ):
        assert not demo_read_blocked(path), path
