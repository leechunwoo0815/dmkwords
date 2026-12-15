# backend/domain/identity/refund_ops_router.py — 押金退款两个"补救出口"（X-03/X-04，2026-12-06）
"""从 `identity/router.py` 抽出：该文件已 800 行红线（god file 禁止）。

两个出口都只给超管、都要求原因（进审计）：
- `POST /refund-requests/{request_id}/abandon`：执行失败的**押金**退款单可废弃（钱没出去 → 押金复位）；
- `POST /children/{child_id}/deposit-refund/reissue`：押金退款被拒后重新发起（原先只能写 SQL）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.domain.identity.schemas import (
    DepositRefundReissueRequest,
    DepositRefundReissueResponse,
    RefundAbandonRequest,
    RefundAbandonResponse,
)
from backend.domain.identity.wm10_service import RefundService
from backend.middleware.admin_rbac import require_super_admin

router = APIRouter(tags=["identity"])


@router.post("/refund-requests/{request_id}/abandon", response_model=RefundAbandonResponse)
def admin_refund_abandon(
    request_id: int,
    body: RefundAbandonRequest,
    admin: Any = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """废弃「执行失败」的押金退款单（X-04）：钱没出去 → 押金复位、聚合收口。"""
    return RefundService(db).abandon(admin, request_id, body.reason)


@router.post(
    "/children/{child_id}/deposit-refund/reissue", response_model=DepositRefundReissueResponse
)
def admin_reissue_deposit_refund(
    child_id: int,
    body: DepositRefundReissueRequest,
    admin: Any = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """超管重新发起押金退款（X-03）。

    押金退款单被拒后押金回 `paid`、单子 `rejected` 终态、孩子已退会——原先再没有任何入口
    能把钱退给家长（只能写 SQL）。本端点按与自动联动同一套规则重建一张新单（原因必填 + 审计）。
    """
    from backend.domain.identity.deposit_refund_link import reissue_deposit_refund

    rr = reissue_deposit_refund(db, admin, child_id, body.reason)
    return {"id": rr.id, "status": rr.status, "amount": str(rr.amount), "child_id": rr.child_id}
