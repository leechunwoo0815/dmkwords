# tests/unit/test_brand_config_20261205.py — B-11：门店与品牌走配置中心
"""外部审查 B-11（P1）：品牌与门店信息硬编码，换店/改电话要改代码发版；门店信息连配置项都没有。

本文件钉住五条口径：
1. 公开接口**不需要登录**（小程序登录页在登录前就要显示馆名）；
2. 值来自配置中心「品牌」分类——改配置后公开接口跟着变（60s 缓存以内）；
3. `configured` 只在"地址或电话至少填一个"时为 true（空串不许装成"已配置"）；
4. 保存走既有 `PUT /configs/{key}` → 审计 `config.update`（谁改的、旧值/新值都留痕）；
5. 种子与后端键表同步（少一个键 = 公开接口永远读空）。
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.admin.brand_router import BRAND_KEYS
from backend.domain.admin.models import AuditLog
from backend.seeds.seed_configs import CONFIG_SEEDS


def _brand(client: TestClient, token: str | None = None) -> dict:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = client.get("/api/miniapp/brand", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _set(client: TestClient, h: dict, key: str, value: str) -> None:
    r = client.put(
        f"/api/admin/configs/{key}", json={"value": value, "reason": "门店与品牌"}, headers=h
    )
    assert r.status_code == 200, r.text


def test_public_brand_needs_no_token(client: TestClient):
    """登录前就要显示馆名：无令牌也必须 200（不是 401/403）。"""
    body = _brand(client)
    assert body["name"] == "DmkWords"
    assert body["configured"] is False, "地址/电话默认都空 → 未配置（前端不显示到店区块）"
    assert body["address"] == "" and body["phone"] == ""


def test_brand_follows_config_center(client: TestClient, admin_headers: dict):
    h = admin_headers
    _set(client, h, "brand_name", "小树英语馆")
    _set(client, h, "store_address", "上海市徐汇区某路 1 号")
    _set(client, h, "store_phone", "021-12345678")

    body = _brand(client)
    assert body["name"] == "小树英语馆", "改配置后公开接口必须跟着变（缓存 ≤60s）"
    assert body["phone"] == "021-12345678"
    assert body["configured"] is True

    # 清空可选文本 = 恢复默认值（默认就是空串）：配置接口不接受空串（全局 min_length=1），
    # 所以"清空"走 POST /configs/{key}/reset —— 不为此放宽全局校验。
    r = client.post("/api/admin/configs/store_address/reset", headers=h)
    assert r.status_code == 200, r.text
    assert _brand(client)["configured"] is True, "还有电话 → 仍算已配置"
    assert client.post("/api/admin/configs/store_phone/reset", headers=h).status_code == 200
    assert _brand(client)["configured"] is False


def test_save_is_audited(client: TestClient, admin_headers: dict):
    h = admin_headers
    _set(client, h, "store_hours", "周二至周日 09:00-20:00")
    with get_session() as db:
        row = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == AuditLog.ACTION_CONFIG_UPDATE,
                AuditLog.target_id == "store_hours",
            )
            .order_by(AuditLog.id.desc())
            .first()
        )
    assert row is not None, "改门店信息必须留痕（复用 config.update 审计）"
    detail = json.loads(row.detail)
    assert detail["new"] == "周二至周日 09:00-20:00"


def test_brand_keys_seeded():
    """种子必须覆盖后端读的每个键（否则公开接口永远读默认值，运营改了也没用）。"""
    seeded = {row[0] for row in CONFIG_SEEDS}
    assert set(BRAND_KEYS) <= seeded, f"种子缺键：{set(BRAND_KEYS) - seeded}"
    types = {row[0]: row[2] for row in CONFIG_SEEDS}
    assert all(types[key] == "string" for key in BRAND_KEYS), "品牌/门店键必须是 string 类型"
    categories = {row[0]: row[3] for row in CONFIG_SEEDS}
    assert all(categories[key] == "品牌" for key in BRAND_KEYS), (
        "全部归到「品牌」分类（配置页可分组）"
    )
