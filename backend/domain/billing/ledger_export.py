# backend/domain/billing/ledger_export.py — 押金台账导出（批 289 / X-21）
"""X-21（外部终审 2026-12-06）：押金台账原先没有导出，家长端也只显示最近 20 条。

本模块提供三件事（同一口径，防多处文案/查询漂移）：
1. `ENTRY_LABEL` / `guardian_readable`：押金流水类型标签与**监护人可读说明**
   （家长端押金页、管理端导出「监护人可读版」共用）；
2. `export_deposit_ledgers_excel`：管理端按筛选导出 Excel，两个工作表——
   「押金台账」（管理明细）+「监护人可读版」（给家长核对用的简化列）；上限 1 万行、
   页脚四行（导出人/时间/筛选/行数）；导出留痕由路由层 `record_export` 写
   `deposit.ledger_export`（只记体量，不把内容二次写库）；
3. `ledger_rows` 查询（供导出；只读，按 id 倒序与 `list_by_deposit` 同向）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO
from typing import Any

from sqlalchemy import bindparam, or_, text
from sqlalchemy.orm import Session

from backend.common.exceptions import ValidationError
from backend.common.sql_utils import escape_like

LEDGER_EXPORT_LIMIT = 10000

ENTRY_LABEL = {
    "pay": "缴纳",
    "deduct": "赔偿扣除",
    "supplement": "补缴",
    "refund": "退款",
}

DEPOSIT_STATUS_LABEL = {
    "unpaid": "未缴纳",
    "paid": "已缴纳",
    "partially_deducted": "部分扣除",
    "fully_deducted": "全部扣除",
    "refunding": "退款中",
    "refunded": "已退款",
}


def _money(value: Any) -> str:
    d = value if isinstance(value, Decimal) else Decimal(str(value or "0"))
    return f"{d.quantize(Decimal('0.01')):.2f}"


def guardian_readable(entry) -> str:
    """一条押金流水的监护人可读说明（不暴露内部字段名/管理端术语）。"""
    entry_type = getattr(entry, "entry_type", "")
    amount = _money(getattr(entry, "amount", 0))
    balance = _money(getattr(entry, "balance_after", 0))
    reason = (getattr(entry, "reason", "") or "").strip()
    if entry_type == "deduct":
        base = f"因图书损坏/遗失扣除押金 ￥{amount}"
    elif entry_type == "refund":
        base = f"退还押金 ￥{amount}"
    elif entry_type == "supplement":
        base = f"补缴押金 ￥{amount}"
    elif entry_type == "pay":
        base = f"缴纳押金 ￥{amount}"
    else:
        base = f"押金{ENTRY_LABEL.get(entry_type, entry_type)} ￥{amount}"
    if reason:
        base += f"（{reason}）"
    return f"{base}，余额 ￥{balance}"


def _filters_text(
    *,
    keyword: str | None,
    child_id: int | None,
    status: str | None = None,
    entry_type: str | None,
    date_from: date | None,
    date_to: date | None,
) -> str:
    parts: list[str] = []
    if keyword:
        parts.append(f"关键词={keyword}")
    if child_id:
        parts.append(f"孩子ID={child_id}")
    if status:
        parts.append(f"押金状态={DEPOSIT_STATUS_LABEL.get(status, status)}")
    if entry_type:
        parts.append(f"类型={ENTRY_LABEL.get(entry_type, entry_type)}")
    if date_from or date_to:
        parts.append(f"日期={date_from or '不限'}~{date_to or '不限'}")
    return "；".join(parts) if parts else "全部押金流水"


def ledger_rows(
    db: Session,
    *,
    keyword: str | None = None,
    child_id: int | None = None,
    status: str | None = None,
    entry_type: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
):
    """押金流水查询（只读）：与列表/家长端同口径（软删过滤）。"""
    from backend.domain.billing.models import Deposit, DepositLedger
    from backend.domain.catalog.models import BookCopy
    from backend.domain.identity.models import Child

    if entry_type and entry_type not in ENTRY_LABEL:
        raise ValidationError("流水类型不合法（pay/deduct/supplement/refund）")
    if status and status not in DEPOSIT_STATUS_LABEL:
        raise ValidationError(
            "押金状态不合法（unpaid/paid/partially_deducted/fully_deducted/refunding/refunded）"
        )
    q = (
        db.query(DepositLedger, Child.name, Child.id, BookCopy.copy_code)
        .join(Deposit, Deposit.id == DepositLedger.deposit_id)
        .outerjoin(Child, Child.id == Deposit.child_id)
        .outerjoin(BookCopy, BookCopy.id == DepositLedger.related_copy_id)
        .filter(DepositLedger.is_deleted == 0, Deposit.is_deleted == 0)
    )
    kw = (keyword or "").strip()
    if kw:
        like = f"%{escape_like(kw)}%"
        q = q.filter(
            or_(
                Child.name.like(like, escape="\\"),
                Child.english_name.like(like, escape="\\"),
            )
        )
    if child_id:
        q = q.filter(Deposit.child_id == child_id)
    if status:
        q = q.filter(Deposit.status == status)
    if entry_type:
        q = q.filter(DepositLedger.entry_type == entry_type)
    if date_from:
        q = q.filter(DepositLedger.create_time >= datetime.combine(date_from, time.min))
    if date_to:
        q = q.filter(DepositLedger.create_time <= datetime.combine(date_to, time.max))
    return q


def _admin_names(db: Session, operator_ids: set[int]) -> dict[int, str]:
    """操作管理员显示名（业务域不反向依赖 admin，用只读裸 SQL 取显示名）。"""
    ids = sorted(i for i in operator_ids if i)
    if not ids:
        return {}
    rows = db.execute(
        text(
            "SELECT id, COALESCE(NULLIF(display_name, ''), username) AS name "
            "FROM admin_users WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": ids},
    ).fetchall()
    return {int(r[0]): str(r[1] or "") for r in rows}


@dataclass
class LedgerExportResult:
    content: bytes
    row_count: int
    total: int


def export_deposit_ledgers_excel(
    db: Session,
    operator: str,
    *,
    keyword: str | None = None,
    child_id: int | None = None,
    status: str | None = None,
    entry_type: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> LedgerExportResult:
    """导出押金流水 Excel（双工作表：管理台账 + 监护人可读版）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    from backend.common.export_footer import append_export_footer
    from backend.common.sheet_safety import safe_row
    from backend.domain.billing.models import DepositLedger

    q = ledger_rows(
        db,
        keyword=keyword,
        child_id=child_id,
        status=status,
        entry_type=entry_type,
        date_from=date_from,
        date_to=date_to,
    )
    total = q.count()
    rows = q.order_by(DepositLedger.id.desc()).limit(LEDGER_EXPORT_LIMIT).all()
    operator_ids = {int(ledger.operator_id) for ledger, *_ in rows if ledger.operator_id}
    names = _admin_names(db, operator_ids)
    filters = _filters_text(
        keyword=keyword,
        child_id=child_id,
        status=status,
        entry_type=entry_type,
        date_from=date_from,
        date_to=date_to,
    )

    wb = Workbook()
    ws = wb.active
    ws.title = "押金台账"
    ws.append(
        [
            "流水ID",
            "孩子",
            "类型",
            "发生额（元）",
            "变动后可用余额（元）",
            "事由",
            "关联副本",
            "操作人",
            "时间",
            "监护人可读说明",
        ]
    )
    for cell in ws[1]:
        cell.font = Font(bold=True)
    ws2 = wb.create_sheet("监护人可读版")
    ws2.append(["孩子", "项目", "金额（元）", "变动后余额（元）", "时间", "说明"])
    for cell in ws2[1]:
        cell.font = Font(bold=True)

    for ledger, child_name, _child_id, copy_code in rows:
        created = ledger.create_time.strftime("%Y-%m-%d %H:%M") if ledger.create_time else ""
        label = ENTRY_LABEL.get(ledger.entry_type, ledger.entry_type)
        readable = guardian_readable(ledger)
        ws.append(
            safe_row(
                [
                    ledger.id,
                    child_name or "",
                    label,
                    _money(ledger.amount),
                    _money(ledger.balance_after),
                    ledger.reason or "",
                    copy_code or "",
                    names.get(int(ledger.operator_id), "") if ledger.operator_id else "系统",
                    created,
                    readable,
                ]
            )
        )
        ws2.append(
            safe_row(
                [
                    child_name or "",
                    label,
                    _money(ledger.amount),
                    _money(ledger.balance_after),
                    created,
                    readable,
                ]
            )
        )

    for sheet in (ws, ws2):
        append_export_footer(
            sheet,
            actor_name=operator,
            filters=filters,
            row_count=len(rows),
            total=total,
            limit=LEDGER_EXPORT_LIMIT,
        )

    buf = BytesIO()
    wb.save(buf)
    return LedgerExportResult(content=buf.getvalue(), row_count=len(rows), total=total)
