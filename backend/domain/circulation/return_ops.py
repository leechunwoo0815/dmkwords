# backend/domain/circulation/return_ops.py — 归还有效条件派生（X-23，批 288）
"""从 `service.py` 拆出的小纯函数（service 已贴 800 行红线）：已报损/遗失副本归还时按现状派生。"""

from __future__ import annotations

from backend.domain.catalog.models import BookCopy


def effective_return_condition(prev_copy_status: str, requested_condition: str) -> str:
    """`normal` 归还遇到已报损/遗失副本 → 保持原状态（不把副本洗回在馆）。"""
    if requested_condition == "normal":
        if prev_copy_status == BookCopy.STATUS_MAINTENANCE:
            return "maintenance"
        if prev_copy_status == BookCopy.STATUS_LOST:
            return "lost"
    return requested_condition
