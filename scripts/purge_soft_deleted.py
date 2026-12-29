#!/usr/bin/env python3
"""
DmkWords 软删除数据物理清理脚本（第十轮 W3-01 重写，2026-10-24）

用法: python scripts/purge_soft_deleted.py [--dry-run] [--table children]
依赖: 项目 .env 配置（DSN 走 `get_settings().database_url`，与 alembic/env.py 同源）
约束:
  - 默认 --dry-run，仅输出将清理的记录数
  - 生产环境需手动指定 --no-dry-run
  - 实际清理前自动备份待删数据到 backups/purge_YYYYMMDD/
  - 父表删除前校验下游**活跃**引用（防孤儿行）

**为什么重写（第十轮审查 W3-01，P2）**：旧版三处不可执行/不符实——
  ① `create_engine(settings.DATABASE_URL)`：`Settings` **根本没有** `DATABASE_URL` 这个属性
     （全仓仅此一处这么写）→ 连库之前就 `AttributeError`，一行 SQL 都发不出去；
  ② `PURGE_POLICY` 11 个表名是**历史 schema**（`child` / `order` / `reading_session` /
     `voice_recording` / `system_message` …），与当前 42 张真实表 **0/11 命中**；
  ③ `REFERENCE_CHECK` 的子表名同样全是历史名，且查询失败被 `except Exception: pass`
     **静默吞掉** → 引用守卫形同不存在（假阴性）。
现在的口径：策略表名 = 真实表名；引用清单在启动时对 `information_schema` **逐项校验**，
任一表/列不存在即报错退出（不再静默跳过）；校验结果也被单测钉死（改坏→红）。

**2026-12-14 批 282（七维 P1-8，甲方 B 口径）**：旧策略 9 张表里 7 张永不命中
（全仓没有 `is_deleted=1` 写入路径），保留期只存在于脚本文本。现保留四张**临时数据**表：
`notifications`（已读/已删 180 天）、`admin_notifications`（已处理/已删 180 天）、
`sms_codes`（1 天）、`playback_traces`（批 325 播放诊断轨迹，按 `received_at` 14 天）；业务历史表
（children/parents/orders/deposits/borrow_records/reading_progress/activities/reservations）
**不自动清理**，`docs/20` 保留期表同步改为"人工评估/法定保留"，不再承诺脚本清运。
删除条件按各表真实时间列（`create_time`/`created_at`/`received_at`），未读通知、未处理待办不动。
"""

import argparse
import csv
import sys
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, text

# 项目根目录加入 sys.path（脚本可独立于 pytest 直接跑）
PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from backend.config import get_settings  # noqa: E402

# 清理策略（2026-12-14 批 282 / 七维质检 P1-8，甲方拍板 **B 口径**）：
# 只清**临时数据**，且按真实时间列判龄；业务历史表**不自动清理**（从策略表移除，
# 避免"策略表里有名字、实际永远 0 条"的假象）。
#
# 为什么删掉 children/parents/orders/deposits/borrow_records/reading_progress/activities/
# reservations：这些表全仓没有 `is_deleted=1` 的写入路径（订单取消是 status=cancelled），
# 旧条件 `is_deleted=1 AND create_time < cutoff` 永不命中；而且物理删除会打断
# 借阅/阅读/积分/押金证据链。保留期改由 docs/20 明示"人工评估/法定保留"。
PURGE_POLICY = {
    "notifications": {
        "retention_days": 180,
        "time_col": "create_time",
        "required": ("read_at", "is_deleted"),
        # 未读不动：家长还没看的消息不许因"时间到了"被静默吞掉
        "where": "create_time < :cutoff AND (read_at IS NOT NULL OR is_deleted = 1)",
        "reason": "站内信：已读/已删 180 天后清理（未读保留）",
    },
    "admin_notifications": {
        "retention_days": 180,
        "time_col": "created_at",
        "required": ("handled_at", "is_deleted"),
        "where": "created_at < :cutoff AND (handled_at IS NOT NULL OR is_deleted = 1)",
        "reason": "管理端待办：已处理/已删 180 天后清理（未处理保留）",
    },
    "sms_codes": {
        "retention_days": 1,
        "time_col": "created_at",
        "required": (),
        "where": "created_at < :cutoff",
        "reason": "短信验证码：1 天后清理（已过期，无审计价值）",
    },
    # 批 325：播放诊断轨迹（排障用临时数据，非业务证据）；按服务端接收时间 14 天清理
    "playback_traces": {
        "retention_days": 14,
        "time_col": "received_at",
        "required": ("received_at",),
        "where": "received_at < :cutoff",
        "reason": "播放诊断轨迹：14 天后物理清理（仅排障，非业务证据）",
    },
}

#: 父表删除前的下游引用守卫。B 口径下**不再物理删除任何父表**，故清单为空；
#: 结构保留：将来若恢复某张父表清运，必须在这里登记全部活跃引用列（validate_policy 会校验）。
REFERENCE_CHECK: dict[str, list[tuple[str, str, str]]] = {}


