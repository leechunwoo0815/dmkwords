# backend/domain/admin/login_alert.py — 登录失败告警（Q9，2026-12-05）
"""专家 Q9 默认值（2026-12-05）：**告警不锁**。

| 动作 | 条件 | 级别 |
|---|---|---|
| 告警 | 同 IP 最近 10 分钟失败 ≥ 10 次 | warn |
| 升级 | 同 IP 30 分钟 ≥ 30 次 **或** 同用户名 30 分钟 ≥ 20 次 | critical |
| 锁定 | **本期不做**（弱口令暂不动的背景下，锁定会把爆破变成"合法用户被锁死"） | — |

为什么单独成模块：**判定只能有一份**——告警中心页面（只读展示）与定时推送任务都调 `evaluate()`；
各写一份就必然漂移（红线 51）。数据直接来自 B-03 已落库的 `login_failed` 审计
（`detail={"username","reason","ip"}`），**不新增表、不新增列**。

诚实边界：
- `LOGIN_ALERT_WEBHOOK` 没配 → 不推、返回 `webhook_not_configured`，页面如实写"未配置"，绝不假装通道可用；
- 推送失败（超时/非 2xx）**不写冷却标记**，下一轮会重试；
- 推送成功才写 `security.login_alert` 审计，并以此做 30 分钟冷却（不靠进程内变量，重启不丢）。
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from backend.common.system_models import AuditLog

#: 专家给定默认值（改这里 = 改口径；告警中心页与推送同源）
IP_WINDOW_MINUTES = 10
IP_WARN_COUNT = 10
LONG_WINDOW_MINUTES = 30
IP_CRITICAL_COUNT = 30
USER_CRITICAL_COUNT = 20
#: 两次推送的最小间隔（以 `security.login_alert` 审计为标记；重启不丢）
PUSH_COOLDOWN_MINUTES = 30
#: 单次评估最多取多少行（极端攻击下防止把整表读进内存）
MAX_ROWS = 5000

ACTION_LOGIN_ALERT = "security.login_alert"

LEVEL_OK = "ok"
LEVEL_WARN = "warn"
LEVEL_CRITICAL = "critical"


def _parse_detail(raw: str | None) -> dict:
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def evaluate(db: Session, now: datetime | None = None) -> dict:
    """统计窗口内的登录失败并定级（告警中心与推送任务共用）。"""
    now = now or datetime.now()
    floor = now - timedelta(minutes=LONG_WINDOW_MINUTES)
    rows = (
        db.query(AuditLog)
        .filter(
            AuditLog.is_deleted == 0,
            AuditLog.action == AuditLog.ACTION_LOGIN_FAILED,
            AuditLog.created_at >= floor,
            # 上界同样要卡：`now` 可被显式传入（测试/补算），不设上界会把"未来行"也算进来
            AuditLog.created_at <= now,
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(MAX_ROWS)
        .all()
    )

    ip_10: Counter[str] = Counter()
    ip_30: Counter[str] = Counter()
    user_30: Counter[str] = Counter()
    ip_window_floor = now - timedelta(minutes=IP_WINDOW_MINUTES)
    for row in rows:
        detail = _parse_detail(row.detail)
        ip = str(detail.get("ip") or "").strip()
        username = str(detail.get("username") or row.actor_name or "").strip()
        # IP 缺失（测试直连等）不计入 IP 维度——不能把"不知道来源"算成同一个攻击者
        if ip:
            ip_30[ip] += 1
            if row.created_at >= ip_window_floor:
                ip_10[ip] += 1
        if username:
            user_30[username] += 1

    escalated_ips = [
        {"ip": ip, "count": count} for ip, count in ip_30.items() if count >= IP_CRITICAL_COUNT
    ]
    escalated_users = [
        {"username": user, "count": count}
        for user, count in user_30.items()
        if count >= USER_CRITICAL_COUNT
    ]
    warned = any(count >= IP_WARN_COUNT for count in ip_10.values())

    if escalated_ips or escalated_users:
        level = LEVEL_CRITICAL
    elif warned:
        level = LEVEL_WARN
    else:
        level = LEVEL_OK

    return {
        "checked_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "level": level,
        "window_minutes": LONG_WINDOW_MINUTES,
        "ip_window_minutes": IP_WINDOW_MINUTES,
        "ip_threshold": IP_WARN_COUNT,
        "ip_critical_threshold": IP_CRITICAL_COUNT,
        "user_critical_threshold": USER_CRITICAL_COUNT,
        "top_ips": [{"ip": ip, "count": count} for ip, count in ip_10.most_common(5)],
        "escalated_ips": escalated_ips[:5],
        "escalated_users": escalated_users[:5],
        "total_30m": len(rows),
    }


def _message(info: dict) -> str:
    parts = ["【登录失败告警】"]
    if info["top_ips"]:
        top = "、".join(f"{x['ip']}({x['count']}次)" for x in info["top_ips"][:3])
        parts.append(
            f"近 {info['ip_window_minutes']} 分钟同 IP：{top}（阈值 {info['ip_threshold']}）。"
        )
    if info["escalated_ips"]:
        top = "、".join(f"{x['ip']}({x['count']}次)" for x in info["escalated_ips"][:3])
        parts.append(
            f"升级：近 {info['window_minutes']} 分钟同 IP {top}（阈值 {info['ip_critical_threshold']}）。"
        )
    if info["escalated_users"]:
        top = "、".join(f"{x['username']}({x['count']}次)" for x in info["escalated_users"][:3])
        parts.append(
            f"升级：近 {info['window_minutes']} 分钟同账号 {top}（阈值 {info['user_critical_threshold']}）。"
        )
    parts.append("本期不锁定账号；详见 管理端 → 运维告警。")
    return "".join(parts)


def _post_wecom(url: str, text: str) -> bool:
    """企业微信机器人文本消息（标准库实现，5 秒超时；不抛异常）。"""
    import urllib.request

    payload = json.dumps({"msgtype": "text", "text": {"content": text}}, ensure_ascii=False).encode(
        "utf-8"
    )
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310 — 只允许配置的 https URL
            body = resp.read().decode("utf-8", errors="replace")
            if not 200 <= resp.status < 300:
                return False
    except Exception:  # noqa: BLE001 — 告警失败不许影响任务/主流程
        return False
    # 企微成功：{"errcode":0,"errmsg":"ok"}；非 JSON/无 errcode 时只看 HTTP 状态
    try:
        data = json.loads(body)
    except ValueError:
        return True
    return int(data.get("errcode", 0)) == 0


def maybe_push(
    db: Session,
    *,
    sender=None,
    webhook: str | None = None,
    now: datetime | None = None,
) -> dict:
    """有阈值时推送一次（带 30 分钟冷却）。返回 evaluate() + pushed/reason。"""
    from backend.config import get_settings

    info = evaluate(db, now)
    now = now or datetime.now()
    base = {**info, "pushed": False}

    if info["level"] == LEVEL_OK:
        return {**base, "reason": "below_threshold"}

    url = webhook if webhook is not None else get_settings().LOGIN_ALERT_WEBHOOK
    if not url:
        return {**base, "reason": "webhook_not_configured"}

    last = (
        db.query(AuditLog)
        .filter(
            AuditLog.is_deleted == 0,
            AuditLog.action == ACTION_LOGIN_ALERT,
            AuditLog.created_at >= now - timedelta(minutes=PUSH_COOLDOWN_MINUTES),
        )
        .first()
    )
    if last is not None:
        return {**base, "reason": "cooldown"}

    sent = (sender or _post_wecom)(url, _message(info))
    if not sent:
        return {**base, "reason": "send_failed"}

    db.add(
        AuditLog(
            actor_id=0,
            actor_name="系统",
            action=ACTION_LOGIN_ALERT,
            target_type="security",
            target_id="login_failed",
            detail=json.dumps(
                {
                    "level": info["level"],
                    "top_ips": info["top_ips"],
                    "escalated_ips": info["escalated_ips"],
                    "escalated_users": info["escalated_users"],
                },
                ensure_ascii=False,
            ),
            reason="登录失败告警",
        )
    )
    db.commit()
    return {**base, "pushed": True, "reason": "sent"}


def run_alert_task(db: Session) -> int:
    """定时任务入口（Q9）：推送成功返回 1，否则 0（任务框架只看数值，不抛异常）。"""
    return 1 if maybe_push(db).get("pushed") else 0
