#!/usr/bin/env python
"""孤儿数据巡检（B5-5，2026-11-27；**R10 全量覆盖，2026-11-30**）——**只读**。

**为什么需要它**：全仓 `models.py` 的 `ForeignKey` 计数 = **0**（实测 `grep -rc ForeignKey
backend/domain/*/models.py` 全为 0）。跨表完整性完全靠应用层维护：没有外键，就没有
"父行不许删"的数据库兜底——一次手写 SQL、一次脚本误删、一次导入错位，就会留下
**指向不存在父行的子行**（订单指向不存在的家长、词账指向不存在的孩子……）。
这些行平时看不见，只在对账/退款/统计时以"数字对不上"的形式冒出来。

本脚本把这件事做成**可执行的巡检**（输出孤儿率，超阈值非 0 退出），
据它的结果再决定要不要补外键（审查② P2 的原始建议：先有数据，再决定加约束）。

**R10（2026-11-30 专家复审）修的是什么**：B5-5 的 16 条检查只覆盖了 15 个"外键样列"，
漏掉 `children.parent_id`、`borrow_records.book_id`、`activity_enrollments.activity_id`
等大批真实引用列——于是"16 条全绿"被读成"跨表引用完整"，属**过度结论**。本版把
`CHECKS` 扩到**穷举**：所有 `*_id` 列 + 所有 `*_by` 操作人列（语义引用 admin_users），
无法/不宜做引用检查的列必须在 `EXEMPTIONS` 登记**非空理由**；新增列不登记时，
`tests/unit/test_r10_orphan_coverage_20261130.py` 与本脚本的覆盖闸都会判红（机械防漂移）。

**仍然不是"全库引用完整"**：本脚本只证明了 `CHECKS` 覆盖范围内的活跃行无孤儿；
豁免列（外部单号/多态引用/幂等键）与未建模的自然键不在其内——结论只按输出字面读。

纪律：
  · **只跑 SELECT**——不写库、不改文件、不需要现场恢复（与 `probe_w3_invariants.py` 同款）；
  · 只看 `is_deleted = 0` 的活跃行（软删行留孤儿是历史清理的正常残留，不算缺陷）；
  · 父行按 `id` 存在性判定，**不过滤父表 `is_deleted`**——软删只表示"停用"，行还在，
    引用它不构成断链（真删行才会被检出）；
  · 阈值默认 **0**：任何一条活跃孤儿都是写入口漏了校验，不该"容忍一个比例"。
    真有大扫除需求时用 `--tolerance N` 显式放行，并在巡检记录里写明原因；
  · 哨兵值（如 `audit_logs.actor_id = 0` 表示"系统自动流转"）在检查里显式排除，
    不当作"指向不存在管理员"。

用法：
    .venv/bin/python scripts/probe_orphans.py            # 巡检当前 DB（settings 口径）
    .venv/bin/python scripts/probe_orphans.py --tolerance 5
    .venv/bin/python scripts/probe_orphans.py --self-check   # 注入自证（事务内 + 回滚）

退出码：0 = 全部在阈值内；1 = 有检查超阈值；2 = 连不上库/查询失败/覆盖清单漂移（fail-closed）。
"""

from __future__ import annotations

import importlib
import sys
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text


@dataclass(frozen=True)
class OrphanCheck:
    """一条"子行指向不存在父行"的检查。

    字段 = (检查 id, 子表, 子表列, 父表, 说明[, 父表引用列, 哨兵值])。
    父表引用列默认 `id`（全仓引用形态只有 `id`；保留字段是为将来引用自然键时不必改结构）。
    哨兵值 = 该列允许出现的"非引用"魔法值（当前只有 `audit_logs.actor_id = 0` 的系统态）。
    """

    cid: str
    child: str
    fk: str
    parent: str
    note: str
    parent_col: str = "id"
    sentinel_values: tuple[int, ...] = ()


@dataclass(frozen=True)
class Exemption:
    """登记"看起来像引用、但不能（或不该）按父行存在性巡检"的列 + 理由。"""

    table: str
    column: str
    reason: str


