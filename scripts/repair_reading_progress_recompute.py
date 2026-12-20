#!/usr/bin/env python
"""存量脏阅读进度行一次性盘点 + 可回滚重算（批 297 / A-P1-04/A-P1-06 存量收口）。

背景：批 296 已在上传音频/同 ISBN 复活/恢复缺音频事务内重算 `reading_progress`，
读路径也按当前书目有效时长归一；但历史换音频/登记时长≠实际留下的存量 DB 行
（`finished`/`finished_at`/`reading_minutes`/`coverage_seconds`/`total_seconds`）
仍停留在旧口径，Quiz 解锁等直接读列。本脚本按甲方 2026-12-20 拍板口径一次性重算：

- 目标总时长 = 当前书目的有效时长（`audio_path` 存在且 `audio_duration_seconds > 0`
  取该值，否则 0）；只扫未删除书目（`Book.is_deleted == 0`）下的活跃进度行；
- 用 `recompute_progress_row` 同口径：裁区间/重算覆盖、钳 `last_position`、
  按 `audio_finish_threshold_percent` 重判 `finished`（未达阈值清 `finished_at`/
  `reading_minutes`；达标补一/保留并重算 `reading_minutes=max(1,total//60)`）；
- 默认 **dry-run**（只打印差异，不写库）；`--apply` 先把所有将变更行的原始字段
  快照写入 `backups/reading-progress-recompute-<ts>.json`，再单事务写回；
- `--rollback <backup.json>` 按快照逐行恢复（缺行即中止，整批事务回滚）。

用法：
    python scripts/repair_reading_progress_recompute.py                # dry-run
    python scripts/repair_reading_progress_recompute.py --apply        # 应用并落备份
    python scripts/repair_reading_progress_recompute.py --rollback backups/xxx.json

红线：生产执行须先获甲方明确指令；脚本默认 dry-run，不会自动动库。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

# 项目根目录加入 sys.path（脚本可独立于 pytest 直接跑）
PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from backend.common.config_service import ConfigService  # noqa: E402
from backend.database import SessionLocal  # noqa: E402
from backend.domain.catalog.models import Book  # noqa: E402
from backend.domain.reading.models import ReadingProgress  # noqa: E402
from backend.domain.reading.progress_utils import recompute_progress_row  # noqa: E402

DEFAULT_BACKUP_DIR = PROJECT_DIR / "backups"
ROW_FIELDS = (
    "intervals",
    "coverage_seconds",
    "total_seconds",
    "finished",
    "finished_at",
    "last_position",
    "reading_minutes",
)


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    return None if value is None else str(value)


def snapshot_row(row: ReadingProgress) -> dict[str, Any]:
    """原始字段快照（JSON 可序列化；finished_at 用 ISO 字符串）。"""
    return {
        "id": int(row.id),
        "child_id": int(row.child_id),
        "book_id": int(row.book_id),
        "intervals": row.intervals,
        "coverage_seconds": int(row.coverage_seconds or 0),
        "total_seconds": int(row.total_seconds or 0),
        "finished": int(row.finished or 0),
        "finished_at": _iso(row.finished_at),
        "last_position": int(row.last_position or 0),
        "reading_minutes": int(row.reading_minutes or 0),
    }


def _parse_dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return datetime.fromisoformat(text)


def _recomputed(
    snapshot: dict[str, Any], total: int, threshold: int, now: datetime
) -> dict[str, Any]:
    """对快照纯函数重算（不碰 ORM 行），返回新快照。"""
    tmp = SimpleNamespace(
        intervals=snapshot["intervals"],
        coverage_seconds=int(snapshot["coverage_seconds"] or 0),
        total_seconds=int(snapshot["total_seconds"] or 0),
        finished=int(snapshot["finished"] or 0),
        finished_at=_parse_dt(snapshot["finished_at"]),
        last_position=int(snapshot["last_position"] or 0),
        reading_minutes=int(snapshot["reading_minutes"] or 0),
    )
    recompute_progress_row(tmp, total, threshold, now=now)
    return {
        # 仅 JSON 空白差异（`[[0,90]]` vs `[[0, 90]]`）不算脏行，保留原字符串避免无意义全表重写
        "intervals": (
            snapshot.get("intervals")
            if _same_intervals(snapshot.get("intervals"), tmp.intervals)
            else tmp.intervals
        ),
        "coverage_seconds": int(tmp.coverage_seconds or 0),
        "total_seconds": int(tmp.total_seconds or 0),
        "finished": int(tmp.finished or 0),
        "finished_at": _iso(tmp.finished_at),
        "last_position": int(tmp.last_position or 0),
        "reading_minutes": int(tmp.reading_minutes or 0),
    }


def _same_intervals(left: Any, right: Any) -> bool:
    try:
        return json.loads(left or "[]") == json.loads(right or "[]")
    except (json.JSONDecodeError, TypeError):
        return left == right


def _changed_fields(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return [field for field in ROW_FIELDS if before.get(field) != after.get(field)]


def effective_total_for_book(book: Book | None) -> int:
    if book is None or book.is_deleted:
        return 0
    if book.audio_path and book.audio_duration_seconds:
        return int(book.audio_duration_seconds)
    return 0


def collect_plan(
    db,
    *,
    book_id: int | None = None,
    limit: int | None = None,
    threshold: int | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """扫描活跃进度行，返回需变更清单（before/after/changed_fields）。"""
    if threshold is None:
        threshold = int(ConfigService(db).get_value("audio_finish_threshold_percent"))
    stamp = now or datetime.now()
    q = (
        db.query(ReadingProgress)
        .filter(ReadingProgress.is_deleted == 0)
        .order_by(ReadingProgress.id.asc())
    )
    if book_id is not None:
        q = q.filter(ReadingProgress.book_id == book_id)
    rows = q.all()
    if limit is not None and limit >= 0:
        rows = rows[:limit]

    book_ids = {int(r.book_id) for r in rows}
    books = (
        {int(b.id): b for b in db.query(Book).filter(Book.id.in_(book_ids)).all()}
        if book_ids
        else {}
    )

    plan: list[dict[str, Any]] = []
    for row in rows:
        book = books.get(int(row.book_id))
        if book is None or book.is_deleted:
            continue  # 已删/不存在的书目不动（保守，避免影响历史证据）
        total = effective_total_for_book(book)
        before = snapshot_row(row)
        after = _recomputed(before, total, int(threshold), stamp)
        changed = _changed_fields(before, after)
        if changed:
            plan.append(
                {
                    "id": int(row.id),
                    "child_id": int(row.child_id),
                    "book_id": int(row.book_id),
                    "before": before,
                    "after": after,
                    "changed_fields": changed,
                }
            )
    return plan


def write_backup(plan: list[dict[str, Any]], path: Path, *, threshold: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "created_at": datetime.now().isoformat(sep=" ", timespec="seconds"),
        "table": "reading_progress",
        "threshold": int(threshold),
        "row_count": len(plan),
        "rows": [{"id": item["id"], **item["before"]} for item in plan],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def apply_plan(db, plan: list[dict[str, Any]], backup_path: Path, *, threshold: int) -> int:
    """写备份 → 单事务应用计划；返回更新行数。调用方负责 commit。"""
    write_backup(plan, backup_path, threshold=threshold)
    changed = 0
    for item in plan:
        row = (
            db.query(ReadingProgress)
            .filter(ReadingProgress.id == item["id"])
            .with_for_update()
            .first()
        )
        if row is None:
            raise RuntimeError(f"进度行 id={item['id']} 不存在，已中止（备份保留在 {backup_path}）")
        after = item["after"]
        row.intervals = after["intervals"]
        row.coverage_seconds = after["coverage_seconds"]
        row.total_seconds = after["total_seconds"]
        row.finished = after["finished"]
        row.finished_at = _parse_dt(after["finished_at"])
        row.last_position = after["last_position"]
        row.reading_minutes = after["reading_minutes"]
        changed += 1
    return changed


def rollback_from_backup(db, backup_path: Path) -> int:
    """按备份原值恢复；缺行/格式错误即抛 RuntimeError（调用方回滚整批）。"""
    try:
        payload = json.loads(backup_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"备份文件无法读取/解析：{backup_path}: {exc}") from exc
    if payload.get("table") != "reading_progress" or not isinstance(payload.get("rows"), list):
        raise RuntimeError("备份文件格式不符合 reading_progress 快照")
    restored = 0
    for item in payload["rows"]:
        row = (
            db.query(ReadingProgress)
            .filter(ReadingProgress.id == int(item["id"]))
            .with_for_update()
            .first()
        )
        if row is None:
            raise RuntimeError(f"备份中的进度行 id={item['id']} 不存在，已中止恢复")
        row.intervals = item["intervals"]
        row.coverage_seconds = int(item["coverage_seconds"] or 0)
        row.total_seconds = int(item["total_seconds"] or 0)
        row.finished = int(item["finished"] or 0)
        row.finished_at = _parse_dt(item["finished_at"])
        row.last_position = int(item["last_position"] or 0)
        row.reading_minutes = int(item["reading_minutes"] or 0)
        restored += 1
    return restored


def _print_plan(plan: list[dict[str, Any]]) -> None:
    print(f"扫描完成：待重算 {len(plan)} 行")
    for item in plan:
        before, after = item["before"], item["after"]
        bits = ", ".join(
            f"{field}: {before.get(field)!r}→{after.get(field)!r}"
            for field in item["changed_fields"]
        )
        print(f"  id={item['id']} child={item['child_id']} book={item['book_id']} [{bits}]")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="存量阅读进度行按当前音频时长重算（默认 dry-run）")
    ap.add_argument("--apply", action="store_true", help="真正写库（先自动落备份）")
    ap.add_argument("--book-id", type=int, default=None, help="只处理指定书目")
    ap.add_argument("--limit", type=int, default=None, help="最多扫描 N 行（盘点抽样）")
    ap.add_argument(
        "--backup",
        type=str,
        default="",
        help="备份文件路径（默认 backups/reading-progress-recompute-<timestamp>.json）",
    )
    ap.add_argument("--rollback", type=str, default="", help="按备份文件恢复原值")
    args = ap.parse_args(argv)

    db = SessionLocal()
    try:
        if args.rollback:
            restored = rollback_from_backup(db, Path(args.rollback))
            db.commit()
            print(f"回滚完成：恢复 {restored} 行（来源 {args.rollback}）")
            return 0

        threshold = int(ConfigService(db).get_value("audio_finish_threshold_percent"))
        plan = collect_plan(
            db,
            book_id=args.book_id,
            limit=args.limit,
            threshold=threshold,
        )
        _print_plan(plan)
        if not plan:
            print("无待重算行，未写库。")
            return 0
        if not args.apply:
            print("dry-run（不写库）；确认无误后加 --apply 重跑（会先写备份）。")
            return 0
        backup_path = (
            Path(args.backup)
            if args.backup
            else DEFAULT_BACKUP_DIR
            / f"reading-progress-recompute-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        )
        changed = apply_plan(db, plan, backup_path, threshold=threshold)
        db.commit()
        print(f"已应用：重算 {changed} 行；备份 {backup_path}")
        print(
            f"回滚命令：python scripts/repair_reading_progress_recompute.py --rollback {backup_path}"
        )
        return 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
