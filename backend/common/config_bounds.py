# backend/common/config_bounds.py — 业务配置值域（B-02，2026-12-05）
"""系统配置的**值域单一来源**：种子、服务端校验、迁移回填、接口响应都从这里取。

为什么需要它（外部审查 B-02）：配置值此前只做类型转换，`borrow_limit=0`、`deposit_amount=-5`
都能存进库并**立即生效**——一次手滑就能让全馆借不了书。值域是"最后一道物理闸"，
不依赖前端控件（前端只是提前提示，服务端才是判据）。

判定口径：
- **闭区间**：`min <= value <= max` 合法；
- 只对数值类型（`int` / `float`）设边界；bool / string 不在此表（不设边界 ≠ 无校验，类型校验仍在）；
- 每个数值配置键**必须**有边界（`tests/unit/test_config_bounds_20261205.py` 有不变式钉住）。

危险键（`DANGEROUS_CONFIG_KEYS`）：改动会立刻影响"能不能借书 / 收多少钱 / 谁能登录"的配置。
前端保存前弹二次确认；**判定只在这里**，前端从接口的 `dangerous` 字段读，不自己硬编码一份。
"""

from __future__ import annotations

#: key → (min, max)。None 表示该侧不设限（当前全部两侧都有值，保留表达能力）。
CONFIG_BOUNDS: dict[str, tuple[float | None, float | None]] = {
    # ---------- 借阅 ----------
    # 0 本 = 全馆不能借书；上限 100 本已远超单个孩子的物理借阅量
    "borrow_limit": (1, 100),
    "reservation_limit": (0, 20),
    # 借期 0 天 = 借出即逾期
    "borrow_days": (1, 365),
    "renew_limit": (0, 10),
    "renew_days": (0, 90),
    "reservation_hours": (1, 720),
    # AR 差值阈值：超过 5 个 AR 级别已无筛选意义
    "ar_warning_range": (0, 5),
    # ---------- 收费 ----------
    "first_activity_fee": (0, 100000),
    "observation_fee": (0, 1000000),
    "formal_fee": (0, 1000000),
    "observation_period_days": (1, 3650),
    "formal_period_days": (1, 3650),
    # 收取比例 0 = 二孩免费读一年；100 = 无折扣。语义是"收取比例"不是"折扣幅度"
    "second_child_discount_percent": (1, 100),
    # 押金 0 可以是合法运营决策（取消押金），故下界为 0，但属危险键需二次确认
    "deposit_amount": (0, 100000),
    # ---------- 测验与阅读 ----------
    "quiz_questions_per_book": (1, 50),
    "quiz_pass_percent": (1, 100),
    "quiz_max_attempts": (1, 20),
    "audio_finish_threshold_percent": (1, 100),
    # ---------- 积分 ----------
    # 0 词 = 除零；积分奖励 0 合法（关闭某一奖励）
    "words_per_point": (1, 100000),
    "quiz_pass_bonus": (0, 10000),
    "quiz_full_marks_bonus": (0, 10000),
    "checkin_7days_bonus": (0, 10000),
    "checkin_30days_bonus": (0, 10000),
    # ---------- 成长 ----------
    "level_up_books": (1, 10000),
    "progress_min_increment": (0, 1000000),
    # ---------- 阅读圈 ----------
    "circle_daily_post_limit": (0, 100),
    "circle_breakthrough_min_words": (1, 1000000),
    # ---------- 会员与转让 ----------
    "transfer_review_timeout_hours": (1, 8760),
    "activity_refund_cutoff_hours": (0, 720),
    "pending_payment_timeout_hours": (1, 720),
    "reservation_remind_hours": (0, 720),
    "pending_evaluation_remind_days": (1, 365),
    "first_activity_90d_remind_days": (1, 3650),
    "withdrawal_review_timeout_days": (1, 365),
    "refund_review_timeout_hours": (1, 8760),
    # ---------- 系统 ----------
    # 1 小时起，最长 365 天；改错会把所有后台会话提前踢下线
    "admin_token_expire_hours": (1, 8760),
    # ---------- 媒体 ----------
    "image_upload_max_mb": (1, 100),
    "image_upload_max_output_kb": (10, 20000),
    "audio_transcode_bitrate_kbps": (16, 320),
    "books_import_max_mb": (1, 100),
    "image_jpeg_quality": (1, 95),
    "image_generated_jpeg_quality": (1, 95),
    "image_cover_max_edge": (100, 10000),
    "image_activity_cover_max_edge": (100, 10000),
    "image_doc_max_edge": (100, 10000),
    "media_trash_min_age_minutes": (0, 10080),
    "media_trash_retain_days": (1, 3650),
    # ---------- 短信 ----------
    "sms_code_ttl_seconds": (30, 3600),
    "sms_send_interval_seconds": (10, 3600),
    "sms_daily_limit": (1, 100),
    "sms_ip_daily_limit": (1, 1000),
    # 未建档号每日上限：0 会堵死新家长首次登录（本端点就是登录兜底通道）
    "sms_daily_limit_unregistered": (1, 100),
    "sms_max_attempts": (1, 20),
}

#: 改动立即影响资金 / 借阅可用性 / 登录的配置键（前端保存前必须二次确认）
DANGEROUS_CONFIG_KEYS: frozenset[str] = frozenset(
    {
        "borrow_limit",  # 0 = 全馆不能借书
        "borrow_days",
        "deposit_amount",
        "formal_fee",
        "observation_fee",
        "first_activity_fee",
        "second_child_discount_percent",  # 0 = 二孩免费一年
        "quiz_pass_percent",
        "admin_token_expire_hours",  # 过短 = 后台会话被集体踢下线
        "allow_unpaid_offline_borrow",  # 安全开关：未入会也能借书
    }
)


def bounds_for(key: str) -> tuple[float | None, float | None] | None:
    """取某键的值域；非数值配置返回 None。"""
    return CONFIG_BOUNDS.get(key)


def is_dangerous(key: str) -> bool:
    return key in DANGEROUS_CONFIG_KEYS


def format_range(key: str) -> str:
    """给人看的范围文案：`1–100`；无边界返回空串。"""
    bound = CONFIG_BOUNDS.get(key)
    if not bound:
        return ""
    low, high = bound
    left = "" if low is None else _fmt(low)
    right = "" if high is None else _fmt(high)
    return f"{left}–{right}"


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)
