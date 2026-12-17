# backend/middleware/dashboard_cache.py — 写操作后失效仪表盘缓存（批 290A / P0-05）
"""S660：`invalidate_dashboard_cache()` 原先无生产调用，仪表盘 overview/charts 写后最多滞后 60s。

本服务强制单进程运行（`main._assert_single_process`），缓存为进程内 TTL；任何成功的写请求
（非 GET/HEAD/OPTIONS 且响应 < 400）都可能改变仪表盘统计，统一在这里失效两处缓存。
读请求不失效，60s 内的纯轮询仍命中缓存。
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class DashboardCacheMiddleware(BaseHTTPMiddleware):
    """成功写请求后清 overview + charts 进程内缓存（失败请求不清）。"""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        if request.method in _WRITE_METHODS and response.status_code < 400:
            from backend.domain.admin.service import invalidate_dashboard_cache

            invalidate_dashboard_cache()
        return response
