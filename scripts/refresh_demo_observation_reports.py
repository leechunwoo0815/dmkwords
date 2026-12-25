#!/usr/bin/env python
"""批 316：刷新演示评估报告图片品牌（DmkWords → DMK Reading）。

只处理 `scripts/seed_wm11_demo.py` 种子生成的 3 期演示评估报告（按 remark 精确匹配），
不会覆盖管理员手传的评估报告。内容寻址幂等；新品牌图片落盘后更新引用并清理旧图。
用法：`python -m scripts.refresh_demo_observation_reports`
"""

from __future__ import annotations

import sys

from backend.database import SessionLocal
from scripts.seed_wm11_demo import _ensure_demo_observation_reports


def main() -> int:
    db = SessionLocal()
    try:
        _ensure_demo_observation_reports(db)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