#: 全部检查（R10：穷举 SQLAlchemy 模型里的 `*_id` 与 `*_by` 语义引用列）。
#: 顺序按域分组——先资金/身份，再借还/成长，最后横切表；不按字母排，便于人工核对。
CHECKS: list[OrphanCheck] = [
    # ---------- identity：家长 / 孩子 / 订单 / 退款 / 退会 / 转让 / 评估 / 同意留痕 ----------
    OrphanCheck("CHD-1", "children", "parent_id", "parents", "孩子指向不存在的家长"),
    OrphanCheck("ORD-1", "orders", "parent_id", "parents", "订单指向不存在的家长"),
    OrphanCheck("ORD-2", "orders", "child_id", "children", "订单指向不存在的孩子"),
    OrphanCheck("ORD-3", "orders", "paid_by", "admin_users", "订单收款确认人指向不存在的管理员"),
    OrphanCheck(
        "SV-1",
        "admin_saved_views",
        "admin_id",
        "admin_users",
        "筛选视图指向不存在的管理员（视图永远没人能用到）",
    ),
    OrphanCheck(
        "BMI-1",
        "book_media_import_jobs",
        "actor_id",
        "admin_users",
        "批量导入发起人指向不存在的管理员",
        sentinel_values=(0,),
    ),
    OrphanCheck(
        "REF-1",
        "refund_requests",
        "order_id",
        "orders",
        "退款单指向不存在的订单（按订单号的回调会找不到单）",
    ),
    OrphanCheck("REF-2", "refund_requests", "child_id", "children", "退款单指向不存在的孩子"),
    OrphanCheck("REF-3", "refund_requests", "deposit_id", "deposits", "退款单指向不存在的押金"),
    OrphanCheck(
        "REF-4",
        "refund_requests",
        "withdrawal_id",
        "withdrawal_requests",
        "退款单指向不存在的退会申请（联动结算断链）",
    ),
    OrphanCheck("REF-5", "refund_requests", "reviewed_by", "admin_users", "退款审核人不存在"),
    OrphanCheck(
        "REF-6",
        "refund_requests",
        "source_refund_id",
        "refund_requests",
        "退款单的联动来源单不存在（时间线互链会断）",
    ),
    OrphanCheck("WDR-1", "withdrawal_requests", "child_id", "children", "退会申请指向不存在的孩子"),
    OrphanCheck("WDR-2", "withdrawal_requests", "reviewed_by", "admin_users", "退会审核人不存在"),
    OrphanCheck("TRF-1", "transfer_requests", "source_child_id", "children", "转让转出孩子不存在"),
    OrphanCheck("TRF-2", "transfer_requests", "target_child_id", "children", "转让转入孩子不存在"),
    OrphanCheck("TRF-3", "transfer_requests", "reviewed_by", "admin_users", "转让审核人不存在"),
    OrphanCheck("OBS-1", "observation_reports", "child_id", "children", "评估报告指向不存在的孩子"),
    OrphanCheck("OBS-2", "observation_reports", "uploaded_by", "admin_users", "报告上传人不存在"),
    OrphanCheck("CON-1", "consent_records", "parent_id", "parents", "同意留痕指向不存在的家长"),
    # ---------- billing：押金 / 押金流水 ----------
    OrphanCheck("DPT-1", "deposits", "child_id", "children", "押金指向不存在的孩子"),
    OrphanCheck(
        "DPL-1",
        "deposit_ledgers",
        "deposit_id",
        "deposits",
        "押金流水指向不存在的押金（对账断链）",
    ),
    OrphanCheck(
        "DPL-2",
        "deposit_ledgers",
        "related_copy_id",
        "book_copies",
        "押金流水关联的赔偿副本不存在",
    ),
    OrphanCheck(
        "DPL-3", "deposit_ledgers", "operator_id", "admin_users", "押金流水操作管理员不存在"
    ),
    # ---------- catalog：副本 / 题库 ----------
    OrphanCheck("CPY-1", "book_copies", "book_id", "books", "实体副本指向不存在的书目"),
    OrphanCheck("QST-1", "quiz_questions", "book_id", "books", "测验题指向不存在的书目"),
    # ---------- activity：报名 ----------
    OrphanCheck("ENR-1", "activity_enrollments", "child_id", "children", "报名指向不存在的孩子"),
    OrphanCheck(
        "ENR-2", "activity_enrollments", "activity_id", "activities", "报名指向不存在的活动"
    ),
    OrphanCheck("ENR-3", "activity_enrollments", "order_id", "orders", "报名关联订单不存在"),
    OrphanCheck(
        "ENR-4",
        "activity_enrollments",
        "checked_in_by",
        "admin_users",
        "签到操作管理员不存在",
    ),
    OrphanCheck(
        "SRV-1",
        "activities",
        "series_id",
        "activity_series",
        "常驻场次指向不存在的常驻活动规则（批 308）",
    ),
    OrphanCheck(
        "AVN-1",
        "activity_visitor_enrollments",
        "activity_id",
        "activities",
        "访客报名指向不存在的活动（批 317）",
    ),
    OrphanCheck(
        "AVN-2",
        "activity_visitor_enrollments",
        "checked_in_by",
        "admin_users",
        "访客签到操作管理员不存在（批 317）",
    ),
    # ---------- circulation：借阅（副本与书目是两跳，缺一跳就出现"借了不存在的副本"） ----------
    OrphanCheck("BRW-1", "borrow_records", "child_id", "children", "借阅记录指向不存在的孩子"),
    OrphanCheck("BRW-2", "borrow_records", "copy_id", "book_copies", "借阅记录指向不存在的副本"),
    OrphanCheck("BRW-3", "borrow_records", "book_id", "books", "借阅记录指向不存在的书目"),
    OrphanCheck("BRW-4", "borrow_records", "borrowed_by", "admin_users", "办理借出的馆员不存在"),
    OrphanCheck("BRW-5", "borrow_records", "returned_by", "admin_users", "办理归还的馆员不存在"),
    # ---------- growth：测验 / 词账 / 积分 / 汇总 / 里程碑 / 连击 ----------
    OrphanCheck("QZA-1", "quiz_attempts", "child_id", "children", "测验记录指向不存在的孩子"),
    OrphanCheck("QZA-2", "quiz_attempts", "book_id", "books", "测验记录指向不存在的书目"),
    OrphanCheck("WLD-1", "words_ledgers", "child_id", "children", "词账指向不存在的孩子"),
    OrphanCheck("WLD-2", "words_ledgers", "book_id", "books", "词账指向不存在的书目"),
    OrphanCheck("PTL-1", "point_ledgers", "child_id", "children", "积分流水指向不存在的孩子"),
    OrphanCheck(
        "PTL-2",
        "point_ledgers",
        "related_id",
        "books",
        "积分流水关联对象（单一口径=book_id，见 growth/service.py 全部写点）不存在",
    ),
    OrphanCheck("PTL-3", "point_ledgers", "operator_id", "admin_users", "积分调整管理员不存在"),
    OrphanCheck("GRW-1", "child_growth_states", "child_id", "children", "成长汇总指向不存在的孩子"),
    OrphanCheck("MST-1", "milestone_awards", "child_id", "children", "里程碑记录指向不存在的孩子"),
    OrphanCheck(
        "STR-1", "checkin_streak_awards", "child_id", "children", "连击发奖记录指向不存在的孩子"
    ),
    # ---------- reading：进度 / 打卡 / 预约 / 生词本 / 收藏 ----------
    OrphanCheck("RDP-1", "reading_progress", "child_id", "children", "播放进度指向不存在的孩子"),
    OrphanCheck("RDP-2", "reading_progress", "book_id", "books", "播放进度指向不存在的书目"),
    OrphanCheck(
        "PRT-1", "playback_traces", "parent_id", "parents", "播放诊断轨迹指向不存在的家长（批 325）"
    ),
    OrphanCheck(
        "PRT-2", "playback_traces", "child_id", "children", "播放诊断轨迹指向不存在的孩子（批 325）"
    ),
    OrphanCheck(
        "PRT-3", "playback_traces", "book_id", "books", "播放诊断轨迹指向不存在的书目（批 325）"
    ),
    OrphanCheck("CIN-1", "checkins", "child_id", "children", "打卡指向不存在的孩子"),
    OrphanCheck("CIN-2", "checkins", "book_id", "books", "打卡指向不存在的书目"),
    OrphanCheck("RSV-1", "reservations", "child_id", "children", "预约指向不存在的孩子"),
    OrphanCheck("RSV-2", "reservations", "copy_id", "book_copies", "预约指向不存在的副本"),
    OrphanCheck("RSV-3", "reservations", "book_id", "books", "预约指向不存在的书目"),
    OrphanCheck("VOC-1", "vocabularies", "child_id", "children", "生词本指向不存在的孩子"),
    OrphanCheck("VOC-2", "vocabularies", "book_id", "books", "生词来源书目不存在"),
    OrphanCheck("FAV-1", "favorites", "child_id", "children", "收藏指向不存在的孩子"),
    OrphanCheck("FAV-2", "favorites", "book_id", "books", "收藏指向不存在的书目"),
    # ---------- reading_circle：帖子 / 点赞 / 周榜快照 ----------
    OrphanCheck("PST-1", "circle_posts", "parent_id", "parents", "帖子发布家长不存在"),
    OrphanCheck("PST-2", "circle_posts", "child_id", "children", "帖子成就孩子不存在"),
    OrphanCheck("LIK-1", "circle_likes", "post_id", "circle_posts", "点赞指向不存在的帖子"),
    OrphanCheck("LIK-2", "circle_likes", "parent_id", "parents", "点赞家长不存在"),
    OrphanCheck("LIK-3", "circle_likes", "child_id", "children", "点赞孩子不存在"),
    OrphanCheck(
        "LIK-4",
        "circle_likes",
        "liker_child_id",
        "children",
        "名义快照列 liker_child_id 指向不存在的孩子（fix33 起与 child_id 同值）",
    ),
    OrphanCheck("RNK-1", "circle_rank_snapshots", "child_id", "children", "周榜快照孩子不存在"),
    # ---------- 横切：审计 / 通知 / 死信 / 待办 / 媒体回收站 / 对账 ----------
    OrphanCheck(
        "AUD-1",
        "audit_logs",
        "actor_id",
        "admin_users",
        "审计操作人不存在（0=系统自动流转，已作为哨兵排除）",
        sentinel_values=(0,),
    ),
    OrphanCheck("NTF-1", "notifications", "parent_id", "parents", "通知接收家长不存在"),
    OrphanCheck("NTF-2", "notifications", "child_id", "children", "通知关联孩子不存在"),
    OrphanCheck("DLT-1", "dead_letters", "handled_by", "admin_users", "死信处理人不存在"),
    OrphanCheck(
        "ANF-1", "admin_notifications", "handled_by", "admin_users", "管理待办处理人不存在"
    ),
    OrphanCheck(
        "MTR-1", "media_trash_entries", "actor_id", "admin_users", "媒体回收站操作人不存在"
    ),
    OrphanCheck(
        "MTR-2", "media_trash_entries", "restored_by", "admin_users", "媒体回收站还原人不存在"
    ),
    OrphanCheck(
        "PCR-1", "payment_reconciliations", "actor_id", "admin_users", "对账手动触发人不存在"
    ),
]