def validate_policy(engine) -> list[str]:
    """校验 PURGE_POLICY / REFERENCE_CHECK 的每个表与列在库里真实存在。

    返回问题清单（空 = 全部命中）。**不静默跳过**：调用方拿到非空即报错退出——
    这正是旧版"表名全错还能一路绿灯跑完"的根因。
    """
    problems: list[str] = []
    cols_sql = text(
        "SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE()"
    )
    with engine.connect() as conn:
        rows = conn.execute(cols_sql).fetchall()
    known: dict[str, set[str]] = {}
    for table, column in rows:
        known.setdefault(table, set()).add(column)

    for table, policy in PURGE_POLICY.items():
        if table not in known:
            problems.append(f"策略表 {table} 在库中不存在")
            continue
        needed = {policy["time_col"], *policy.get("required", ())}
        missing = sorted(needed - known[table])
        if missing:
            problems.append(f"策略表 {table} 缺列 {missing}")
    for parent, refs in REFERENCE_CHECK.items():
        if parent not in PURGE_POLICY:
            problems.append(f"引用清单里的父表 {parent} 不在 PURGE_POLICY")
        for child_table, child_col, _pcol in refs:
            if child_table not in known:
                problems.append(f"{parent} 的子表 {child_table} 在库中不存在")
            elif child_col not in known[child_table]:
                problems.append(f"{child_table}.{child_col} 在库中不存在")
    return problems


def backup_deleted_rows(engine, table: str, policy: dict, cutoff, backup_dir: Path) -> Path | None:
    """删除前导出待删行到 CSV，作为兜底备份（条件与统计/删除严格同源）。"""
    export_sql = text(f"SELECT * FROM `{table}` WHERE {policy['where']}")
    with engine.connect() as conn:
        result = conn.execute(export_sql, {"cutoff": cutoff})
        rows = result.fetchall()
        if not rows:
            return None
        columns = list(result.keys())

    csv_path = backup_dir / f"{table}_purge_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        writer.writerows(rows)
    return csv_path


def main():
    parser = argparse.ArgumentParser(description="软删除数据物理清理")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="仅输出不执行（默认）",
    )
    parser.add_argument(
        "--no-dry-run",
        dest="dry_run",
        action="store_false",
        help="实际执行清理",
    )
    parser.add_argument("--table", help="只清理指定表")
    args = parser.parse_args()

    settings = get_settings()
    engine = create_engine(settings.database_url)

    problems = validate_policy(engine)
    if problems:
        print("❌ 清理策略与真实 schema 不符，已中止（请先修 PURGE_POLICY / REFERENCE_CHECK）：")
        for p in problems:
            print(f"   - {p}")
        return 1

    cutoff_date = datetime.now()
    total_purged = 0

    print(f"模式: {'DRY-RUN（仅输出）' if args.dry_run else '实际清理'}")
    print(f"清理截止日期: {cutoff_date.strftime('%Y-%m-%d %H:%M:%S')}")
    print("-" * 80)

    tables = args.table and [args.table] or list(PURGE_POLICY.keys())

    # 实际清理时创建备份目录
    backup_dir = None
    if not args.dry_run:
        backup_dir = PROJECT_DIR / "backups" / f"purge_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        backup_dir.mkdir(parents=True, exist_ok=True)
        print(f"📦 删除前备份目录: {backup_dir}")
        print("-" * 80)

    for table in tables:
        if table not in PURGE_POLICY:
            print(f"⚠️  跳过 {table}: 无清理策略")
            continue

        policy = PURGE_POLICY[table]
        cutoff = cutoff_date - timedelta(days=policy["retention_days"])

        with engine.connect() as conn:
            # 统计待清理记录数
            count_sql = text(f"SELECT COUNT(*) FROM `{table}` WHERE {policy['where']}")
            count = conn.execute(count_sql, {"cutoff": cutoff}).scalar()

            if count == 0:
                print(f"✅ {table:25s} | 0 条待清理 | 保留期 {policy['retention_days']} 天")
                continue

            print(
                f"{'🔍' if args.dry_run else '🗑️'} {table:25s} | "
                f"{count:6d} 条待清理 | "
                f"保留期 {policy['retention_days']:4d} 天 | "
                f"{policy['reason']}"
            )

            if not args.dry_run:
                # 删除前备份待删行到 CSV
                csv_path = backup_deleted_rows(engine, table, policy, cutoff, backup_dir)
                if csv_path:
                    print(f"   → 备份到: {csv_path.name}")

                # 父表删除前校验下游引用——有待删父行的活跃引用则跳过（防孤儿行）
                ref_skipped = 0
                refs = REFERENCE_CHECK.get(table, [])
                if refs:
                    parent_ids_sql = text(f"SELECT id FROM `{table}` WHERE {policy['where']}")
                    parent_ids = [r[0] for r in conn.execute(parent_ids_sql, {"cutoff": cutoff})]
                    if parent_ids:
                        for child_table, child_col, _pcol in refs:
                            check_sql = text(
                                f"SELECT COUNT(*) FROM `{child_table}` "
                                f"WHERE `{child_col}` IN :ids AND is_deleted=0"
                            )
                            ref_count = conn.execute(check_sql, {"ids": tuple(parent_ids)}).scalar()
                            ref_skipped += ref_count or 0
                    if ref_skipped > 0:
                        print(
                            f"   ⚠️  跳过 {table}: {ref_skipped} 条活跃下游引用（防孤儿行，需先清理子表）"
                        )
                        continue

                # 实际删除
                delete_sql = text(f"DELETE FROM `{table}` WHERE {policy['where']}")
                result = conn.execute(delete_sql, {"cutoff": cutoff})
                conn.commit()
                total_purged += result.rowcount
                print(f"   → 已物理删除 {result.rowcount} 条")

    print("-" * 80)
    if args.dry_run:
        print("这是 DRY-RUN。实际清理请使用: --no-dry-run")
    else:
        print(f"清理完成。共物理删除 {total_purged} 条记录。")
        print(f"删除前备份位于: {backup_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
