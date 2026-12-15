# backend/domain/identity/demo_mask.py — 演示账号 PII 脱敏唯一实现（R9，2026-11-30）
"""演示账号（demo）脱敏的**单一实现**：登录载荷 / 孩子列表 / growth 域各出口共用。

判定口径（与 B0-6 同源，以代码为准）：
  · 演示账号 = `.env` 的 `DEMO_LOGIN_PHONE` 指向的家长档案（`identity.auth.login_demo` 用它签 token）；
  · "本请求是演示会话" = 该请求的家长 token 带 `demo: true` 声明（`_parent_token(demo=True)` 签发）。
    token 解析处（`identity.auth._parent_and_payload_from_token`）把结论写进 `db.info["demo_session"]`，
    service 层出口用 `is_demo_session(db)` 读——**同一请求同一个 Session**，不必改任何 router。

为什么是会话属性而不是"查库比对手机号"：
  `DEMO_LOGIN_PHONE` 在灌了真实数据的库上指向的就是一个**真实会员家庭**；若按数据判定，这家人
  自己正常登录（短信/微信）也会被脱敏，而管理员看档案反而可能被误脱。演示态只属于"演示会话"。
  `Session.info` 是项目既有先例（`common/notifications.py` 的待发队列也挂在 session.info）。

硬约束：非演示会话一律原样返回——`name_if_demo` / `avatar_if_demo` 在不成立时**原值返回**，
不复制、不规范化（用例逐字段比对证明）。
"""

from __future__ import annotations

from typing import Any

#: Session.info 里的标记键（`_parent_and_payload_from_token` 写，service 层读）
DEMO_SESSION_KEY = "demo_session"


# ---------------- 会话判定 ----------------


def mark_demo_session(db: Any, demo: bool) -> None:
    """在 token 解析处标记"本请求是演示会话"。

    只写 Session 私有字典（不落库、不改 ORM 行）；`get_db` 每请求一个新 Session，
    所以标记天然随请求结束消失（定时任务/管理端会话不会被误标）。
    """
    info = getattr(db, "info", None)
    if info is None:  # 非 Session 对象（单测假对象）→ 明确忽略，别让脱敏把请求打成 500
        return
    info[DEMO_SESSION_KEY] = bool(demo)


def is_demo_session(db: Any) -> bool:
    """本请求是否为演示会话（token 带 `demo:true`）。默认 False（fail-open 到"不脱敏"）。"""
    info = getattr(db, "info", None) or {}
    return bool(info.get(DEMO_SESSION_KEY, False))


# ---------------- 演示会话可读范围（P0-02，2026-12-09 专家审计） ----------------
#
# 演示账号由 `DEMO_LOGIN_PHONE` 指向**真实会员家庭**（音频门禁需要有效会员），
# 只读只挡住了写，没挡住"读真实订单/退款/押金/通知/观察报告/个人记录"。
# 口径：浏览类（书城/音频/阅读圈/活动/配置）与**已按 R9 脱敏**的成长/周报放行；
# 资金、通知、观察报告（含原图）、个人记录一律 403 `demo_scope`。
# **新增个人数据 GET 必须登记到本元组**——判定只在 `get_current_parent_ctx` 一处，
# 不逐端点抄；token 直连的观察报告图另行显式 404。
#
# 为什么成长档案/周报不在这里：R9（2026-11-30）已把 `child_name` 等出口按会话脱敏，
# 周报图也走 `report_data` 的脱敏值（`test_demo_report_image_renders_with_masked_name`）——
# 再 403 等于把已闭环的演示功能误伤。

DEMO_READ_BLOCKED_PREFIXES = (
    "/api/miniapp/orders",
    "/api/miniapp/notifications",
    "/api/miniapp/refund-preview",
    "/api/miniapp/refund-requests",
    "/api/miniapp/withdrawals",
    "/api/miniapp/transfers",
    "/api/miniapp/deposits",
    "/api/miniapp/enrollments",
    "/api/miniapp/observation-reports",
    "/api/miniapp/observation-images",
    "/api/miniapp/quiz",
    "/api/miniapp/checkins",
    "/api/miniapp/reservations",
    "/api/miniapp/vocabulary",
    "/api/miniapp/favorites",
    "/api/miniapp/borrows",
    "/api/miniapp/continue-listening",
    "/api/miniapp/reading-records",
    "/api/miniapp/circle/my-cards",
)

#: 前缀规则会误伤的纯规则/浏览路径（放行优先；词义查询本身是只读功能，
#: 演示/未同意时服务端已保证不写生词本）
DEMO_READ_ALLOWED_PATHS = frozenset(
    {
        "/api/miniapp/transfers/conditions",
        "/api/miniapp/vocabulary/lookup",
    }
)


def demo_read_blocked(path: str) -> bool:
    """演示会话读取该路径是否应拒绝（只对 GET/HEAD/OPTIONS 调用）。"""
    if path in DEMO_READ_ALLOWED_PATHS:
        return False
    # 书详情本身是公共数据，但"我的收听进度"是个人数据
    if path.startswith("/api/miniapp/books/") and path.endswith("/progress"):
        return True
    return path.startswith(DEMO_READ_BLOCKED_PREFIXES)


# ---------------- 纯脱敏函数（唯一实现；login / children / growth 共用） ----------------


def mask_name(value: str | None) -> str:
    """姓名脱敏：留首字，其余按长度补星号（`李小明` → `李**`；空值保持空）。

    长度保持 ⇒ **幂等**：已脱敏串再脱一次结果不变（`李**` → `李**`）。
    """
    text = (value or "").strip()
    if not text:
        return ""
    return text[0] + "*" * max(1, len(text) - 1)


def mask_name_optional(value: str | None) -> str | None:
    """可空姓名（英文名等）：空 → None（与库内 NULL 语义一致，不把 None 变成空串）。"""
    return mask_name(value) or None


def mask_phone(value: str | None) -> str:
    """手机号脱敏：`13900004444` → `139****4444`（留前 3 后 4，中间定长星号）。

    ≤7 位整串打星（长度保持，幂等）。
    """
    text = (value or "").strip()
    if len(text) <= 7:
        return "*" * len(text)
    return f"{text[:3]}****{text[-4:]}"


def mask_member_code(value: str | None) -> str | None:
    """会员码打码：留前 2 位（演示态只读，真实会员码不该出现在审核员屏幕上）。"""
    text = (value or "").strip()
    if not text:
        return None
    return f"{text[:2]}{'*' * max(4, len(text) - 2)}"


# ---------------- service 层出口用的"按会话脱敏"包装 ----------------


def name_if_demo(db: Any, value: str | None) -> str | None:
    """姓名/英文名：演示会话 → 留首字；否则**原值**（None 仍是 None）。"""
    if not is_demo_session(db):
        return value
    return mask_name_optional(value)


def phone_if_demo(db: Any, value: str | None) -> str | None:
    """手机号：演示会话 → `1xx****xxxx`；否则**原值**。"""
    if not is_demo_session(db):
        return value
    return mask_phone(value)


def member_code_if_demo(db: Any, value: str | None) -> str | None:
    """会员码：演示会话 → 打码；否则**原值**。"""
    if not is_demo_session(db):
        return value
    return mask_member_code(value)


def avatar_if_demo(db: Any, value: Any) -> Any:
    """头像：演示会话 → None（不下发）；否则**原值**。"""
    if not is_demo_session(db):
        return value
    return None
