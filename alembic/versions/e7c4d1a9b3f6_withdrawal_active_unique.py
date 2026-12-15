"""one active withdrawal per child

B1-2（2026-11-26 双审查 P1-2）：同一孩子原先可以同时存在**两张活跃退会单**
（`applying` / `pending_settle` / `refunding`）——两条建单路径（家长主动申请、会员费退款 R-309
联动）各自的"已有进行中退会"判重都是普通读，并发时互相看不见对方未提交的行。后果不是"多一张单"，
而是**押金退款单各建一笔，押金退两遍**。

MySQL 没有部分索引（`WHERE` 条件唯一），沿用仓内既有做法（`a1b8c4d9e2f3` 活动报名 P2-9）：
**生成列 + 唯一索引**做条件唯一。活跃三态且未软删 → 键 = `child_id`；其余（completed / rejected /
cancelled / 软删）→ NULL（唯一索引不比较 NULL，反复申请不受影响）。

三层防线（本迁移是第三层）：
  1. 全局锁序 `Child → Order → RefundRequest → Withdrawal → Deposit`
     （`backend/domain/identity/lock_order.py`）：两条建单路径都以 Child 行为串行化点；
  2. 应用层冲突 → `ConflictError`（409）；
  3. 本唯一索引：锁被绕过、将来新入口忘了锁，数据库也只允许一张活跃单。

本迁移三步：
  1. **存量去重**（幂等）：同一 child_id 若有多条活跃退会单，保留 id 最小的一条，其余置
     `cancelled` + `review_remark` 留痕——只改状态、不物理删除（宪法：业务主数据禁止物理删除）。
     **R17（专家复审 2026-11-29）：改状态之前先做在途引用守护**——被降级的重复单若仍被
     非终态 `refund_requests` 引用，或其押金退款已落 `deposit_ledgers`（entry_type='refund'），
     直接 `cancelled` 会把资金单据悬空。命中即 abort（此时一条状态都还没改）并给人工处置建议；
     无重复 / 重复但无引用时行为与原先完全一致（生产 0 重复，重放不受影响）。
  2. 加 STORED 生成列 `active_uniq_key`（MySQL 需重建表，见文件末"锁表窗口"）。
  3. 建唯一索引 `uq_withdrawal_active_child`。
  4. 建好后打印一次实际表达式，便于与 `backend/domain/identity/models.py:ACTIVE_WITHDRAWAL_KEY_SQL`
     对照（用例 `test_b1_refund_withdrawal_concurrency_20261127.py` 从 information_schema 读回比对）。

downgrade 只回滚 schema；**去重不回滚**（被取消的历史重复单不复活）。

**锁表窗口**：`op.add_column(Computed(..., persisted=True))` 给既有表加 STORED 生成列，MySQL 必须
重建表（COPY / INPLACE+rebuild），期间持元数据锁并阻塞写入。`withdrawal_requests` 是单馆量级
（百行级），实测秒级；线上执行前先 `SHOW PROCESSLIST` 确认无长事务，低峰执行。

Revision ID: e7c4d1a9b3f6
Revises: d5b7c2e8f1a3
Create Date: 2026-11-27 03:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7c4d1a9b3f6"
down_revision: str | Sequence[str] | None = "d5b7c2e8f1a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 与 `backend/domain/identity/models.py:ACTIVE_WITHDRAWAL_KEY_SQL` **逐字一致**（两侧同步）。
ACTIVE_WITHDRAWAL_KEY_SQL = (
    "IF(is_deleted = 0 AND status IN ('applying','pending_settle','refunding'), child_id, NULL)"
)

_ACTIVE_LIST_SQL = "'applying','pending_settle','refunding'"

_DEDUPE_SQL = f"""
UPDATE withdrawal_requests AS w
JOIN (
    SELECT child_id, MIN(id) AS keep_id
    FROM withdrawal_requests
    WHERE is_deleted = 0 AND status IN ({_ACTIVE_LIST_SQL})
    GROUP BY child_id
    HAVING COUNT(*) > 1
) AS d ON d.child_id = w.child_id
SET w.status = 'cancelled',
    w.review_remark = '历史重复退会单（B1-2 唯一约束去重，保留最早一条）',
    w.update_time = NOW()
