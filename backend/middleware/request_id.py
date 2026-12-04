# backend/middleware/request_id.py — 请求 ID 贯穿（B-06，2026-12-04）
"""外部审查 P1（B-06）：日志里无法把"用户报的那一次请求"定位到具体日志行。

为什么需要它：生产出问题时的典型对话是"我刚点退款报错了"——没有请求 ID 就只能按时间戳在
几千行日志里猜。本模块给每个请求一个 ID（客户端可通过 `X-Request-ID` 传入，运维/前端可透传），
做三件事：
1. 放进 `contextvars`，**所有日志记录**自动带这个 ID（`RequestIdFilter` 注入 record 字段）；
2. 回写到响应头 `X-Request-ID`，浏览器/小程序面板上能直接看到并回传给我们；
3. 500 响应体附 `request_id`（`detail` 仍是人话，另加字段），用户截图就能定位。

安全边界：客户端传的 ID 只接受 `[A-Za-z0-9._-]{8,64}`，其它一律换成服务端生成的随机值——
请求头会被写进日志，不校验等于允许往日志里注入分隔符/伪造他人 ID。
"""

from __future__ import annotations

import contextvars
import logging
import re
import uuid

from starlette.middleware.base import BaseHTTPMiddleware

HEADER = "X-Request-ID"
_PATTERN = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


def current_request_id() -> str:
    """当前请求 ID（不在请求上下文里时为 `-`）。"""
    return _request_id.get()


def new_request_id(incoming: str = "") -> str:
    """取客户端 ID（合法时）或生成一个新的。"""
    candidate = (incoming or "").strip()
    return candidate if _PATTERN.match(candidate) else uuid.uuid4().hex[:16]


class RequestIdFilter(logging.Filter):
    """给每条日志记录补 `request_id`（没有就填 `-`，保证格式化串永不 KeyError）。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", None):
            record.request_id = _request_id.get()
        return True


class RequestIdMiddleware(BaseHTTPMiddleware):
    """生成/透传请求 ID，写 contextvar + 响应头。"""

    async def dispatch(self, request, call_next):
        rid = new_request_id(request.headers.get(HEADER, ""))
        # 同时挂到 request.state：异常路径上 contextvar 已 reset，而 500 处理器拿到的是
        # 同一个 Request 对象，只有 state 能跨过 ServerErrorMiddleware 这一层（实测形状）。
        request.state.request_id = rid
        token = _request_id.set(rid)
        try:
            response = await call_next(request)
        finally:
            # reset 放在 finally：异常路径也不能把 ID 泄漏给下一个请求（同一 context 复用）
            _request_id.reset(token)
        response.headers[HEADER] = rid
        return response


class RequestIdFormatter(logging.Formatter):
    """缺失 `request_id` 时自动补（比"保证所有 record 都有"更可靠）。

    踩过的坑：过滤器挂在 **logger** 上只对"该 logger 自己打的记录"生效，子 logger 的记录
    经 propagate 到达 handler 时**不经过**祖先 logger 的过滤器——于是格式串里的
    `%(request_id)s` 在 httpx/uvicorn 这类子 logger 上直接 KeyError（实测）。
    """

    def format(self, record: logging.LogRecord) -> str:
        if not getattr(record, "request_id", None):
            record.request_id = _request_id.get()
        return super().format(record)


def install_request_id_logging(fmt: str | None = None) -> None:
    """把请求 ID 装到**根 handler** 上（幂等）。

    两个动作：
    1. handler 级过滤器：给经过根 handler 的所有记录补 `request_id`；
    2. 若 handler 的格式串含 `%(request_id)s`，换成 `RequestIdFormatter`（兜底防 KeyError）。
    """
    root = logging.getLogger()
    for handler in root.handlers:
        if not any(isinstance(f, RequestIdFilter) for f in handler.filters):
            handler.addFilter(RequestIdFilter())
        current = handler.formatter
        fmt_string = getattr(current, "_fmt", None)
        if isinstance(current, logging.Formatter) and fmt_string and "%(request_id)s" in fmt_string:
            handler.setFormatter(RequestIdFormatter(fmt_string, current.datefmt))
