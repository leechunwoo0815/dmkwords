# backend/tasks/schedule_text.py — 任务执行周期的可读文案（批 286 从 registry 抽出，控制 800 行上限）

from __future__ import annotations

from typing import Any


def _schedule_text(spec: Any) -> str:
    """看板"执行周期"列的可读文案（cron 优先，否则按 interval 折算）。"""
    if spec.cron_expr:
        fields = spec.cron_expr.split()
        if len(fields) == 5:
            return f"每天 {int(fields[1]):02d}:{int(fields[0]):02d}"
        return spec.cron_expr
    return format_interval(spec.interval_seconds)


def format_interval(seconds: int) -> str:
    if seconds >= 86400:
        return "每天"
    if seconds >= 3600:
        return f"每 {seconds / 3600:g} 小时"
    return f"每 {seconds / 60:g} 分钟"
