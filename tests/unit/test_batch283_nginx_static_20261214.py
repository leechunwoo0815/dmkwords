# tests/unit/test_batch283_nginx_static_20261214.py — 批 283（七维 P1-4/P1-5 + 两项 P2）
"""钉住生产静态站的仓库侧事实（真正上线仍需更新 vhost 后部署）：

1. `/assets/` 缺失必须 404（不许回 index.html）、哈希资源 immutable；
2. `/index.html` no-cache；
3. 任何自带 `add_header` 的 location 必须 include 安全头片段（nginx 继承规则）；
4. 模板与生产口径一致（1g/900s），两份模板不许漂移；
5. 管理端 API `Cache-Control: no-store`；ticket 查询参数进日志脱敏。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TEMPLATES = [
    Path("deploy/nginx/dmkwords.conf.template"),
    Path("nginx/nginx/dmkwords.conf.template"),
]
SNIPPET = Path("deploy/nginx/security-headers.conf")
INCLUDE = "include /etc/nginx/snippets/dmkwords-security.conf;"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def test_two_templates_are_identical():
    a, b = (_read(p) for p in TEMPLATES)
    assert a == b, "deploy/nginx 与 nginx/nginx 两份模板必须逐字节一致（防漂移）"


@pytest.mark.parametrize("path", TEMPLATES)
def test_assets_location_404_and_immutable(path: Path):
    s = _read(path)
    m = re.search(r"location /assets/ \{(?P<body>.*?)\n    \}", s, re.S)
    assert m, "必须存在 location /assets/"
    body = m.group("body")
    assert "try_files $uri =404;" in body, "缺失静态资源必须 404，不能回落 index.html（P1-5）"
    assert "Cache-Control" in body and "immutable" in body, "哈希资源必须长缓存 immutable"
    assert INCLUDE in body, "自带 add_header 的 location 必须 include 安全头片段（否则丢 XFO/CSP）"


@pytest.mark.parametrize("path", TEMPLATES)
def test_index_no_cache_and_security_include(path: Path):
    s = _read(path)
    m = re.search(r"location = /index\.html \{(?P<body>.*?)\n    \}", s, re.S)
    assert m, "必须存在 location = /index.html"
    body = m.group("body")
    assert "no-cache" in body, "index.html 必须 no-cache，防旧 index 引已删除 hash"
    assert INCLUDE in body


@pytest.mark.parametrize("path", TEMPLATES)
def test_body_size_and_timeouts_match_production(path: Path):
    s = _read(path)
    assert "client_max_body_size 1g;" in s, "模板必须与生产一致 1g（旧 200m 会让大音频上传失败）"
    # 生产是全局 120s + 音频专用 900s；模板不能把全局放宽成 900s
    assert "proxy_read_timeout   120s;" in s
    assert "proxy_send_timeout   120s;" in s
    assert "location ~ ^/api/admin/books/[0-9]+/audio$" in s
    audio = re.search(
        r"location ~ \^/api/admin/books/\[0-9\]\+/audio\$ \{(?P<body>.*?)\n    \}", s, re.S
    )
    assert audio and "proxy_read_timeout 900s;" in audio.group("body")


@pytest.mark.parametrize("path", TEMPLATES)
def test_miniapp_audio_range_location_passthrough(path: Path):
    """批 329：小程序音频 location 必须关缓存并透传 Range/If-Range（生产全局 proxy_cache 会剥 Range）。"""
    s = _read(path)
    m = re.search(
        r"location ~ \^/api/miniapp/books/\[0-9\]\+/audio\$ \{(?P<body>.*?)\n    \}", s, re.S
    )
    assert m, "必须存在小程序音频 Range 透传 location"
    body = m.group("body")
    assert "proxy_cache off;" in body
    assert "proxy_pass_request_headers on;" in body
    assert "proxy_set_header Range $http_range;" in body
    assert "proxy_set_header If-Range $http_if_range;" in body
    assert "proxy_read_timeout 120s;" in body
    for header in (
        "Host $host",
        "X-Real-IP $remote_addr",
        "X-Forwarded-For $remote_addr",
        "X-Forwarded-Proto $scheme",
    ):
        assert f"proxy_set_header {header};" in body, f"音频 location 缺代理头：{header}"


def test_security_snippet_has_all_headers():
    s = _read(SNIPPET)
    for header in (
        "X-Content-Type-Options",
        "X-Frame-Options",
        "Content-Security-Policy",
        "Strict-Transport-Security",
        "frame-ancestors 'none'",
    ):
        assert header in s, f"安全头片段缺 {header}"


def test_every_add_header_location_includes_snippet():
    """nginx 继承规则：location 只要有自己的 add_header，服务器级全部失效。"""
    for path in TEMPLATES:
        s = _read(path)
        for m in re.finditer(r"location [^{]+\{(?P<body>.*?)\n    \}", s, re.S):
            body = m.group("body")
            if "add_header" in body:
                assert INCLUDE in body, (
                    f"{path} 的 location 写了 add_header 但没 include 安全头片段：{m.group(0)[:60]}"
                )


def test_deploy_script_verifies_static_site():
    s = Path("scripts/deploy.sh").read_text(encoding="utf-8")
    for needle in (
        "x-frame-options",
        "content-security-policy",
        "strict-transport-security",
        "no-cache",
        "__dmk_missing__",
        "immutable",
    ):
        assert needle in s, f"deploy.sh 缺静态站校验：{needle}"


def test_admin_api_no_store_header(client):
    """管理端 API 一律 no-store（401 也要带，错误响应同样可能被缓存）。"""
    r = client.get("/api/admin/saved-views?page_key=books")
    assert r.status_code == 401
    assert r.headers.get("cache-control") == "no-store"


def test_log_redaction_includes_media_ticket():
    from backend.common.log_redaction import redact_sensitive

    out = redact_sensitive("GET /api/media/file?ticket=abc123&x=1")
    assert "abc123" not in out
    assert "ticket=[REDACTED]" in out