#: 豁免清单（R10）：每一列都必须写明**为什么**不能按父行存在性巡检。
#: 判定口径 = "该列不是指向本库某张表的行引用"，或"同一列承载多种父表、无法用单条 JOIN 表达"。
#:
#: 自然键说明（不在 `*_id`/`*_by` 机械枚举内，故不占豁免条目）：
#:   · `children.member_code` 是孩子自身的对外标识（扫码识别），不是指向别的表的引用；
#:   · `orders.order_no` 是订单自身的自然键；它被 `notifications.ref_id` /
#:     `audit_logs.target_id` 以**字符串多态**形式引用，那两列已按多态豁免；
#:   · `withdrawal_requests.active_uniq_key` / `activity_enrollments.active_uniq_key`
#:     是数据库生成列（由 child/activity id 表达式派生），不是独立写入的引用。
EXEMPTIONS: tuple[Exemption, ...] = (
    Exemption(
        "deposit_ledgers",
        "client_request_id",
        "外部幂等键：客户端生成的重试去重值，不是任何表的行引用",
    ),
    Exemption(
        "orders",
        "client_request_id",
        "外部幂等键（P1-04）：客户端下单动作标识，不是任何表的行引用",
    ),
    Exemption(
        "quiz_attempts",
        "client_request_id",
        "外部幂等键（P1-04）：客户端交卷动作标识，不是任何表的行引用",
    ),
    Exemption(
        "orders",
        "transaction_id",
        "外部单号：微信支付交易号（回调幂等键），本库无对应表",
    ),
    Exemption(
        "refund_requests",
        "gateway_refund_id",
        "外部单号：微信退款单号，仅在网关对账时反查，本库无对应表",
    ),
    Exemption(
        "notifications",
        "ref_id",
        "多态字符串引用：父表由 ref_type 决定（订单号/孩子ID/提交号…），单条 JOIN 无法表达",
    ),
    Exemption(
        "admin_notifications",
        "ref_id",
        "多态字符串引用：父表由 ref_type 决定（refund_request/withdrawal_request/child…）",
    ),
    Exemption(
        "audit_logs",
        "target_id",
        "多态字符串引用：父表由 target_type 决定（订单号/孩子ID/配置键…）",
    ),
    Exemption(
        "circle_posts",
        "ref_id",
        "多态整型引用：语义由 card_type 决定（里程碑/测验/连击/书目/日期…），需按类型分支校验",
    ),
    Exemption(
        "playback_traces",
        "session_id",
        "客户端播放会话标识（随机生成，仅用于同会话事件分组与幂等，不是任何表的行引用）",
    ),
)

