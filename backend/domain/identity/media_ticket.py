# backend/domain/identity/media_ticket.py — 家长侧媒体短票（2026-12-09 批 262）
"""为什么单独一个模块：小程序 `<image>` / `InnerAudioContext` 带不了 Authorization 头，
原先只能把 **30 天家长 JWT** 拼进 URL。批 260 已给管理端做了 10 分钟媒体票据；
本模块把同一模式下沉到家长侧，避免业务域反向依赖 admin。

票据边界：
- `type=parent_media_ticket`，与 `type=parent` 登录态严格区分（当 Bearer 用会被 401）；
- 只用于媒体 query（音频/封面/观察图/周报图/阅读圈图/活动图），不能调业务接口；
- `gen` 绑定 `parents.token_generation`：退出登录/馆员踢下线即失效；
- 10 分钟 TTL；`demo` 声明随票传递，媒体端点的演示脱敏/404 判定与 token 同源。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy.orm import Session

from backend.common.exceptions import UnauthorizedError

PARENT_MEDIA_TICKET_TTL_SECONDS = 600


def _secret() -> str:
    from backend.config import get_settings

    return get_settings().SECRET_KEY


def issue_parent_media_ticket(parent, *, demo: bool = False) -> str:
    """签发 10 分钟家长媒体票据。"""
    payload = {
        "type": "parent_media_ticket",
        "sub": str(parent.id),
        "gen": int(getattr(parent, "token_generation", 0) or 0),
        "demo": bool(demo),
        "exp": datetime.now(UTC) + timedelta(seconds=PARENT_MEDIA_TICKET_TTL_SECONDS),
    }
    return jwt.encode(payload, _secret(), algorithm="HS256")


def verify_parent_media_ticket(db: Session, ticket: str):
    """校验票据 → Parent；失败抛 UnauthorizedError。"""
    from backend.domain.identity.demo_mask import mark_demo_session
    from backend.domain.identity.models import Parent

    if not ticket:
        raise UnauthorizedError("缺少媒体票据")
    try:
        payload = jwt.decode(ticket, _secret(), algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("媒体票据无效或已过期") from exc
    if payload.get("type") != "parent_media_ticket":
        raise UnauthorizedError("非家长媒体票据")
    try:
        parent_id = int(payload.get("sub"))
    except (TypeError, ValueError) as exc:
        raise UnauthorizedError("媒体票据无效") from exc
    parent = db.query(Parent).filter(Parent.id == parent_id, Parent.is_deleted == 0).first()
    if not parent:
        raise UnauthorizedError("账号不存在")
    if int(payload.get("gen", 0) or 0) != int(parent.token_generation or 0):
        raise UnauthorizedError("登录已失效，请重新登录")
    # 与 token 解析口同一口径：demo 票据在媒体端点也要按演示会话处理
    mark_demo_session(db, bool(payload.get("demo")))
    return parent


def parent_from_media_auth(db: Session, *, token: str = "", ticket: str = ""):
    """媒体端点统一鉴权：**ticket 优先、token 回退**（旧客户端兼容）。"""
    if ticket:
        return verify_parent_media_ticket(db, ticket)
    # 延迟 import：auth 在解析 token 时才需要，避免模块级循环
    from backend.domain.identity.auth import _parent_from_token

    return _parent_from_token(token, db)


def visitor_from_media_auth(db: Session, *, token: str = "", ticket: str = ""):
    """**公开图片**端点鉴权：家长/票据或访客 token；访客返回 `None`。

    只允许书目封面、活动封面/详情图等公开素材使用；音频、观察报告、周报、凭证等
    必须继续走 `parent_from_media_auth`（访客 token 因 type!=parent 被 401）。
    """
    if ticket:
        return verify_parent_media_ticket(db, ticket)
    if not token:
        raise UnauthorizedError("未登录")
    from backend.domain.identity.auth import _assert_guest_payload, _decode_any_token

    payload = _decode_any_token(token, "媒体凭证无效或已过期")
    if payload.get("type") == "guest":
        _assert_guest_payload(payload)
        return None
    from backend.domain.identity.auth import _parent_from_token

    return _parent_from_token(token, db)
