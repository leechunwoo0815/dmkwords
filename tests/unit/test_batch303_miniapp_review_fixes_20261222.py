# tests/unit/test_batch303_miniapp_review_fixes_20261222.py — 批 303 小程序复查修复回归
"""2026-12-22 外部复查 MINI-01～MINI-05 的回归判据。

- 小程序侧：执行 `scripts/miniapp_selftest.js` 真跑页面/工具桩件（不读源码字符串做行为断言），
  锁住完播补报原起点/单飞、book-detail 首进不重复请求、演示按钮提示、活动详情演示态隐藏。
- 后端侧：演示会话 GET `/api/miniapp/activities` 与活动详情不得下发真实 `my_enrollment`
  （含 `ticket_code/child_id`）；普通家长 token 仍正常可见。
"""

from __future__ import annotations

import subprocess
from functools import lru_cache
from pathlib import Path

import pytest

from backend.config import get_settings
from tests.unit.test_wm9_activity import _h, _mk_activity, _mk_child

ROOT = Path(__file__).resolve().parents[2]


@lru_cache(maxsize=1)
def _selftest_output() -> str:
    proc = subprocess.run(
        ["node", "scripts/miniapp_selftest.js"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def _ok(title: str) -> None:
    out = _selftest_output()
    assert f"✓ {title}" in out, f"行为自检缺少通过行：{title}\n{out[-2000:]}"


def test_mini_selftest_regressions():
    """批 303（MINI-01/03/04/05 + 复查补丁 B303-R1）：小程序行为断言全绿。"""
    _ok("批303 MINI-01 重听后不再补报 [0,178] 且同笔只发一次")
    _ok("批303 MINI-01 完播失败后重听立即退出：只补报一笔 [10,178] 且不出现 [0,178]")
    _ok("批303 MINI-01 重听补报失败后 onHide 仍用原始起点（pending 起点不被改成 0）")
    _ok("批303 B303-R1 完播失败直接退出：仍补报唯一一笔 [10,178]")
    _ok("批303 MINI-02 活动详情演示态隐藏真实报名/签到码并标记只读")
    _ok("批303 MINI-03 book-detail 首进 onShow 不重复发进度/收藏/借阅/测验请求")
    _ok("批303 MINI-03 book-detail 返回页 onShow 仍正常刷新")
    _ok("批303 MINI-04 book-detail demo 预约提示仅可浏览（不提示重试加载）")
    _ok("批303 MINI-04 book-detail demo 挑战提示仅可浏览（不误报听完 95%）")
    _ok("批303 MINI-05 阅读器首屏书名加载占位")
    _ok("批303 MINI-05 首页连续打卡未知显示 —")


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


def test_mini02_demo_activity_hides_enrollment_and_ticket(client, db, demo_phone):
    """MINI-02：演示会话活动列表/详情不暴露真实报名/券码；普通家长不受影响。"""
    _clear_rate_limit()
    h = _h(client)
    act = _mk_activity(client, h, quota=2, fee=0, title="批303演示边界活动")
    child, mini = _mk_child(client, h, "13800009801", "批303演示孩")

    # 普通家长正常报名（免费 → enrolled，生成 ticket_code）
    r = client.post(
        f"/api/miniapp/activities/{act['id']}/enroll",
        json={"child_id": child["id"]},
        headers=mini,
    )
    assert r.status_code == 200, r.text
    enrollment = r.json()["enrollment"]
    assert enrollment["status"] == "enrolled"
    assert enrollment["ticket_code"]

    # 非演示会话：详情/列表仍能看到自己的报名与券码（不误伤）
    normal_detail = client.get(
        f"/api/miniapp/activities/{act['id']}",
        params={"child_id": child["id"]},
        headers=mini,
    )
    assert normal_detail.status_code == 200, normal_detail.text
    normal_me = normal_detail.json().get("my_enrollment")
    assert normal_me and normal_me["ticket_code"] == enrollment["ticket_code"]
    normal_list = client.get(
        "/api/miniapp/activities", params={"child_id": child["id"]}, headers=mini
    )
    assert normal_list.status_code == 200, normal_list.text
    normal_row = next(x for x in normal_list.json() if x["id"] == act["id"])
    assert normal_row["my_enrollment"]["ticket_code"] == enrollment["ticket_code"]

    # 演示会话（同一演示家庭）：列表与详情都不返回 my_enrollment / ticket_code
    _clear_rate_limit()
    demo_phone("13800009801")
    login = client.post("/api/miniapp/login/demo", json={})
    assert login.status_code == 200, login.text
    demo_h = {"Authorization": f"Bearer {login.json()['token']}"}

    demo_detail = client.get(
        f"/api/miniapp/activities/{act['id']}",
        params={"child_id": child["id"]},
        headers=demo_h,
    )
    assert demo_detail.status_code == 200, demo_detail.text
    assert demo_detail.json().get("my_enrollment") is None
    assert "ticket_code" not in demo_detail.text

    demo_list = client.get(
        "/api/miniapp/activities", params={"child_id": child["id"]}, headers=demo_h
    )
    assert demo_list.status_code == 200, demo_list.text
    demo_row = next(x for x in demo_list.json() if x["id"] == act["id"])
    assert demo_row.get("my_enrollment") is None
    assert "ticket_code" not in demo_list.text


if __name__ == "__main__":
    pytest.main([__file__])
