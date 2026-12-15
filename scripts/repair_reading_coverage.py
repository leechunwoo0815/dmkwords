#!/usr/bin/env python
"""修复历史阅读进度的越界覆盖（覆盖率 >100% 的存量自愈）。

为什么需要（2026-12-02，生产实测 225%）：书目音频**换短**后，`report_progress` 只把分母
（`total_seconds`）刷成新时长，旧的覆盖区间仍停在旧时长上 ⇒ `coverage_seconds/total_seconds` >1，
小程序阅读页显示「已覆盖 225%」。代码侧已改为「刷分母同时裁区间」（`rescale_to_total`），
但存量行要等孩子**下次上报**才自愈；本脚本一次性把存量裁好。

判定与动作：对每行按当前 `total_seconds` 裁剪 `intervals`，重算 `coverage_seconds`。
不改 `finished`（历史完播是既成事实；若音频变长导致覆盖率下降，是否取消完播属于产品口径，另议）。

用法：
    python scripts/repair_reading_coverage.py           # dry-run：只打印将修复的行（不写库）
    python scripts/repair_reading_coverage.py --apply   # 真正写库
"""

from __future__ import annotations

import argparse
import json
import sys

from backend.database import SessionLocal
from backend.domain.reading.models import ReadingProgress
from backend.domain.reading.progress_utils import clip_intervals, coverage_of


def _bad_rows(db):
    out = []
    rows = db.query(ReadingProgress).filter(ReadingProgress.is_deleted == 0).all()
    for p in rows:
        total = int(p.total_seconds or 0)
        if total <= 0:
            continue
        try:
            raw = json.loads(p.intervals or "[]")
        except (json.JSONDecodeError, TypeError):
            raw = []
        clipped = clip_intervals(raw, total)
        if coverage_of(clipped) != int(p.coverage_seconds or 0) or clipped != raw:
            out.append((p, clipped))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="修复覆盖率 >100% 的阅读进度行")
    ap.add_argument("--apply", action="store_true", help="真正写库（默认 dry-run）")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        bad = _bad_rows(db)
        print(
            f"扫描完成：待修复 {len(bad)} 行{'（--apply 已生效）' if args.apply else '（dry-run，不写库）'}"
        )
        for p, clipped in bad:
            old_pct = round(p.coverage_seconds * 100 / p.total_seconds, 1) if p.total_seconds else 0
            new_cov = coverage_of(clipped)
            new_pct = round(new_cov * 100 / p.total_seconds, 1) if p.total_seconds else 0
            print(
                f"  id={p.id} child={p.child_id} book={p.book_id} "
                f"{p.coverage_seconds}/{p.total_seconds}s ({old_pct}%) → {new_cov}s ({new_pct}%)"
            )
            if args.apply:
                p.intervals = json.dumps(clipped)
                p.coverage_seconds = new_cov
        if args.apply and bad:
            db.commit()
            print(f"已提交：{len(bad)} 行")
        elif bad:
            print("未写库；确认无误后加 --apply 重跑。")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
