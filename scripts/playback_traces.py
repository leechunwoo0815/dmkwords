#!/usr/bin/env python3
"""播放诊断轨迹查询（批 325，只读；服务器/本地排障 CLI）。

用法：
  .venv/bin/python scripts/playback_traces.py --sessions --limit 20
  .venv/bin/python scripts/playback_traces.py --book-id 31
  .venv/bin/python scripts/playback_traces.py --session-id <id> --json
  .venv/bin/python scripts/playback_traces.py --child-id 7 --since-minutes 60

默认不带 `--session-id` 时，按过滤条件取**最近一个有数据的会话**并按时序打印；
`--sessions` 列最近会话摘要。事件输出含客户端时间戳、相邻事件间隔、tag 与明细 JSON。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from sqlalchemy import func  # noqa: E402

from backend.database import get_session  # noqa: E402
from backend.domain.reading.models import PlaybackTrace  # noqa: E402


def _fmt_client(ts_ms: int) -> str:
    try:
        dt = datetime.fromtimestamp(int(ts_ms) / 1000.0)
    except (ValueError, OSError, OverflowError):
        return str(ts_ms)
    return dt.strftime("%Y-%m-%d %H:%M:%S.") + f"{dt.microsecond // 1000:03d}"


def _fmt_dt(dt: datetime | None) -> str:
    if not dt:
        return "-"
    return dt.strftime("%Y-%m-%d %H:%M:%S.") + f"{dt.microsecond // 1000:03d}"


def _apply_filters(q, args):
    if args.book_id is not None:
        q = q.filter(PlaybackTrace.book_id == args.book_id)
    if args.child_id is not None:
        q = q.filter(PlaybackTrace.child_id == args.child_id)
    if args.parent_id is not None:
        q = q.filter(PlaybackTrace.parent_id == args.parent_id)
    if args.tag:
        q = q.filter(PlaybackTrace.tag == args.tag)
    if args.since_minutes:
        cutoff = datetime.now() - timedelta(minutes=args.since_minutes)
        q = q.filter(PlaybackTrace.received_at >= cutoff)
    return q


def _event_dict(row: PlaybackTrace) -> dict:
    try:
        detail = json.loads(row.detail)
    except (TypeError, ValueError):
        detail = row.detail
    return {
        "seq": row.seq,
        "client_ts": row.client_ts,
        "client_time": _fmt_client(row.client_ts),
        "received_at": _fmt_dt(row.received_at),
        "tag": row.tag,
        "detail": detail,
    }


def list_sessions(args) -> list[dict]:
    db = get_session()
    try:
        q = db.query(
            PlaybackTrace.session_id,
            func.max(PlaybackTrace.parent_id),
            func.max(PlaybackTrace.child_id),
            func.max(PlaybackTrace.book_id),
            func.max(PlaybackTrace.platform),
            func.count(PlaybackTrace.id),
            func.min(PlaybackTrace.client_ts),
            func.max(PlaybackTrace.client_ts),
            func.min(PlaybackTrace.received_at),
            func.max(PlaybackTrace.received_at),
        )
        q = q.filter(PlaybackTrace.is_deleted == 0)
        q = _apply_filters(q, args)
        limit = args.limit if args.limit is not None else 300
        rows = (
            q.group_by(PlaybackTrace.session_id)
            .order_by(func.max(PlaybackTrace.received_at).desc())
            .limit(limit)
            .all()
        )
    finally:
        db.close()
    return [
        {
            "session_id": r[0],
            "parent_id": r[1],
            "child_id": r[2],
            "book_id": r[3],
            "platform": r[4] or "",
            "count": r[5],
            "first_client_ts": r[6],
            "last_client_ts": r[7],
            "first_received_at": _fmt_dt(r[8]),
            "last_received_at": _fmt_dt(r[9]),
        }
        for r in rows
    ]


def load_events(args) -> tuple[str | None, list[PlaybackTrace]]:
    db = get_session()
    try:
        session_id = args.session_id
        if not session_id:
            q = db.query(PlaybackTrace.session_id).filter(PlaybackTrace.is_deleted == 0)
            q = _apply_filters(q, args)
            latest = q.order_by(PlaybackTrace.id.desc()).limit(1).first()
            session_id = latest[0] if latest else None
        if not session_id:
            return None, []
        q = db.query(PlaybackTrace).filter(
            PlaybackTrace.is_deleted == 0, PlaybackTrace.session_id == session_id
        )
        if args.tag:
            q = q.filter(PlaybackTrace.tag == args.tag)
        limit = args.limit if args.limit is not None else 5000
        rows = q.order_by(PlaybackTrace.client_ts.asc(), PlaybackTrace.seq.asc()).limit(limit).all()
        return session_id, rows
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="播放诊断轨迹查询（只读）")
    parser.add_argument("--sessions", action="store_true", help="列出最近会话摘要")
    parser.add_argument("--session-id", help="指定会话 ID")
    parser.add_argument("--book-id", type=int)
    parser.add_argument("--child-id", type=int)
    parser.add_argument("--parent-id", type=int)
    parser.add_argument("--tag", help="只取某个事件名")
    parser.add_argument("--since-minutes", type=int, help="只看最近 N 分钟接收的记录")
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="最多返回条数（--sessions 默认 300；指定会话事件默认 5000；上限 5000）",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()
    if args.limit is not None:
        args.limit = max(1, min(args.limit, 5000))

    if args.sessions:
        sessions = list_sessions(args)
        if args.json:
            print(json.dumps(sessions, ensure_ascii=False, indent=2))
            return 0
        if not sessions:
            print("（无播放诊断会话）")
            return 0
        for s in sessions:
            print(
                f"{s['session_id']}  platform={s['platform'] or '-'}  book={s['book_id']}  "
                f"child={s['child_id']}  count={s['count']}  "
                f"client={_fmt_client(s['first_client_ts'])}..{_fmt_client(s['last_client_ts'])}  "
                f"received={s['first_received_at']}..{s['last_received_at']}"
            )
        return 0

    session_id, rows = load_events(args)
    if not session_id or not rows:
        if args.json:
            print(json.dumps({"session_id": session_id, "events": []}, ensure_ascii=False))
        else:
            print("（未找到播放诊断记录；确认后端已部署批 325 接口/迁移，且小程序版本已上传）")
        return 0

    if args.json:
        out = {
            "session_id": session_id,
            "parent_id": rows[0].parent_id,
            "child_id": rows[0].child_id,
            "book_id": rows[0].book_id,
            "platform": rows[0].platform or "",
            "received_at": [_fmt_dt(rows[0].received_at), _fmt_dt(rows[-1].received_at)],
            "events": [_event_dict(r) for r in rows],
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    print(
        f"session={session_id}  platform={rows[0].platform or '-'}  "
        f"book={rows[0].book_id}  child={rows[0].child_id}  parent={rows[0].parent_id}  "
        f"events={len(rows)}  received={_fmt_dt(rows[0].received_at)}..{_fmt_dt(rows[-1].received_at)}"
    )
    prev_ts = None
    for r in rows:
        delta = "" if prev_ts is None else f"+{r.client_ts - prev_ts:>6}ms"
        try:
            detail = json.dumps(json.loads(r.detail), ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            detail = r.detail
        print(f"{_fmt_client(r.client_ts)} {delta:<10} seq={r.seq:<4} {r.tag:<24} {detail}")
        prev_ts = r.client_ts
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
