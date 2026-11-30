# tests/unit/test_r17_migration_dedupe_guard_20261130.py — R17：迁移去重的在途引用守护（第一百九十四批）
"""专家复审 R17（`docs/审查报告-专家复审-20261129.md`）：迁移 `e7c4d1a9b3f6` 的存量去重
**只改状态、不检查关联在途退款/押金**——被降级的重复退会单若还挂着在途退款单（或押金退款
已落流水），直接置 `cancelled` 会把资金单据悬空。生产当前 0 重复（无实际误改），但迁移在
新环境 / 灾备重建时会重放这段逻辑，所以守护必须是迁移里的**前置校验**。

三类判据（去修复即红）：
  A. 重复活跃单 + 其中一张被**在途退款单**引用 → `_dedupe_active_withdrawals` 抛异常，
     且**一条状态都没改**（abort 在 UPDATE 之前）；
  B. 重复活跃单 + 押金退款单虽已终态，但**押金退款流水 `deposit_ledgers` 已落** → 同样 abort
     （`deposit_ledgers` 没有 withdrawal_id/status，只能经 refund_requests.deposit_id 间接关联，
     见迁移注释）；
  C. 重复活跃单 + **无任何在途引用** → 去重成功，恰一张活跃（MIN(id)），其余 `cancelled` 留痕；
     再跑一次幂等（0 行）。

为什么要在测试里临时移除 `uq_withdrawal_active_child`：head 已应用本迁移，唯一索引会当场
拦下第二张活跃单——而 R17 要复现的正是"索引建立**之前**已存在的重复行"。用例结束（含失败）
必须补回索引：它同时是 `test_b1_refund_withdrawal_concurrency_20261127.py` 判据 D/E 的现场。

最后一条是**运行期断言**：当前库「活跃退会零重复」+「不存在悬空在途引用」（非终态退款单指向
不存在/非活跃的退会单）。它跑在当前 `DB_NAME` 指向的库（本地测试 = 专用测试库；开发库
`dmkwords` 已人工只读复核：重复 0 组、悬空在途引用 0 条）。
"""

from __future__ import annotations

import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, text

from backend.database import SessionLocal, engine
from backend.domain.billing.models import Deposit, DepositLedger
from backend.domain.identity.models import RefundRequest, WithdrawalRequest

ROOT = Path(__file__).resolve().parents[2]
MIGRATION_FILE = "e7c4d1a9b3f6_withdrawal_active_unique.py"

_ACTIVE = tuple(WithdrawalRequest.ACTIVE_STATUSES)
_TERMINAL_REFUND = (
    RefundRequest.STATUS_REFUNDED,
    RefundRequest.STATUS_REJECTED,
    RefundRequest.STATUS_CANCELLED,
)

#: 用例专用 child_id 段（远离种子数据；TRUNCATE 隔离下不会撞真实行）
_CHILD = 990001


