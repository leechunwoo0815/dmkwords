#!/usr/bin/env python
# scripts/sync_book_difficulty.py — 存量书目难度标准化（批 254，默认 dry-run）
"""把旧书目统一为"蓝思有效 + AR 按对照表匹配"。

用法：
  python scripts/sync_book_difficulty.py           # 只看将改什么（不写库）
  python scripts/sync_book_difficulty.py --apply   # 写库 + 备份旧值到 backups/

规则见 `backend/domain/catalog/legacy_difficulty_sync.py`（与新建/编辑/导入同一套对照表）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.database import get_session  # noqa: E402
from backend.domain.catalog.legacy_difficulty_sync import (  # noqa: E402
    needs_sync,
    target_for,
)
from backend.domain.catalog.models import Book  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="存量书目难度标准化（默认 dry-run）")
    ap.add_argument("--apply", action="store_true", help="实际写库（默认只预演）")
    args = ap.parse_args()

    with get_session() as db:
        books = db.query(Book).filter(Book.is_deleted == 0).order_by(Book.id).all()
        planned = []
        for book in books:
            target = target_for(book)
            if needs_sync(book, target):
                planned.append((book, target))

        print(f"待同步 {len(planned)} / {len(books)} 本")
        for book, target in planned:
            print(
                f"#{book.id} {book.title}: "
                f"AR {book.ar_min}/{book.ar_max} → {target['ar_min']}/{target['ar_max']}；"
                f"ar_level {book.ar_level!r} → None；"
                f"蓝思 {book.lexile!r} → {target['lexile']}"
            )

        if not args.apply:
            print("dry-run：未写库。确认后加 --apply")
            return 0

        backup = []
        for book, target in planned:
            backup.append(
                {
                    "id": book.id,
                    "isbn": book.isbn,
                    "title": book.title,
                    "old": {key: getattr(book, key, None) for key in target},
                }
            )
            for key, value in target.items():
                setattr(book, key, value)
        db.commit()

        out_dir = ROOT / "backups"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"difficulty-sync-{datetime.now():%Y%m%d%H%M%S}.json"
        out.write_text(json.dumps(backup, ensure_ascii=False, indent=2, default=str), "utf-8")
        print(f"已写库 {len(planned)} 本；旧值备份：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
