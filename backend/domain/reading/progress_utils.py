# backend/domain/reading/progress_utils.py — 阅读进度区间工具（从 service.py 抽出）
"""为什么单开：`reading/service.py` 触架构关 god-file 上限（>800 行，第六十九批）。

这里放的是**纯函数**：历史 intervals 清洗、区间并集合并、覆盖秒数、进度行原子插入。
口径不变（脏数据永不 500），调用方通过 `reading.service` 的 re-export 继续可用。
"""

from __future__ import annotations

import json
from datetime import datetime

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
            try:
                start, end = int(item[0]), int(item[1])
            except (ValueError, TypeError, OverflowError):
                # JSON Infinity/NaN 等非有限数会在这里抛 OverflowError/ValueError——按损坏区间跳过
                continue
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


def recompute_progress_row(
    progress: object, total: int, threshold: int, *, now: datetime | None = None
) -> bool:
    """按新总时长重算一条进度行（A-P1-04/A-P1-06 统一口径）。

    - 分母/区间/覆盖：`rescale_to_total` 裁到新时长；
    - `last_position` 钳到 `[0, total]`；
    - `finished` 按阈值重判：未达阈值置 0 并清 `finished_at/reading_minutes`；
      达阈值则补 1（0→1 用当前 `now`，不继承残留旧 `finished_at`；已完播保留原
      `finished_at`，缺失则补 `now`），`reading_minutes=max(1,total//60)`；
    - total<=0（音频被清空）整行归零。
    返回是否有字段变化（幂等）。
    """
    total = int(total or 0)
    changed = rescale_to_total(progress, total)
    old_lp = int(getattr(progress, "last_position", 0) or 0)
    if old_lp > total:
        progress.last_position = total
        changed = True
    elif old_lp < 0:
        progress.last_position = 0
        changed = True

    if total <= 0:
        if getattr(progress, "finished", 0):
            progress.finished = 0
            changed = True
        # 批 298（专家复查）：finished=0 但残留旧 finished_at 同样必须清（原先只在 finished=1 内清）
        if getattr(progress, "finished_at", None) is not None:
            progress.finished_at = None
            changed = True
        if getattr(progress, "reading_minutes", 0):
            progress.reading_minutes = 0
            changed = True
        return changed

    cov = int(getattr(progress, "coverage_seconds", 0) or 0)
    meets = threshold > 0 and cov * 100 >= total * threshold
    if meets:
        was_finished = bool(getattr(progress, "finished", 0))
        if not was_finished:
            progress.finished = 1
            if hasattr(progress, "finished_at"):
                # 批 298：0→1 转完播必须用当前时刻，不继承残留旧 finished_at（防归属写到过去）
                progress.finished_at = now or datetime.now()
            changed = True
        elif hasattr(progress, "finished_at") and getattr(progress, "finished_at", None) is None:
            progress.finished_at = now or datetime.now()
            changed = True
        minutes = max(1, total // 60)
        if hasattr(progress, "reading_minutes") and int(progress.reading_minutes or 0) != minutes:
            progress.reading_minutes = minutes
            changed = True
    else:
        if getattr(progress, "finished", 0):
            progress.finished = 0
            changed = True
        if getattr(progress, "finished_at", None) is not None:
            progress.finished_at = None
            changed = True
        if getattr(progress, "reading_minutes", 0):
            progress.reading_minutes = 0
            changed = True
    return changed


def recompute_book_progress(
    db: Session, book_id: int, total: int | None, *, threshold: int | None = None
) -> int:
    """音频上传/复活清音频后，重算该书所有进度行（同事务，不 commit）。

    口径（甲方 2026-12-18 拍板）：以服务端转码产物时长为真源；重算并清零——
    换短/换长/清音频后 finished 与 reading_minutes 按新总时长重判，未达阈值则清零。
    返回受影响行数。
    """
    rows = (
        db.query(ReadingProgress)
        .filter(ReadingProgress.book_id == book_id, ReadingProgress.is_deleted == 0)
        .all()
    )
    if not rows:
        return 0
    total_int = int(total or 0)
    if threshold is None and total_int > 0:
        from backend.common.config_service import ConfigService

        threshold = int(ConfigService(db).get_value("audio_finish_threshold_percent"))
    threshold = int(threshold or 0)
    now = datetime.now()
    for row in rows:
        recompute_progress_row(row, total_int, threshold, now=now)
    db.flush()
    return len(rows)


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
