# tests/unit/test_b4_3_consent_20261129.py — 隐私政策同意留痕（FEAT-006 / B4-3）
"""问题：0.1.14 起登录页强制勾选隐私政策，但"勾了"只存在**客户端**
（`wx.setStorageSync('privacy_agreed')`）——换机/清缓存/重装即无痕迹。平台或监管问
"这位用户同意的是哪一版、何时、从哪来、有没有撤回"，我们拿不出证据。PIPL 要的是可追溯。

修法（第一百九十三批）：新增 `consent_records` 表 + `/api/miniapp/consent`；
版本号由服务端 `PRIVACY_POLICY_VERSION` 单一事实源下发（小程序不再各写一份 'v2'）；
**只记状态变化**（同版本同动作重复提交不刷行），撤回也是一等公民。

判据（去修复即红）：
  · 同版本重复 grant → 只有一行（日志不膨胀）；
  · 版本升级 → `needs_consent` 重新为真（老版本同意不算数）；
  · withdraw → 留痕且 `needs_consent` 为真；
  · 非法动作 → 422（不许静默丢事件）。
"""

from __future__ import annotations

import pytest

from backend.common.exceptions import ValidationError
from backend.config import get_settings
from backend.domain.identity import consent
from backend.domain.identity.models import ConsentRecord


def _parent_id(client, admin_headers, phone: str) -> int:
    p = client.post(
        "/api/admin/members/parents",
        json={"name": "同意留痕家长", "phone": phone},
        headers=admin_headers,
    )
    assert p.status_code == 200, p.text
    return p.json()["id"]


def test_same_version_grants_do_not_spam_rows(client, admin_headers, db):
    """同版本重复同意只留一行（否则每次登录刷一行，真正的"哪刻同意新版"更难查）。"""
    pid = _parent_id(client, admin_headers, "13800009701")
    first = consent.record(db, pid, action="grant", source="login")
    db.commit()
    again = consent.record(db, pid, action="grant", source="login")
    db.commit()

    assert first.id == again.id
    rows = db.query(ConsentRecord).filter(ConsentRecord.parent_id == pid).all()
    assert len(rows) == 1
    assert rows[0].policy_version == consent.policy_version()


def test_policy_version_bump_requires_consent_again(client, admin_headers, db, monkeypatch):
    """政策升版后，旧版本的同意不算数 —— 这是"版本化留痕"的意义。"""
    pid = _parent_id(client, admin_headers, "13800009702")
    consent.record(db, pid, action="grant", source="login")
    db.commit()
    assert consent.status(db, pid)["needs_consent"] is False

    monkeypatch.setattr(get_settings(), "PRIVACY_POLICY_VERSION", "v9")
    st = consent.status(db, pid)
    assert st["policy_version"] == "v9"
    assert st["needs_consent"] is True, "版本升级后仍报已同意 = 留痕失效"

    consent.record(db, pid, action="grant", source="upgrade")
    db.commit()
    rows = db.query(ConsentRecord).filter(ConsentRecord.parent_id == pid).all()
    assert {r.policy_version for r in rows} == {"v3", "v9"}, "升版必须新增一行，且旧版历史保留"
    assert consent.status(db, pid)["needs_consent"] is False


def test_withdraw_is_recorded_and_flips_status(client, admin_headers, db):
    """撤回权：留痕 + 状态翻转为"需要同意"（不阻断只读浏览，由小程序引导）。"""
    pid = _parent_id(client, admin_headers, "13800009703")
    consent.record(db, pid, action="grant", source="login")
    db.commit()
    consent.record(db, pid, action="withdraw", source="settings")
    db.commit()

    st = consent.status(db, pid)
    assert st["needs_consent"] is True
    assert st["latest"]["action"] == "withdraw"
    assert st["latest"]["source"] == "settings"


def test_invalid_action_and_source_are_rejected(client, admin_headers, db):
    pid = _parent_id(client, admin_headers, "13800009704")
    with pytest.raises(ValidationError):
        consent.record(db, pid, action="approve", source="login")
    with pytest.raises(ValidationError):
        consent.record(db, pid, action="grant", source="hacker")
    db.rollback()


def test_status_for_parent_without_any_record(client, admin_headers, db):
    """从未同意过的家长：needs_consent=True（服务端不假设已同意）。"""
    pid = _parent_id(client, admin_headers, "13800009705")
    st = consent.status(db, pid)
    assert st["granted"] is False and st["needs_consent"] is True
    assert st["latest"] is None