#: 引用样列的后缀（机械枚举口径）。`*_id` 是行引用；`*_by` 是本项目"操作人=admin_users.id"的
#: 命名约定（paid_by/reviewed_by/uploaded_by/checked_in_by/borrowed_by/returned_by/
#: handled_by/restored_by）——同样是跨表引用，一并纳入防漂移。
REFERENCE_SUFFIXES = ("_id", "_by")


def _join_conditions(c: OrphanCheck) -> tuple[str, str]:
    """返回 (JOIN 条件, 子表过滤条件)，两条 SQL 共用，避免"总数"与"孤儿数"口径漂移。"""
    join = f"LEFT JOIN {c.parent} p ON p.{c.parent_col} = c.{c.fk} "
    where = f"c.is_deleted = 0 AND c.{c.fk} IS NOT NULL"
    # 哨兵逐个用 `<>`：不用 NOT IN（同 NULL 陷阱禁令保持 SQL 形态统一，也便于旧判据逐字校验）
    for value in c.sentinel_values:
        where += f" AND c.{c.fk} <> {value}"
    return join, where


def _orphan_sql(c: OrphanCheck) -> str:
    """孤儿行（LEFT JOIN 比 NOT IN 安全：NOT IN 遇 NULL 会整条判假——静默漏报）。"""
    join, where = _join_conditions(c)
    return (
        f"SELECT c.id, c.{c.fk} FROM {c.child} c {join}"
        f"WHERE {where} AND p.{c.parent_col} IS NULL "
        f"ORDER BY c.id LIMIT 5"
    )


