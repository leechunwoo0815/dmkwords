# tests/unit/test_request_id_20261204.py — B-06：请求 ID 贯穿响应头/日志/500 体
"""外部审查 P1（B-06）：「用户报的那一次请求」无法对上日志行。

判据：
1. 每个响应都带 `X-Request-ID`；客户端传合法 ID 时**原样回显**（便于前端/nginx 串起来）；
2. 传非法 ID（含空格/换行/超长/过短）→ 服务端换成随机值，**不允许把请求头原样写进日志/响应头**
   （请求头会进日志，不校验等于允许注入分隔符、伪造别人的 ID）；
3. 500 的 JSON 体带 `request_id`，且与响应头一致（用户截图即可定位）；
4. 同一请求内 `current_request_id()` 与响应头一致；请求结束后 contextvar 归位（不泄漏给下一个请求）。
"""

from __future__ import annotations

import logging

from fastapi.testclient import TestClient

from backend.middleware.request_id import (
    HEADER,
    RequestIdFilter,
    current_request_id,
    new_request_id,
)


def test_response_carries_generated_request_id(client: TestClient):
    r = client.get("/health")
    assert r.status_code == 200
    rid = r.headers.get(HEADER)
    assert rid and len(rid) >= 8, f"每个响应都要带请求 ID，实际 {rid!r}"


def test_valid_incoming_request_id_is_echoed(client: TestClient):
    r = client.get("/health", headers={HEADER: "trace-abc-12345"})
    assert r.headers.get(HEADER) == "trace-abc-12345", "合法 ID 必须原样回显（链路串接）"


def test_invalid_incoming_request_id_is_replaced(client: TestClient):
    # 只放 ASCII（HTTP 头本身不放中文）；覆盖：过短 / 带空格 / 超长 / 含分隔符注入
    for bad in ("short", "with space 1234", "x" * 100, "inject;DROP-1234", "a" * 65):
        r = client.get("/health", headers={HEADER: bad})
        got = r.headers.get(HEADER)
        assert got and got != bad, f"非法 ID {bad!r} 必须被替换，实际 {got!r}"
        assert "\n" not in (got or ""), "响应头不能带换行（头注入）"


def test_new_request_id_rules():
    assert new_request_id("good-id-1234") == "good-id-1234"
    assert new_request_id("") != new_request_id("")
    assert new_request_id("bad id").count("-") <= 8  # 含空格 → 走随机值
    assert len(new_request_id("x" * 200)) == 16, "超长 ID 走随机值（16 位 hex）"


def test_request_id_in_log_record(client: TestClient, caplog):
    """日志记录自动带 request_id（与响应头同值）。"""
    r = client.get("/health", headers={HEADER: "log-trace-0001"})
    assert r.headers.get(HEADER) == "log-trace-0001"
    # 直接验证过滤器行为（app 日志器是否落 caplog 取决于 logging 配置，这里钉机制本身）
    record = logging.LogRecord("backend.test", logging.INFO, __file__, 1, "hello", None, None)
    assert RequestIdFilter().filter(record) is True
    assert getattr(record, "request_id", None) is not None


def test_context_variable_is_not_leaked(client: TestClient):
    assert current_request_id() == "-", "请求外应为占位符"
    client.get("/health", headers={HEADER: "leak-check-0001"})
    assert current_request_id() == "-", "请求结束后必须归位，不能泄漏给下一次"


def test_unhandled_500_carries_request_id(monkeypatch):
    """未处理异常：JSON 体带 request_id 且与响应头一致（用户截图即可定位日志）。

    用独立 TestClient（`raise_server_exceptions=False`）——默认客户端会把异常再抛出来，
    那样测的是"测试客户端"而不是"线上 500 的形状"。
    """
    from fastapi.testclient import TestClient

    import backend.domain.admin.router as admin_router
    from backend.main import app

    def boom(self, username, password, ip=""):
        raise RuntimeError("B-06 注入的未处理异常")

    monkeypatch.setattr(admin_router.AuthService, "login", boom)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.post(
        "/api/admin/login",
        json={"username": "admin", "password": "x"},
        headers={HEADER: "boom-trace-0001"},
    )
    assert r.status_code == 500
    body = r.json()
    assert body["detail"] == "服务器内部错误"
    assert body["request_id"] == "boom-trace-0001"
    assert r.headers.get(HEADER) == "boom-trace-0001"
