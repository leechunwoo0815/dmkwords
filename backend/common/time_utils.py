# backend/common/time_utils.py — 业务时间口径工具

from __future__ import annotations

import math
from datetime import datetime


def overdue_days(now: datetime, due_at: datetime) -> int:
    """逾期天数：未到期为 0；逾期即至少 1 天（不足 24h 向上取整）。

    为什么不能直接用 `(now - due_at).days`：刚逾期 1 小时会得到 0，催还文案
    “已逾期 0 天”与“逾期”自相矛盾（七维质检 P2）。全仓借款口径统一走这里。
    """
    if due_at >= now:
        return 0
    return max(1, math.ceil((now - due_at).total_seconds() / 86400))
