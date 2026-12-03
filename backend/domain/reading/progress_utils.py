# backend/domain/reading/progress_utils.py — 阅读进度区间工具（从 service.py 抽出）
"""为什么单开：`reading/service.py` 触架构关 god-file 上限（>800 行，第六十九批）。

这里放的是**纯函数**：历史 intervals 清洗、区间并集合并、覆盖秒数、进度行原子插入。
口径不变（脏数据永不 500），调用方通过 `reading.service` 的 re-export 继续可用。
"""

from __future__ import annotations

import json

from sqlalchemy.orm import Session

from backend.domain.reading.models import ReadingProgress


def _clean_intervals(raw: object) -> list[list[int]]:
    """清洗历史 intervals：丢弃非法区间（非 [a,b]、含非数字、a>=b、负起点），
    保证 merge/coverage 对脏数据永不 500（E-20260830-12 防御）。"""
    if not isinstance(raw, list):
        return []
    cleaned: list[list[int]] = []
    for item in raw:
        if (
            isinstance(item, (list, tuple))
            and len(item) >= 2
            and isinstance(item[0], (int, float))
            and isinstance(item[1], (int, float))
        ):
            start, end = int(item[0]), int(item[1])
            if 0 <= start < end:
                cleaned.append([start, end])
    return cleaned


def normalize_intervals(intervals: object) -> list[list[int]]:
    """清洗 + 排序 + 合并（不追加新区间）。脏数据按空处理，永不抛异常。"""
    merged: list[list[int]] = []
    for start, end in sorted(_clean_intervals(intervals)):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def merge_intervals(intervals: object, new: list[int]) -> list[list[int]]:
    """合并区间并集（排序 + 线性合并）。intervals 为脏数据时清洗后合并，不抛异常。"""
    return normalize_intervals(_clean_intervals(intervals) + [list(new)])


def clip_intervals(intervals: object, total: int) -> list[list[int]]:
    """把区间裁到 [0, total] 并合并。

    2026-12-02（生产实测 225%）：书目音频换短后，旧的覆盖区间仍停在旧时长上
    （90s 覆盖 / 40s 时长），`coverage_seconds/total_seconds` 就会 >100。
    分母变小或变大都必须把分子裁回新时长，覆盖率才可能是 0–100 的真百分比。
    """
    total = int(total or 0)
    if total <= 0:
        return []
    clipped: list[list[int]] = []
    for start, end in _clean_intervals(intervals):
        s, e = max(0, start), min(total, end)
        if e > s:
            clipped.append([s, e])
    return normalize_intervals(clipped)


def rescale_to_total(progress: object, total: int) -> bool:
    """把进度行的分母改成 `total`，并把区间/覆盖秒数裁到新时长（返回是否发生变化）。

    调用方：`ReadingService.report_progress` 在书目时长变化时自愈。**必须同时裁分子**——
    只刷分母不裁区间，就是生产环境「已覆盖 225%」的形状。
    """
    total = int(total or 0)
    old_total = int(getattr(progress, "total_seconds", 0) or 0)
    try:
        raw = json.loads(getattr(progress, "intervals", None) or "[]")
    except (json.JSONDecodeError, TypeError):
        raw = []
    clipped = clip_intervals(raw, total)
    new_cov = coverage_of(clipped)
    changed = old_total != total or int(getattr(progress, "coverage_seconds", 0) or 0) != new_cov
    progress.total_seconds = total
    progress.coverage_seconds = new_cov
    progress.intervals = json.dumps(clipped)
    return changed


def coverage_of(intervals: list[list[int]]) -> int:
    return sum(e - s for s, e in intervals)


def ensure_progress_row(db: Session, *, child_id: int, book_id: int, total_seconds: int) -> None:
    """确保 (孩子, 书目) 有阅读进度行（PRD §5.2「借出时自动创建阅读记录」，第五十九批 G8）。

    由 circulation.borrow 调用（放在本域因为 `reading_progress` 的归属在这里）；
    原子插入 + `uq_reading_progress_child_book` 唯一索引兜底：并发借同书两册只留一行，
    既有行原样保留（空更新）。`total_seconds` 先按书目音频时长写，书后补音频时由
    `report_progress` 自愈刷新（见该函数内注释）。
    """
    from sqlalchemy.dialects.mysql import insert as mysql_insert

    db.execute(
        mysql_insert(ReadingProgress)
        .values(child_id=child_id, book_id=book_id, total_seconds=total_seconds, is_deleted=0)
        .on_duplicate_key_update(id=ReadingProgress.id)  # 空更新：保留既有行
    )
