# backend/common/list_meta.py — 列表硬上限的**诚实信号**（P2-44）
"""列表类接口的"结果已到上限"信号：用**响应头**告知，不改响应体形状。

为什么要它（P2-44，2026-10-20 第八轮大审查）：多处列表接口有**硬上限**
（退款/退会/转让/预约 200、家长订单 50、活动 200/50），但响应体就是裸数组——
管理员看到 200 行会以为"这就是全部"，于是**待审单被漏看**（与 P1-7 同族：
"看起来成功"的截断）。

为什么用响应头而不是包一层 `{items, total}`：
- 这些接口的消费方（管理端 + 小程序）遍布多处，改响应体形状是**破坏性变更**
  （还要同步 OpenAPI 生成的 `schema.d.ts`）；响应头对既有消费方**零影响**；
- 头里给的是"**已达上限**"这个**可判定**的事实（`len(rows) == limit`），不是猜出来的总数——
  语义上不会撒谎（正好等于上限时会提示"可能还有更多"，方向是安全的）。

配套前端：`admin-web/src/api/client.ts` 的 `requestList()` 读这两个头，
`PaintPagination` 显示提示条。
"""

from __future__ import annotations

from fastapi import Response

#: 该列表接口生效的上限
LIST_LIMIT_HEADER = "X-List-Limit"
#: `true` = 返回行数已达上限（**可能**还有更多未返回；请缩小筛选范围）
LIST_TRUNCATED_HEADER = "X-List-Truncated"
#: 当前筛选条件下的**总行数**（P1-7：服务端分页要它才算得出页数与"还有没有下一页"）
LIST_TOTAL_HEADER = "X-Total-Count"


def stamp_list_meta(
    response: Response, *, loaded: int, limit: int, total: int | None = None, offset: int = 0
) -> None:
    """把"上限 / 是否已达上限 /（可选）总行数"写进响应头。

    - 给了 `total`（服务端分页场景）→ `truncated` 由"**本页之后**还有没有行"判定
      （`offset + loaded < total`），这是**精确**结论，不是"可能"。
      ⚠️ **必须传 `offset`**：只比 `loaded < total` 会把"最后一页"也标成截断
      （实测踩过：3 条数据、每页 2 条 → 第 2 页 1 条被误标 true）。
    - 没给 `total` → 退回"返回行数是否已达上限"（`loaded >= limit`）——
      语义是"**可能**还有更多"（正好等于上限时会提示，方向安全）。
    """
    response.headers[LIST_LIMIT_HEADER] = str(limit)
    if total is None:
        response.headers[LIST_TRUNCATED_HEADER] = "true" if loaded >= limit else "false"
        return
    response.headers[LIST_TOTAL_HEADER] = str(total)
    response.headers[LIST_TRUNCATED_HEADER] = "true" if offset + loaded < total else "false"


#: 列表响应头的 **OpenAPI 声明**（B-37，2026-12-05 复审批）。
#:
#: 为什么必须进契约：`stamp_list_meta` 在 15 个端点上写这三个头，但全快照 **0 个端点声明**
#: `responses[].headers` —— 前端读头没有类型、`openapi-typescript` 也生成不出来；
#: 更糟的是**契约门禁看不见**：删/改一个头不会让任何检查变红（系统性静默失效）。
#: 用法：`@router.get(..., responses=LIST_META_RESPONSES)`，与 `stamp_list_meta` 成对出现；
#: `scripts/check_list_meta_contract.py` 会断言"调了 stamp_list_meta 的路由必须带这个参数"。
LIST_META_RESPONSES = {
    200: {
        "headers": {
            "X-List-Limit": {
                "description": "该接口本次生效的单页上限（服务端分页接口为 page_size 夹取后的值）",
                "schema": {"type": "string"},
            },
            "X-List-Truncated": {
                "description": (
                    "true = 本页之后还有行（服务端分页接口为精确判定）；"
                    "未提供 X-Total-Count 的接口表示「返回行数已达上限，可能还有更多」"
                ),
                "schema": {"type": "string", "enum": ["true", "false"]},
            },
            "X-Total-Count": {
                "description": "当前筛选条件下的总行数（仅服务端分页接口提供）",
                "schema": {"type": "string"},
            },
        }
    }
}
