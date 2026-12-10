# backend/domain/identity/member_export.py — 会员资料待补名单导出（批 278）
"""甲方现场：「资料缺失」有数字，但运营没法把名单拿走去线下补。

口径与列表筛选**同源**（生日或性别未填 = 资料缺失）：
- 只导未归档、未删除的孩子；
- 列：孩子 / 家长 / 手机号 / 年级 / 缺项（缺生日 / 缺性别 / 两项都缺）；
- 页脚四行（导出人/时间/筛选/行数）+ 审计 `child.export_incomplete`。
"""

from __future__ import annotations

from io import BytesIO

from sqlalchemy.orm import Session

EXPORT_LIMIT = 5000


def export_incomplete_profiles(db: Session, operator: str) -> tuple[bytes, int]:
    """导出「资料缺失」名单（xlsx 字节流 + 行数）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    from backend.common.export_footer import append_export_footer
    from backend.common.sheet_safety import safe_row
    from backend.domain.identity.member_reads import children_query
    from backend.domain.identity.models import Child, Parent

    q = children_query(db, missing_profile=True).add_columns(Parent.name, Parent.phone)
    q = q.filter(Child.is_deleted == 0)
    total = q.count()
    rows = q.order_by(Child.id.desc()).limit(EXPORT_LIMIT).all()

    wb = Workbook()
    ws = wb.active
    ws.title = "资料待补"
    ws.append(["孩子", "家长", "手机号", "年级", "缺项"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for child, parent_name, parent_phone in rows:
        missing = []
        if not child.birthday:
            missing.append("生日")
        if child.gender is None:
            missing.append("性别")
        ws.append(
            safe_row(
                [
                    child.name,
                    parent_name or "",
                    parent_phone or "",
                    child.grade or "",
                    "缺" + "、".join(missing) if missing else "",
                ]
            )
        )
    append_export_footer(
        ws,
        actor_name=operator,
        filters="资料缺失（生日或性别未填，不含已归档）",
        row_count=len(rows),
        total=total,
        limit=EXPORT_LIMIT,
    )
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue(), total