def _orphan_count_sql(c: OrphanCheck) -> str:
    join, where = _join_conditions(c)
    return f"SELECT COUNT(*) FROM {c.child} c {join}WHERE {where} AND p.{c.parent_col} IS NULL"


def _total_sql(c: OrphanCheck) -> str:
    _, where = _join_conditions(c)
    return f"SELECT COUNT(*) FROM {c.child} c WHERE {where}"


def _scan(conn, tolerance: int) -> tuple[int, list[str]]:
    """跑全部检查，返回 (超阈值条数, 失败明细)。"""
    over = 0
    details: list[str] = []
    print(f"{'检查':<7}{'表.列':<34}{'总数':>8}{'孤儿':>8}{'孤儿率':>10}  结论")
    for c in CHECKS:
        total = conn.execute(text(_total_sql(c))).scalar() or 0
        orphans = conn.execute(text(_orphan_count_sql(c))).scalar() or 0
        rows = conn.execute(text(_orphan_sql(c))).fetchall() if orphans else []
        rate = (orphans / total * 100) if total else 0.0
        bad = orphans > tolerance
        if bad:
            over += 1
            details.append(
                f"{c.cid} {c.child}.{c.fk} → {c.parent}：{orphans}/{total} 孤儿（{c.note}）"
            )
            for row in rows[:3]:
                details.append(f"    样本：id={row[0]} {c.fk}={row[1]}")
        print(
            f"{c.cid:<7}{c.child + '.' + c.fk:<34}{total:>8}{orphans:>8}{rate:>9.2f}%  "
            f"{'✗' if bad else '✓'}"
        )
    return over, details