WHERE w.is_deleted = 0 AND w.status IN ({_ACTIVE_LIST_SQL}) AND w.id <> d.keep_id
"""

_DUP_CHECK_SQL = f"""
SELECT child_id, COUNT(*) AS n
FROM withdrawal_requests
WHERE is_deleted = 0 AND status IN ({_ACTIVE_LIST_SQL})
GROUP BY child_id
HAVING COUNT(*) > 1
"""

# ---------------------------------------------------------------------------
# R17（专家复审 2026-11-29）：去重前的**在途引用守护**
#
# 风险形状：去重 = 把重复单直接置 `cancelled`。若该单还挂着非终态退款单
# （`refund_requests.withdrawal_id` 指向它、status ∈ pending/approved/processing/failed），
# 或它的押金退款已经落了 `deposit_ledgers`（entry_type='refund'），改完状态后资金单据
# 就指向一张"已取消"的退会单——业务上悬空，对账/回调找不到该走哪条流程。
#
# 判定口径（以真实模型字段为准，`backend/domain/identity/models.py` + billing/models.py）：
#   · `refund_requests` 有 `withdrawal_id`、有 `status`：非终态（非 refunded/rejected/cancelled，
#     含可重试的 failed）= 在途；
#   · `deposit_ledgers` **没有** withdrawal_id / status 列，只有 `deposit_id` + `entry_type`：
#     它只能经"重复单的押金类退款单"（refund_requests.kind='deposit' 的 deposit_id）间接关联；
#     entry_type='refund' 的流水一旦存在，说明这笔押金退款**钱已经出去了**，再取消退会单同样会
#     让结算链悬空 → 一并 abort（交人工判定，不静默改状态）。
#
# 守护是**前置校验**：所有 SELECT 都在同一条 UPDATE 之前完成，命中时抛异常，不留半改数据。
# ---------------------------------------------------------------------------

#: 退款单终态（`backend/domain/identity/models.py:RefundRequest`）：不再占用任何资金动作。
_REFUND_TERMINAL_STATUSES = "('refunded', 'rejected', 'cancelled')"

_DUP_GROUPS_SQL = f"""
SELECT child_id, MIN(id) AS keep_id
FROM withdrawal_requests
WHERE is_deleted = 0 AND status IN ({_ACTIVE_LIST_SQL})
GROUP BY child_id
HAVING COUNT(*) > 1
"""

_DUP_IDS_SQL = f"""
SELECT id
FROM withdrawal_requests
WHERE child_id = :child_id
  AND is_deleted = 0
  AND status IN ({_ACTIVE_LIST_SQL})
  AND id <> :keep_id
ORDER BY id
"""

_IN_FLIGHT_REFUND_SQL = f"""
SELECT r.id, r.withdrawal_id, r.status, r.kind, r.deposit_id
FROM refund_requests AS r
WHERE r.is_deleted = 0
  AND r.withdrawal_id IN :dup_ids
  AND r.status NOT IN {_REFUND_TERMINAL_STATUSES}
ORDER BY r.withdrawal_id, r.id
"""

#: 只认**与重复单直接关联的押金退款单**（r.withdrawal_id ∈ dup_ids）下的退款流水：
#: 押金账户按孩子复用一个，若只按 deposit_id 关联，会把上一周期的历史退款流水算进来（误伤）。
_DEPOSIT_LEDGER_REF_SQL = """
SELECT l.id, l.deposit_id, l.entry_type, l.amount, r.id AS refund_id, r.withdrawal_id
FROM deposit_ledgers AS l
JOIN refund_requests AS r
  ON r.deposit_id = l.deposit_id
 AND r.is_deleted = 0
 AND r.withdrawal_id IN :dup_ids
