# tests/unit/test_wechat_subscribe_stats_20261205.py — B-21：订阅模板配置化 + 通道成绩单
"""外部审查 B-21（P1）：订阅消息模板 ID 写在 `config.py` 类属性里（换模板要改代码发版），
授权率/送达率没有看板——通道一直关着，界面上也看不出"关着"还是"开了但没人送达"。

本文件钉住四条口径：
1. 模板 ID **`.env` 优先、代码常量兜底**（老部署没配 env 不会一夜全变"模板未配置"）；
2. 成绩单按真实 `wechat_status` 计数，**43101（用户未订阅）单列**——它不是发送故障；
3. 通道开关如实反映（`WECHAT_SUBSCRIBE_ENABLED=false` → `enabled=false`），不假装可用；
4. 模板配置进度 `templates_configured/templates_total` 作为"该去微信后台填 ID 了"的提示。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.common.notification_models import Notification
from backend.database import get_session
from backend.integrations.wechat import subscribe as sub

_SEQ = 0


def _notif(parent_id: int, status: str, error: str = "", days_ago: int = 0) -> None:
    """插一条通知；`dedup_key` 必须唯一（表上有 (parent_id, scene, ref_type, ref_id, dedup_key) 唯一索引）。"""
    global _SEQ
    _SEQ += 1
    with get_session() as db:
        db.add(
            Notification(
                parent_id=parent_id,
                scene="borrow.due_remind",
                category="借阅",
                title="还书提醒",
                content="",
                dedup_key=f"t{_SEQ}",
                wechat_status=status,
                wechat_error=error,
                create_time=datetime.now() - timedelta(days=days_ago),
            )
        )
        db.commit()


def _parent() -> int:
    from backend.domain.identity.models import Parent

    with get_session() as db:
        row = db.query(Parent).first()
        if row is None:
            row = Parent(name="通知家长", phone="13981039501")
            db.add(row)
            db.commit()
        return row.id


def test_template_env_beats_class_attr(monkeypatch):
    from backend.config import get_settings

    monkeypatch.setattr(sub.SubscribeTemplate, "RETURN_REMIND", "tmpl-const", raising=False)
    assert sub.template_id("RETURN_REMIND") == "tmpl-const", "没配 env 时用常量兜底"

    monkeypatch.setattr(get_settings(), "WECHAT_TPL_RETURN_REMIND", "tmpl-env")
    assert sub.template_id("RETURN_REMIND") == "tmpl-env", ".env 优先级更高"
    assert sub.template_id("") == "", "空属性名返回空串（未映射场景）"


def test_stats_counts_each_status_and_separates_43101(
    client: TestClient, admin_headers: dict, monkeypatch
):
    pid = _parent()
    _notif(pid, Notification.WECHAT_SENT)
    _notif(pid, Notification.WECHAT_SENT)
    _notif(pid, Notification.WECHAT_SKIPPED, "用户未订阅/已拒收（43101）")
    # 用 **真实 precheck 输出** 造这一条（自检教训：手写字面串会让"标记被属性名切断"的 bug 漏网）。
    # 补丁打在**模块属性**上：precheck 在函数体内 `from backend.config import get_settings`，
    # 而 conftest 每个用例会清 settings 缓存（打实例属性会被新实例覆盖 → 仍是"通道未启用"）。
    from backend.integrations.wechat import subscribe as sub

    monkeypatch.setattr(
        "backend.config.get_settings",
        lambda: SimpleNamespace(WECHAT_SUBSCRIBE_ENABLED=True),
    )
    missing_ok, missing_reason, missing_status = sub.precheck_subscribe(
        "openid-x", "borrow.due_remind"
    )
    assert missing_ok is False and missing_status == "skipped"
    _notif(pid, missing_status, missing_reason)
    _notif(pid, Notification.WECHAT_FAILED, "access_token 失效")
    _notif(pid, Notification.WECHAT_QUEUED)
    # 窗口外（8 天前的发送不该进"近 7 天"）
    _notif(pid, Notification.WECHAT_SENT, days_ago=8)

    r = client.get("/api/admin/notifications/wechat-stats", headers=admin_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["days"] == 7
    assert body["sent"] == 2, "窗口外的发送不计入"
    assert body["skipped"] == 2
    assert body["failed"] == 1
    assert body["queued"] == 1
    assert body["unauthorized"] == 1, "43101 单独计数"
    assert body["unauthorized_ratio"] == 50.0, "1/2 跳过是未订阅"
    assert body["template_missing"] == 1, (
        f"缺模板与未订阅必须分开；且必须能匹配 precheck 真实文案（实得 reason={missing_reason!r}）"
    )


def test_enabled_flag_is_honest(client: TestClient, admin_headers: dict, monkeypatch):
    from backend.config import get_settings

    monkeypatch.setattr(get_settings(), "WECHAT_SUBSCRIBE_ENABLED", False)
    body = client.get("/api/admin/notifications/wechat-stats", headers=admin_headers).json()
    assert body["enabled"] is False, "通道关着就必须说关着"

    monkeypatch.setattr(get_settings(), "WECHAT_SUBSCRIBE_ENABLED", True)
    body = client.get("/api/admin/notifications/wechat-stats", headers=admin_headers).json()
    assert body["enabled"] is True


def test_template_progress_counts_configured(client: TestClient, admin_headers: dict, monkeypatch):
    from backend.config import get_settings

    for attr in set(sub._SCENE_TEMPLATE_RULES.values()):
        monkeypatch.setattr(get_settings(), f"WECHAT_TPL_{attr}", "", raising=False)
    body = client.get("/api/admin/notifications/wechat-stats", headers=admin_headers).json()
    assert body["templates_configured"] == 0, "全空 = 0/6（运营还没去微信后台申请）"
    assert body["templates_total"] == len(set(sub._SCENE_TEMPLATE_RULES.values()))

    monkeypatch.setattr(get_settings(), "WECHAT_TPL_RETURN_REMIND", "tmpl-x", raising=False)
    body = client.get("/api/admin/notifications/wechat-stats", headers=admin_headers).json()
    assert body["templates_configured"] == 1
