# backend/domain/admin/finance_invariants.py — 资金/库存跨表恒等式探针（批 289 / X-20）
"""为什么把不变量从 `scripts/probe_w3_invariants.py` 搬到后端：
X-20（外部终审 2026-12-06）指出探针只能手工跑、没有调度与告警——线上恒等式一旦漂移，
只有人"想起来"跑脚本才会发现。现在同一份 SQL 定义同时供：① 每日任务
`finance_invariant_check`；② 运维告警页 `finance_invariants` 项；③ CLI 脚本与 `--self-check`。
**只改一处**，避免脚本与任务各抄一份 SQL 必然漂移（红线 51/108 族）。

只跑 SELECT（只读）：不写库、不改文件。反例 ≠ 一定是缺陷——先逐条复核口径，再定性。
"""

from __future__ import annotations

from sqlalchemy import text

#: (名称, 说明, SQL —— 返回"违反该不变量的行数/明细")
INVARIANTS: list[tuple[str, str, str]] = [
    (
        "DEP-1 押金可用额非负",
        "可用押金 = 实缴 − 已扣，扣款链必须走 deduct_for_compensation；负数意味着超扣（第八轮 P1-2 同族）",
        """
        SELECT id, child_id, amount, available_amount, deducted_amount, unpaid_balance, status
          FROM deposits
         WHERE is_deleted = 0
           AND (available_amount < 0 OR deducted_amount < 0 OR unpaid_balance < 0)
        """,
    ),
    (
        "DEP-2 押金三数自洽",
        "按最新一笔缴纳起的流水周期核对：字段（实缴/累计扣除/累计补缴/可用）必须与"
        "pay/deduct/supplement/refund 流水一致；补缴的待结清部分不进可用余额，"
        "退款按流水扣减，重新入会后的旧周期不参与（批 289 模拟审查修正；批 291 补"
        "「重新入会归零未再缴」窗口：status=unpaid 且金额字段全 0 时视为新周期起点）",
        """
        WITH reset_zero AS (
          -- 批 291（P1-02）：reset_refunded_on_rejoin 只把押金字段归零、保留历史流水
          -- （DepositLedger 只记不改，无 reset 流水类型）。退会退款后重新入会、尚未产生
          -- 新 pay 台账的窗口里，押金字段全 0 + status=unpaid + 存在旧流水 = 合法新周期起点；
          -- 任一点位非 0 则不命中该分支，仍按最新 pay 起的旧周期严格核对。
          SELECT d.id AS deposit_id
            FROM deposits d
           WHERE d.is_deleted = 0
             AND d.status = 'unpaid'
             AND d.amount = 0
             AND d.available_amount = 0
             AND d.deducted_amount = 0
             AND d.supplemented_total = 0
             AND COALESCE(d.unpaid_balance, 0) = 0
             AND EXISTS (
                   SELECT 1 FROM deposit_ledgers l
                    WHERE l.deposit_id = d.id AND l.is_deleted = 0
                 )
        ),
        pay_start AS (
          SELECT d.id AS deposit_id,
                 CASE WHEN r.deposit_id IS NOT NULL THEN 0
                      ELSE COALESCE(MAX(CASE WHEN l.entry_type = 'pay' THEN l.id END), 0)
                 END AS start_id
            FROM deposits d
            LEFT JOIN deposit_ledgers l
              ON l.deposit_id = d.id AND l.is_deleted = 0
            LEFT JOIN reset_zero r ON r.deposit_id = d.id
           WHERE d.is_deleted = 0
           GROUP BY d.id, r.deposit_id
        ),
        cycle AS (
          SELECT l.deposit_id, l.id, l.entry_type, l.amount, l.balance_after,
                 LAG(l.balance_after, 1, 0) OVER (
                   PARTITION BY l.deposit_id ORDER BY l.id
                 ) AS prev_balance
            FROM deposit_ledgers l
            JOIN pay_start p ON p.deposit_id = l.deposit_id
           WHERE l.is_deleted = 0 AND p.start_id > 0 AND l.id >= p.start_id
        ),
        agg AS (
          SELECT deposit_id,
                 SUM(CASE WHEN entry_type = 'pay' THEN amount ELSE 0 END) AS pay_amount,
                 SUM(CASE WHEN entry_type = 'deduct' THEN amount ELSE 0 END) AS ded_amount,
                 SUM(CASE WHEN entry_type = 'supplement' THEN amount ELSE 0 END) AS supp_amount,
                 SUM(CASE WHEN entry_type = 'refund' THEN amount ELSE 0 END) AS ref_amount,
                 SUM(CASE WHEN entry_type = 'supplement'
                          THEN balance_after - prev_balance ELSE 0 END) AS supp_refill
            FROM cycle
           GROUP BY deposit_id
        )
        SELECT d.id, d.child_id, d.amount, d.available_amount, d.deducted_amount,
               d.supplemented_total,
               COALESCE(a.pay_amount, 0) AS pay_amount,
               COALESCE(a.ded_amount, 0) AS ded_amount,
               COALESCE(a.supp_amount, 0) AS supp_amount,
               COALESCE(a.ref_amount, 0) AS ref_amount,
               COALESCE(a.supp_refill, 0) AS supp_refill,
               (d.available_amount
                - (COALESCE(a.pay_amount, 0) + COALESCE(a.supp_refill, 0)
                   - COALESCE(a.ded_amount, 0) - COALESCE(a.ref_amount, 0))) AS gap
          FROM deposits d
          LEFT JOIN agg a ON a.deposit_id = d.id
         WHERE d.is_deleted = 0
           AND (
             d.amount <> COALESCE(a.pay_amount, 0)
             OR d.deducted_amount <> COALESCE(a.ded_amount, 0)
             OR d.supplemented_total <> COALESCE(a.supp_amount, 0)
             OR d.available_amount <> (
                  COALESCE(a.pay_amount, 0) + COALESCE(a.supp_refill, 0)
                  - COALESCE(a.ded_amount, 0) - COALESCE(a.ref_amount, 0)
                )
           )
        """,
    ),
    (
        "DEP-3 待结清余额与状态自洽",
        "有未结清赔偿款时必须不是 paid 终态，且 unpaid_balance > 0 时状态应为欠款态",
        """
        SELECT id, child_id, status, unpaid_balance, available_amount
          FROM deposits
         WHERE is_deleted = 0
           AND unpaid_balance > 0
           AND status = 'paid'
        """,
    ),
    (
        "DEP-4 最新台账余额↔押金可用余额",
        "有流水的押金账户，最新一条流水的 balance_after 必须等于 deposits.available_amount（X-20 台账↔余额）",
        """
        SELECT d.id, d.child_id, d.available_amount, l.balance_after, l.entry_type,
               (d.available_amount - l.balance_after) AS gap
          FROM deposits d
          JOIN (
                SELECT deposit_id, MAX(id) AS max_id
                  FROM deposit_ledgers
                 WHERE is_deleted = 0
                 GROUP BY deposit_id
               ) m ON m.deposit_id = d.id
          JOIN deposit_ledgers l ON l.id = m.max_id
         WHERE d.is_deleted = 0
           AND l.is_deleted = 0
           AND d.available_amount <> l.balance_after
        """,
    ),
    (
        "BRW-1 在借副本必有活跃借阅记录",
        "副本 status=borrowed 但无 active/overdue 借阅行 ⇒ 副本被借走却没人还（第八轮 P1-1 同族）",
        """
        SELECT c.id AS copy_id, c.book_id, c.status
          FROM book_copies c
         WHERE c.is_deleted = 0
           AND c.status = 'borrowed'
           AND NOT EXISTS (
                 SELECT 1 FROM borrow_records b
                  WHERE b.copy_id = c.id AND b.is_deleted = 0
                    AND b.status IN ('active', 'overdue'))
        """,
    ),
    (
        "BRW-2 活跃借阅必占 borrowed 副本",
        "活跃借阅行的副本必须处于 borrowed；副本已报损/遗失（maintenance/lost，报损不动在借记录）"
        "是 X-23 合法状态、且这两态不可再借出（排除 available/reserved 等可借状态）",
        """
        SELECT b.id AS borrow_id, b.child_id, b.copy_id, c.status AS copy_status
          FROM borrow_records b
          JOIN book_copies c ON c.id = b.copy_id
         WHERE b.is_deleted = 0 AND c.is_deleted = 0
           AND b.status IN ('active', 'overdue')
           AND c.status NOT IN ('borrowed', 'maintenance', 'lost')
        """,
    ),
    (
        "RSV-1 活跃预约占 reserved 副本",
        "活跃预约的副本必须 reserved（否则别人能借走已承诺保留的那册）",
        """
        SELECT r.id AS reservation_id, r.child_id, r.copy_id, c.status AS copy_status
          FROM reservations r
          JOIN book_copies c ON c.id = r.copy_id
         WHERE r.is_deleted = 0 AND c.is_deleted = 0
           AND r.status = 'active'
           AND c.status <> 'reserved'
        """,
    ),
    (
        "RSV-2 单孩单书至多一条活跃预约",
        "PRD §5.5「一个孩子同一种书同时只能有一个进行中的预约」",
        """
        SELECT child_id, book_id, COUNT(*) AS n
          FROM reservations
         WHERE is_deleted = 0 AND status = 'active'
         GROUP BY child_id, book_id
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "QUO-1 在借不超上限（预约不占额度）",
        "可借数 = 30 − 在借(含逾期)；预约不占可借额度（PRD §5.5 + 2026-11-03 甲方口径修订）",
        """
        SELECT x.child_id, x.in_hand, x.reserved, x.in_hand AS used
          FROM (
                SELECT ch.id AS child_id,
                       (SELECT COUNT(*) FROM borrow_records b
                         WHERE b.child_id = ch.id AND b.is_deleted = 0
                           AND b.status IN ('active', 'overdue')) AS in_hand,
                       (SELECT COUNT(*) FROM reservations r
                         WHERE r.child_id = ch.id AND r.is_deleted = 0
                           AND r.status = 'active') AS reserved
                  FROM children ch
                 WHERE ch.is_deleted = 0) x
         WHERE x.in_hand > 30
        """,
    ),
    (
        "QUO-2 活跃预约不超该副本总数",
        "同一册被多个活跃预约占用 ⇒ 承诺超发",
        """
        SELECT copy_id, COUNT(*) AS n
          FROM reservations
         WHERE is_deleted = 0 AND status = 'active'
         GROUP BY copy_id
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "CHD-1 有效会员必有到期日或观察期态",
        "formal 必带 member_expire（is_active_member 的判据之一）；为空会让会员判定静默失真",
        """
        SELECT id, name, member_status, member_expire
          FROM children
         WHERE is_deleted = 0
           AND member_status = 'formal'
           AND member_expire IS NULL
        """,
    ),
    (
        "VOC-1 生词本查词次数非负且 ≥1",
        "lookup_count 初值 1、只增；0 或负说明计数链写坏",
        """
        SELECT id, child_id, word, lookup_count
          FROM vocabularies
         WHERE is_deleted = 0 AND (lookup_count IS NULL OR lookup_count < 1)
        """,
    ),
]


def evaluate_invariants(conn) -> list[dict]:
    """在给定 Session/Connection 上逐条执行只读 SQL，返回结构化结果。"""
    results: list[dict] = []
    for name, why, sql in INVARIANTS:
        rows = conn.execute(text(sql)).fetchall()
        samples = [dict(row._mapping) for row in rows[:5]]
        results.append({"name": name, "why": why, "count": len(rows), "samples": samples})
    return results


def broken_summary(results: list[dict]) -> str:
    """反例清单的一句话摘要（给任务错误/管理待办文案用）。"""
    broken = [r for r in results if r["count"]]
    return "；".join(f"{r['name']}（{r['count']} 条）" for r in broken)