def import_all_models() -> list[str]:
    """导入 `backend/**/*models.py` 全部模块（副作用 = 注册 SQLAlchemy 元数据）。

    用文件扫描而不是手写 import：新增模型文件若没被登记，`reference_columns()` 会自动看见它，
    覆盖判据随即判红——这正是防漂移要的效果。
    """
    root = Path(__file__).resolve().parent.parent / "backend"
    modules: list[str] = []
    for path in sorted(root.rglob("*models.py")):
        module = ".".join(path.relative_to(root.parent).with_suffix("").parts)
        importlib.import_module(module)
        modules.append(module)
    return modules


def reference_columns() -> list[tuple[str, str]]:
    """枚举模型元数据里全部"引用样列"：`*_id` + `*_by`，返回 [(表, 列)]（稳定排序）。"""
    import_all_models()
    from backend.database import Base

    columns: list[tuple[str, str]] = []
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            if column.name.endswith(REFERENCE_SUFFIXES):
                columns.append((table.name, column.name))
    return columns


def covered_columns() -> set[tuple[str, str]]:
    return {(c.child, c.fk) for c in CHECKS}


def exempt_columns() -> set[tuple[str, str]]:
    return {(e.table, e.column) for e in EXEMPTIONS}


def coverage_gaps() -> list[str]:
    """既无检查、也未豁免的引用列（R10 机械防漂移的唯一判据）。"""
    registered = covered_columns() | exempt_columns()
    return [f"{t}.{c}" for t, c in reference_columns() if (t, c) not in registered]


def _coverage_gate() -> int | None:
    """覆盖清单漂移即 fail-closed（返回退出码 2），不带着漏检继续扫。"""
    try:
        gaps = coverage_gaps()
    except Exception as exc:  # noqa: BLE001 —— 元数据都加载不了，巡检结论不可信
        print(f"✗ 无法枚举模型引用列（fail-closed）：{type(exc).__name__}: {exc}")
        return 2
    if gaps:
        print(f"✗ 覆盖清单漂移：{len(gaps)} 个引用列既无检查也未豁免：")
        for gap in gaps:
            print(f"    {gap}")
        print("  处置：在 scripts/probe_orphans.py 的 CHECKS 增检查，或在 EXEMPTIONS 写理由。")
        return 2
    return None