def _migration_module():
    """按文件路径加载迁移模块（`alembic` 是已安装第三方包名，不能 `import alembic.versions...`）。"""
    path = ROOT / "alembic" / "versions" / MIGRATION_FILE
    spec = importlib.util.spec_from_file_location("r17_withdrawal_active_unique", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _active_index_exists() -> bool:
    with engine.connect() as conn:
        return bool(
            conn.execute(
                text(
                    "SELECT COUNT(*) FROM information_schema.STATISTICS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'withdrawal_requests' "
                    "AND INDEX_NAME = 'uq_withdrawal_active_child'"
                )
            ).scalar()
        )


@pytest.fixture
def legacy_duplicates_allowed():
    """临时移除活跃唯一索引，造"约束建立之前"的历史重复活跃行；teardown 必补回索引。"""
    with engine.begin() as conn:
        if _active_index_exists():
            conn.execute(
                text("ALTER TABLE withdrawal_requests DROP INDEX uq_withdrawal_active_child")
            )
    try:
        yield
    finally:
        # 先清行（abort 用例的重复行仍在，直接建索引会撞重复键），再补索引
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE TABLE withdrawal_requests"))
            if not _active_index_exists():
                conn.execute(
                    text(
                        "ALTER TABLE withdrawal_requests "
                        "ADD UNIQUE INDEX uq_withdrawal_active_child (active_uniq_key)"
                    )
                )
        assert _active_index_exists(), "唯一索引未恢复：b1 并发判据 D/E 会失效"


def _add_withdrawal(session, child_id: int, status: str, reason: str = "") -> WithdrawalRequest:
    row = WithdrawalRequest(child_id=child_id, status=status, reason=reason)
    session.add(row)
    session.flush()
    return row


def _status_map(session, child_id: int) -> dict[int, str]:
    return {
        row.id: row.status
        for row in session.query(WithdrawalRequest)
        .filter(WithdrawalRequest.child_id == child_id)
        .all()
    }


# ---------------------------------------------------------------------------
# A. 在途退款单引用 → abort，且没有半改数据
# ---------------------------------------------------------------------------


def test_in_flight_refund_aborts_before_any_status_change(legacy_duplicates_allowed):
    mod = _migration_module()
    session = SessionLocal()
    try:
        keep = _add_withdrawal(session, _CHILD, WithdrawalRequest.STATUS_APPLYING, "最早一张")
        dup = _add_withdrawal(session, _CHILD, WithdrawalRequest.STATUS_REFUNDING, "重复一张")
        refund = RefundRequest(
            kind=RefundRequest.KIND_DEPOSIT,
            withdrawal_id=dup.id,
            child_id=_CHILD,
            amount=Decimal("100.00"),
            status=RefundRequest.STATUS_PROCESSING,
            reason="退会在途押金退款",
        )
        session.add(refund)
        session.commit()
        keep_id, dup_id, refund_id = keep.id, dup.id, refund.id
    finally:
        session.close()

    session = SessionLocal()
    try:
        with pytest.raises(RuntimeError) as excinfo:
            mod._dedupe_active_withdrawals(session.connection())

        message = str(excinfo.value)
        assert "withdrawal_requests#" + str(dup_id) in message, message
        assert f"child_id={_CHILD}" in message, message
        assert "status=refunding" in message, message
        assert "refund_requests#" + str(refund_id) in message, message
        assert "status=processing" in message, message
        assert "人工处置建议" in message, message

        # 关键判据：abort 发生在 UPDATE 之前——两张单状态原样、退款单原样、无留痕写入
        session.rollback()
        assert _status_map(session, _CHILD) == {
            keep_id: WithdrawalRequest.STATUS_APPLYING,
            dup_id: WithdrawalRequest.STATUS_REFUNDING,
        }
        assert session.get(RefundRequest, refund_id).status == RefundRequest.STATUS_PROCESSING
        assert (
            session.query(WithdrawalRequest)
            .filter(WithdrawalRequest.child_id == _CHILD)
            .filter(WithdrawalRequest.review_remark.isnot(None))
            .count()
            == 0
        )
    finally:
        session.close()


# ---------------------------------------------------------------------------
# B. 押金退款流水已落（退款单已终态）→ 仍 abort
# ---------------------------------------------------------------------------


def test_deposit_refund_ledger_aborts_even_when_refund_terminal(legacy_duplicates_allowed):
    mod = _migration_module()
    child_id = _CHILD + 1
    session = SessionLocal()
    try:
        keep = _add_withdrawal(session, child_id, WithdrawalRequest.STATUS_APPLYING, "最早一张")
        dup = _add_withdrawal(session, child_id, WithdrawalRequest.STATUS_REFUNDING, "重复一张")
        deposit = Deposit(
            child_id=child_id,
            amount=Decimal("200.00"),
            available_amount=Decimal("0.00"),
            status=Deposit.STATUS_REFUNDED,
        )
        session.add(deposit)
        session.flush()
        # 押金退款单已是终态（refunded）→ 在途退款守护不会命中，只能靠 deposit_ledgers 命中
        refund = RefundRequest(
            kind=RefundRequest.KIND_DEPOSIT,
            deposit_id=deposit.id,
            withdrawal_id=dup.id,
            child_id=child_id,
            amount=Decimal("200.00"),
            status=RefundRequest.STATUS_REFUNDED,
            reason="押金退款已完成",
        )
        session.add(refund)
        session.flush()
        session.add(
            DepositLedger(
                deposit_id=deposit.id,
                entry_type=DepositLedger.ENTRY_REFUND,
                amount=Decimal("200.00"),
                balance_after=Decimal("0.00"),
                reason="押金退款执行",
            )
        )
        session.commit()
        keep_id, dup_id, refund_id = keep.id, dup.id, refund.id
        ledger_id = session.query(DepositLedger.id).order_by(DepositLedger.id.desc()).first()[0]
    finally:
        session.close()

    session = SessionLocal()
    try:
        with pytest.raises(RuntimeError) as excinfo:
            mod._dedupe_active_withdrawals(session.connection())

        message = str(excinfo.value)
        assert "withdrawal_requests#" + str(dup_id) in message, message
        assert "deposit_ledgers#" + str(ledger_id) in message, message
        assert "entry_type=refund" in message, message
        assert "refund_requests#" + str(refund_id) in message, message
        assert "人工处置建议" in message, message

        session.rollback()
        assert _status_map(session, child_id) == {
            keep_id: WithdrawalRequest.STATUS_APPLYING,
            dup_id: WithdrawalRequest.STATUS_REFUNDING,
        }
    finally:
        session.close()


# ---------------------------------------------------------------------------
# C. 无在途引用 → 去重成功（恰一张活跃），重跑幂等
# ---------------------------------------------------------------------------


def test_dedupe_without_in_flight_refs_keeps_exactly_one_active(legacy_duplicates_allowed):
    mod = _migration_module()
    child_id = _CHILD + 2
    session = SessionLocal()
    try:
        first = _add_withdrawal(session, child_id, WithdrawalRequest.STATUS_APPLYING, "最早一张")
        second = _add_withdrawal(
            session, child_id, WithdrawalRequest.STATUS_PENDING_SETTLE, "重复二"
        )
        third = _add_withdrawal(session, child_id, WithdrawalRequest.STATUS_REFUNDING, "重复三")
        session.commit()
        first_id, second_id, third_id = first.id, second.id, third.id

        assert mod._dedupe_active_withdrawals(session.connection()) == 2
        session.commit()
        # SessionLocal 是 expire_on_commit=False：UPDATE 是 Core 语句，identity map 不会自动刷新
        session.expire_all()

        rows = (
            session.query(WithdrawalRequest)
            .filter(WithdrawalRequest.child_id == child_id)
            .order_by(WithdrawalRequest.id)
            .all()
        )
        active = [row.id for row in rows if row.status in _ACTIVE]
        cancelled = [row for row in rows if row.status == WithdrawalRequest.STATUS_CANCELLED]
        assert active == [first_id], "去重后必须恰一张活跃单，且保留 MIN(id)"
        assert sorted(row.id for row in cancelled) == [second_id, third_id]
        assert all("去重" in (row.review_remark or "") for row in cancelled), "降级必须留痕"

        # 幂等：再跑一次 0 行（迁移重放安全）
        assert mod._dedupe_active_withdrawals(session.connection()) == 0
        session.rollback()
    finally:
        session.close()


# ---------------------------------------------------------------------------
# D. 运行期断言：活跃退会零重复 + 无悬空在途引用
# ---------------------------------------------------------------------------


def _integrity_violations(session) -> list[str]:
    """当前库的两条不变量；返回违例描述（空 = 通过）。

    ① 同一孩子活跃退会单 <= 1 张；
    ② 非终态退款单（`refund_requests.status` 非 refunded/rejected/cancelled，含可重试 failed）
       的 `withdrawal_id` 必须指向**存在的活跃**退会单——否则就是"悬空在途引用"，正是 R17
       守护要防的形状在运行期的样子。
    """
    problems: list[str] = []

    duplicate_groups = (
        session.query(WithdrawalRequest.child_id, func.count())
        .filter(
            WithdrawalRequest.is_deleted == 0,
            WithdrawalRequest.status.in_(_ACTIVE),
        )
        .group_by(WithdrawalRequest.child_id)
        .having(func.count() > 1)
        .all()
    )
    for child_id, count in duplicate_groups:
        problems.append(f"活跃退会重复：child_id={child_id} 有 {count} 张")

    active_ids = {
        row_id
        for (row_id,) in session.query(WithdrawalRequest.id).filter(
            WithdrawalRequest.is_deleted == 0,
            WithdrawalRequest.status.in_(_ACTIVE),
        )
    }
    in_flight = (
        session.query(RefundRequest)
        .filter(
            RefundRequest.is_deleted == 0,
            RefundRequest.withdrawal_id.isnot(None),
            RefundRequest.status.notin_(_TERMINAL_REFUND),
        )
        .all()
    )
    for refund in in_flight:
        if refund.withdrawal_id not in active_ids:
            problems.append(
                f"悬空在途退款引用：refund_requests#{refund.id}"
                f"（status={refund.status}）→ withdrawal_id={refund.withdrawal_id} 不是活跃退会单"
            )
    return problems


def test_runtime_active_withdrawals_are_unique_and_not_dangling(db):
    """运行期断言（跑在当前 DB_NAME 指向的库）：0 违例；且探针本身不是空判据。"""
    assert _integrity_violations(db) == []

    # 非空判据：合法的"活跃退会 + 在途退款"必须**不**被误报
    keep = _add_withdrawal(db, _CHILD + 3, WithdrawalRequest.STATUS_REFUNDING, "正常在途")
    db.add(
        RefundRequest(
            kind=RefundRequest.KIND_ORDER,
            withdrawal_id=keep.id,
            child_id=_CHILD + 3,
            amount=Decimal("1.00"),
            status=RefundRequest.STATUS_PROCESSING,
            reason="正常在途退款",
        )
    )
    db.flush()
    assert _integrity_violations(db) == []

    # 判据可证伪：把退款单指向一张已取消的退会单 → 必须报"悬空"
    keep.status = WithdrawalRequest.STATUS_CANCELLED
    db.flush()
    problems = _integrity_violations(db)
    assert any("悬空在途退款引用" in item for item in problems), problems
    db.rollback()
