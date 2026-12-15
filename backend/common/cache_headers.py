# backend/common/cache_headers.py — 公开/半公开 JSON 端点的缓存口径（B-43，批 273）
"""为什么单独一处：`Cache-Control` 一个字面量写错（少 `private`、多 `public`）就是**串号风险**，
散在各端点会各自漂移。这里只放"口径 + 凭证判定 + OpenAPI 声明"三样，端点只管调用。

口径：
- **无身份差异**的公开 GET → `public, max-age=60`（60s 与 `ConfigService` 的 TTL 同量级）；
- **带凭证时个性化**的 GET → 带凭证 `private, max-age=60` + `Vary: Authorization`，
  游客 `public, max-age=60`。`public` 的响应进共享缓存后可能被复用给登录请求，
  所以必须同时声明 `Vary`，否则个性化内容会被游客结果顶掉（方向是"少给了个性化"，
  但仍然是不诚实的结果）。

为什么不在这里做服务端缓存：运营位接口缓存已于批 270 前评估"维持不加"
（量级恒定、无压测数据），本模块**只加响应头**，不引入第二套缓存层。
"""

from __future__ import annotations

from starlette.requests import Request

#: 公开、无身份差异的短缓存（秒级与配置中心 TTL 对齐）
PUBLIC_MAX_AGE_60 = "public, max-age=60"
#: 带凭证才能拿到的个性化内容：端上/浏览器可缓存，**共享缓存不得存**
PRIVATE_MAX_AGE_60 = "private, max-age=60"
#: 凭证出现在 query 里的键名（`<img>`/`<audio>` 带不了 Authorization 头）
AUTH_QUERY_KEYS = ("token", "ticket")


def request_has_credentials(request: Request) -> bool:
    """请求是否带凭证（Authorization 头或 `?token=` / `?ticket=`）。

    **单一实现**：`backend/middleware/media_cache.py` 复用本函数判断 `public` / `private`
    （它与这里判的是同一件事，分两份迟早一边改一边漏）。
    """
    if request.headers.get("authorization", "").startswith("Bearer "):
        return True
    return any(key in request.query_params for key in AUTH_QUERY_KEYS)


#: 只需 `Cache-Control` 的端点（无身份差异）——用法 `responses=PUBLIC_CACHE_RESPONSES`
PUBLIC_CACHE_RESPONSES = {
    200: {
        "headers": {
            "Cache-Control": {
                "description": "公开短缓存：`public, max-age=60`（无身份差异，可被共享缓存保存）",
                "schema": {"type": "string"},
            }
        }
    }
}

#: 随凭证个性化的端点——`Cache-Control` 按凭证切换，且必须带 `Vary`
VARY_CACHE_RESPONSES = {
    200: {
        "headers": {
            "Cache-Control": {
                "description": (
                    "按凭证切换：游客 `public, max-age=60`；带 Authorization "
                    "`private, max-age=60`（个性化内容，共享缓存不得保存）"
                ),
                "schema": {"type": "string"},
            },
            "Vary": {
                "description": "固定为 `Authorization`：防止共享缓存把游客结果复用给登录请求",
                "schema": {"type": "string"},
            },
        }
    }
}
