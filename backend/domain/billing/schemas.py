"""billing 域 schemas。

押金账户/流水响应模型沿用 router 内联惯例（F 系列四件套模板）；
B5-8b（管理端响应契约）新增的模型放这里。
"""

from __future__ import annotations

from backend.common.base_schema import BaseSchema


class DepositOrderCreatedResponse(BaseSchema):
    """押金/补缴订单创建回执（首缴与补缴同形状：订单 id/单号/金额/状态）。"""

    order_id: int
    order_no: str
    amount: str
    status: str
