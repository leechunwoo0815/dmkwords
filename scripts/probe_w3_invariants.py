#!/usr/bin/env python
"""W3 资金/数据一致性不变量探针（第九轮审查·只读）。

**只跑 SELECT**：不写库、不改文件、不需要现场恢复。用于给"跨表不变量"这一轴
提供实测证据（第八轮与本轮此前都只有静态结论）。

批 289（X-20）：不变量 SQL 定义已下沉到 `backend/domain/admin/finance_invariants.py`，
本脚本与每日任务 `finance_invariant_check` 共用同一份定义（禁止两套 SQL 漂移）。

用法：`.venv/bin/python scripts/probe_w3_invariants.py`
退出码：0 = 全部不变量成立；1 = 有不变量被打破（打印反例行）。

每条不变量都给：名称 / 判据（为什么它必须恒成立）/ 反例数量。
**反例 ≠ 一定是缺陷**：先按"该不变量是否真的在当前口径下必须成立"复核，再定性。
"""

from __future__ import annotations

import sys

from sqlalchemy import text

from backend.database import engine
from backend.domain.admin.finance_invariants import INVARIANTS, evaluate_invariants


def main() -> int:
    broken = 0
    with engine.connect() as conn:
        results = evaluate_invariants(conn)
        for item in results:
            name, why, n = item["name"], item["why"], item["count"]
            mark = "✓" if n == 0 else "✗"
            print(f"{mark} {name}：反例 {n} 条")
            if n:
                broken += 1
                print(f"    判据：{why}")
                for sample in item["samples"]:
                    print(f"    反例：{sample}")
                if n > 5:
                    print(f"    …（共 {n} 条，仅列前 5）")
    print()
    if broken:
        print(
            f"INVARIANTS BROKEN：{broken}/{len(INVARIANTS)} 条不变量有反例（需逐条复核是否真为缺陷）"
        )
        return 1
    print(f"ALL INVARIANTS HOLD：{len(INVARIANTS)}/{len(INVARIANTS)} 条在**演示库当前数据**上成立")
    print(
        "注意：演示库体量小（35 书/11 孩子），成立 ≠ 生产体量下成立；本探针只证明「无现成反例」。"
    )
    return 0


#: 可证伪自检：每条不变量配一条"注入 SQL"，在**事务内**打破它并断言反例变红，随后回滚。
#: 为什么必须有（红线 182/171 族）：一条"永远返回 0 条反例"的查询既可能是不变量成立，
#: 也可能是**探针写错了**（本轮首次自检实测：把 BRW-1/BRW-2 的方向比反了 → 一度误判"探针是装饰"）。
#: 只有"注入后必变红、回滚后必回绿"才算探针可用。
FALSIFY_CASES: list[tuple[str, str]] = [
    # 2026-10-22 实测：6/6 命中
    (
        "DEP-2",
        "UPDATE deposits SET available_amount = available_amount + 1 WHERE is_deleted=0 LIMIT 1",
    ),
    (
        "BRW-2",
        "UPDATE book_copies SET status='available' WHERE is_deleted=0 AND status='borrowed' LIMIT 1",
    ),
    (
        "BRW-1",
        "UPDATE book_copies SET status='borrowed' WHERE is_deleted=0 AND status='available' LIMIT 1",
    ),
    (
        "RSV-1",
        "UPDATE book_copies SET status='available' WHERE is_deleted=0 AND status='reserved' LIMIT 1",
    ),
    ("VOC-1", "UPDATE vocabularies SET lookup_count=0 WHERE is_deleted=0 LIMIT 1"),
    (
        "QUO-2",
        """
        INSERT INTO reservations (child_id, book_id, copy_id, expires_at, status, create_time, update_time, is_deleted)
        SELECT child_id, book_id, copy_id, expires_at, 'active', NOW(), NOW(), 0
          FROM reservations WHERE is_deleted=0 AND status='active' LIMIT 1
        """,
    ),
]


def _count(conn, name: str) -> int:
    sql = next(s for n, _, s in INVARIANTS if n.startswith(name))
    return len(conn.execute(text(sql)).fetchall())


def self_check() -> int:
    """注入自检（事务内注入 + 回滚，不落库）：证明探针真的能抓到违规。"""
    failed: list[str] = []
    with engine.connect() as conn:
        for name, inject in FALSIFY_CASES:
            tr = conn.begin()
            try:
                # 2026-12-17 模拟审查：RSV-1/QUO-2 的注入依赖"存在活跃预约"，
                # 演示库预约被超时任务释放后自检会假失败（0→0）。在**本事务内**补
                # 一条临时活跃预约+reserved 副本（随 finally rollback 消失），让自检
                # 不再依赖演示数据当前是否有未过期预约。
                if name in ("RSV-1", "QUO-2"):
                    row = conn.execute(
                        text(
                            "SELECT c.id, c.book_id FROM book_copies c "
                            "WHERE c.is_deleted = 0 AND c.status = 'available' "
                            "AND NOT EXISTS (SELECT 1 FROM reservations r "
                            "WHERE r.copy_id = c.id AND r.is_deleted = 0 AND r.status = 'active') "
                            "LIMIT 1"
                        )
                    ).first()
                    child_id = conn.execute(
                        text("SELECT id FROM children WHERE is_deleted = 0 LIMIT 1")
                    ).scalar()
                    if row is not None and child_id is not None:
                        conn.execute(
                            text("UPDATE book_copies SET status = 'reserved' WHERE id = :cid"),
                            {"cid": int(row[0])},
                        )
                        conn.execute(
                            text(
                                "INSERT INTO reservations "
                                "(child_id, book_id, copy_id, expires_at, status, "
                                " create_time, update_time, is_deleted) "
                                "VALUES (:child_id, :book_id, :copy_id, "
                                " DATE_ADD(NOW(), INTERVAL 1 DAY), 'active', NOW(), NOW(), 0)"
                            ),
                            {
                                "child_id": int(child_id),
                                "book_id": int(row[1]),
                                "copy_id": int(row[0]),
                            },
                        )
                before = _count(conn, name)
                conn.execute(text(inject))
                after = _count(conn, name)
                hit = after > before
                print(f"{'✓' if hit else '✗'} 注入 {name}：反例 {before} → {after}")
                if not hit:
                    failed.append(name)
            finally:
                tr.rollback()
        residual = [n for n, _ in FALSIFY_CASES if _count(conn, n) != 0]
    print()
    if failed:
        print(f"FAIL：{len(failed)} 条注入后未变红（探针写错或数据前提不成立）：{failed}")
        return 1
    if residual:
        print(f"FAIL：回滚后仍有反例残留：{residual}（事务未回滚干净？）")
        return 1
    print(f"PASS：{len(FALSIFY_CASES)}/{len(FALSIFY_CASES)} 条注入均变红，且回滚后全部回到 0 ✓")
    return 0


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        sys.exit(self_check())
    sys.exit(main())