def self_check() -> int:
    """注入自证：造几条真实孤儿（事务内 + 回滚），证明检查真的会变红。

    为什么必须自证：一个永远返回 0 行的巡检脚本看起来和"数据很干净"完全一样——
    这正是本项目历史上最贵的失败模式（"改了检查器没人知道"）。

    R10 起注入组必须包含**本批新加**的列（`children.parent_id`、`book_copies.book_id`、
    `activity_enrollments.activity_id`），新检查同样要证明自己会红。
    """
    from backend.database import engine

    injections = [
        (
            "CHD-1（R10 新增）",
            """
            INSERT INTO children
              (parent_id, name, grade, member_status, create_time, update_time)
            VALUES (-999001, 'SELFTEST-ORPHAN-CHILD', '', 'none', NOW(), NOW())
            """,
            ("CHD-1",),
        ),
        (
            "CPY-1（R10 新增）",
            """
            INSERT INTO book_copies
              (book_id, copy_code, status, create_time, update_time)
            VALUES (-999001, 'SELFTEST-ORPHAN-COPY', 'available', NOW(), NOW())
            """,
            ("CPY-1",),
        ),
        (
            "ENR-1/ENR-2（R10 新增）",
            """
            INSERT INTO activity_enrollments
              (activity_id, child_id, ticket_code, status, created_at, create_time, update_time)
            VALUES (-999001, -999001, 'SELFTEST-ORPHAN-ENR', 'enrolled', NOW(), NOW(), NOW())
            """,
            ("ENR-1", "ENR-2"),
        ),
        (
            "ORD-1/ORD-2",
            """
            INSERT INTO orders
              (order_no, order_type, parent_id, child_id, amount, status, remark,
               create_time, update_time, refund_status)
            VALUES ('SELFTEST-ORPHAN-B55', 'membership', -999001, -999002, 0.01, 'pending',
                    'B5-5 自证注入', NOW(), NOW(), '')
            """,
            ("ORD-1", "ORD-2"),
        ),
        (
            "WLD-1",
            """
            INSERT INTO words_ledgers
              (child_id, book_id, word_count, source, created_at, create_time, update_time)
            VALUES (-999001, -999001, 1, 'selftest', NOW(), NOW(), NOW())
            """,
            ("WLD-1",),
        ),
    ]
    failed: list[str] = []
    with engine.connect() as conn:
        tr = conn.begin()
        try:
            for label, sql, checks in injections:
                conn.execute(text(sql))
                for c in CHECKS:
                    if c.cid not in checks:
                        continue
                    n = conn.execute(text(_orphan_count_sql(c))).scalar() or 0
                    ok = n > 0
                    print(f"{'✓' if ok else '✗'} 注入 {label} → {c.cid} 检出孤儿 {n}")
                    if not ok:
                        failed.append(c.cid)
        finally:
            tr.rollback()
    if failed:
        print(f"FAIL：{len(failed)} 条注入后未检出：{failed}（巡检 SQL 写错）")
        return 1
    print(f"PASS：{len(injections)} 组注入均被检出，且已回滚（库未被修改）✓")
    return 0


def main(argv: list[str]) -> int:
    tolerance = 0
    if "--tolerance" in argv:
        try:
            tolerance = int(argv[argv.index("--tolerance") + 1])
        except (IndexError, ValueError):
            print("--tolerance 需要一个整数")
            return 2

    gate = _coverage_gate()
    if gate is not None:
        return gate

    try:
        from backend.database import engine
    except Exception as exc:  # noqa: BLE001 —— 连不上库属于环境问题，显式报错而非静默
        print(f"✗ 无法加载数据库配置：{exc}")
        return 2

    print(f"===== 孤儿数据巡检（B5-5 / R10 全量覆盖；阈值 {tolerance}）=====")
    try:
        with engine.connect() as conn:
            over, details = _scan(conn, tolerance)
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 巡检执行失败（fail-closed，不当成通过）：{type(exc).__name__}: {exc}")
        return 2

    print()
    if over:
        print(f"✗ {over} 条检查超阈值（tolerance={tolerance}）：")
        for line in details:
            print("  " + line)
        print("  处置：先定位写入口（哪条路径允许父行不存在），再清理孤儿行；")
        print("        连续两轮为 0 后，才考虑把这几列补成真外键。")
        return 1
    print(
        f"✓ 全部 {len(CHECKS)} 条检查在阈值内（覆盖 {len(covered_columns())} 个引用列；"
        f"{len(EXEMPTIONS)} 个豁免列见 EXEMPTIONS）——"
    )
    print("  仅表示上述覆盖范围内无活跃孤儿，**不等于**全库跨表引用完整。")
    return 0


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        gate = _coverage_gate()
        if gate is not None:
            sys.exit(gate)
        sys.exit(self_check())
    sys.exit(main(sys.argv))