WHERE l.is_deleted = 0 AND l.entry_type = 'refund'
ORDER BY r.withdrawal_id, l.id, r.id
"""

_DUP_ROW_SQL = """
SELECT id, child_id, status
FROM withdrawal_requests
WHERE id IN :dup_ids
"""


def _expanding(sql: str) -> sa.sql.expression.TextClause:
    """把 `IN :ids` 变成可展开的绑定参数（SQLAlchemy 2.0 expanding bindparam）。"""
    return sa.text(sql).bindparams(sa.bindparam("dup_ids", expanding=True))


def _active_duplicate_groups(conn) -> dict[int, tuple[int, list[int]]]:
    """返回 `{child_id: (keep_id, [将被降级的重复单 id, ...])}`；无重复 → `{}`。

    判定与 `_DEDUPE_SQL` 的派生表**同一口径**（is_deleted=0 + 活跃三态 + 保留 MIN(id)），
    只是把它拆成"先读出来"的一步，供守护逐单核对引用关系。
    """
    groups = conn.execute(sa.text(_DUP_GROUPS_SQL)).fetchall()
    duplicates: dict[int, tuple[int, list[int]]] = {}
    for child_id, keep_id in groups:
        dup_ids = [
            int(row[0])
            for row in conn.execute(
                sa.text(_DUP_IDS_SQL), {"child_id": child_id, "keep_id": keep_id}
            ).fetchall()
        ]
        if dup_ids:
            duplicates[int(child_id)] = (int(keep_id), dup_ids)
    return duplicates


def _assert_dedupe_safe(conn, duplicates: dict[int, tuple[int, list[int]]]) -> None:
    """在途引用守护：命中即 `RuntimeError`，**此时调用方还没执行任何 UPDATE**。

    消息必须能直接照着处置：表名 + 重复单 id（含 child_id/status）+ 被引用对象 id/状态
    + 人工处置建议——迁移是灾备/新环境重放的入口，报错信息就是唯一的现场。
    """
    dup_ids = [dup_id for _keep_id, ids in duplicates.values() for dup_id in ids]
    if not dup_ids:
        return
    refund_refs = conn.execute(_expanding(_IN_FLIGHT_REFUND_SQL), {"dup_ids": dup_ids}).fetchall()
    ledger_refs = conn.execute(_expanding(_DEPOSIT_LEDGER_REF_SQL), {"dup_ids": dup_ids}).fetchall()
    if not refund_refs and not ledger_refs:
        return

    rows = {
        int(row[0]): (int(row[1]), row[2])
        for row in conn.execute(_expanding(_DUP_ROW_SQL), {"dup_ids": dup_ids}).fetchall()
    }
    lines: list[str] = []
    for refund_id, withdrawal_id, refund_status, kind, deposit_id in refund_refs:
        child_id, withdrawal_status = rows.get(int(withdrawal_id), ("?", "?"))
        lines.append(
            f"withdrawal_requests#{withdrawal_id}（child_id={child_id}, "
            f"status={withdrawal_status}）被 refund_requests#{refund_id} 引用"
            f"（status={refund_status}, kind={kind}, deposit_id={deposit_id or '-'}）"
        )
    for ledger_id, deposit_id, entry_type, amount, refund_id, withdrawal_id in ledger_refs:
        child_id, withdrawal_status = rows.get(int(withdrawal_id), ("?", "?"))
        lines.append(
            f"withdrawal_requests#{withdrawal_id}（child_id={child_id}, "
            f"status={withdrawal_status}）被 deposit_ledgers#{ledger_id} 引用"
            f"（deposit_id={deposit_id}, entry_type={entry_type}, amount={amount}, "
            f"关联 refund_requests#{refund_id}）"
        )
    detail = "\n".join(f"  · {line}" for line in lines)
    raise RuntimeError(
        "[b1-2] 拒绝去重：以下重复活跃退会单仍被在途/已发生的资金单据引用，"
        "直接改状态会把资金单据悬空（R17）：\n"
        f"{detail}\n"
        "人工处置建议：先在管理端把这些在途退款单处理到终态（执行成功 / 驳回 / 撤销）；"
        "押金类还需核对 deposit_ledgers 确认该重复单的押金退款是否已实际发生。"
        "人工确定保留哪一张退会单、修正引用关系后再重跑 `alembic upgrade head`；"
        "禁止直接改状态绕过本守护。"
    )


def _dedupe_active_withdrawals(conn) -> int:
    """存量去重（幂等）：返回被置 `cancelled` 的行数。

    顺序是**判据**：先读重复组 → 逐单核对在途引用（命中直接抛异常）→ 最后才执行那条
    UPDATE。因此 abort 时不会留下任何状态改动；无重复时 0 次写、与原实现完全一致。
    """
    duplicates = _active_duplicate_groups(conn)
    if not duplicates:
        return 0
    _assert_dedupe_safe(conn, duplicates)
    return conn.execute(sa.text(_DEDUPE_SQL)).rowcount


def upgrade() -> None:
    conn = op.get_bind()

    # ① 存量去重（幂等：无重复时 0 行受影响；命中在途引用 → 此处 abort）
    deduped = _dedupe_active_withdrawals(conn)
    if deduped:
        print(f"[b1-2] 存量重复退会单去重：{deduped} 条置 cancelled（保留每个孩子最早一条）")

    # ② 建约束前再确认无重复——有残留就中止（不建半截约束）
    left = conn.execute(sa.text(_DUP_CHECK_SQL)).fetchall()
    if left:
        raise RuntimeError(f"[b1-2] 去重后仍有重复活跃退会单，中止迁移：{left}")

    # ③ 生成列 + 唯一索引
    op.add_column(
        "withdrawal_requests",
        sa.Column(
            "active_uniq_key",
            sa.Integer(),
            sa.Computed(ACTIVE_WITHDRAWAL_KEY_SQL, persisted=True),
            nullable=True,
            comment="活跃退会唯一键（生成列：活跃态=child_id，其余 NULL）",
        ),
    )
    op.create_index(
        "uq_withdrawal_active_child",
        "withdrawal_requests",
        ["active_uniq_key"],
        unique=True,
    )

    # ④ 如实回读实际表达式（防止迁移与模型两侧写法漂移）
    expr = conn.execute(
        sa.text(
            "SELECT generation_expression FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'withdrawal_requests' "
            "AND COLUMN_NAME = 'active_uniq_key'"
        )
    ).scalar()
    print(f"[b1-2] active_uniq_key 实际表达式：{expr}")


def downgrade() -> None:
    op.drop_index("uq_withdrawal_active_child", table_name="withdrawal_requests")
    op.drop_column("withdrawal_requests", "active_uniq_key")
