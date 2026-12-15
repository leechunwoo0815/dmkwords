# backend/domain/admin/brand_router.py — 门店与品牌（B-11，2026-12-05）
"""公开读接口：小程序登录页/首页底部需要馆名与门店信息，**登录前**就要显示 → 不带令牌。

为什么挂在 admin 域：这 6 个值是**运营可改的配置**（`system_configs`，分类「品牌」），
配置中心的读写/审计/缓存都在 admin 域；小程序侧只消费，不拥有。
值走 `ConfigService`（60s TTL 缓存）：改完 ≤1 分钟生效，不需要重启后端、更不需要发版。

诚实地空：地址/电话/营业时间**空 = 未填**，原样返回空串（不填"暂无"占位），
`configured` 只有"地址或电话至少填了一个"才为 true —— 前端据此决定显示不显示到店区块。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from backend.common.base_schema import BaseSchema
from backend.common.cache_headers import PUBLIC_CACHE_RESPONSES, PUBLIC_MAX_AGE_60
from backend.common.config_service import ConfigService
from backend.database import get_db

router = APIRouter(tags=["brand"])

#: 品牌/门店配置键（与 `backend/seeds/seed_configs.py` 的「品牌」分类一一对应）
KEY_BRAND_NAME = "brand_name"
KEY_BRAND_SUBTITLE = "brand_subtitle"
KEY_STORE_NAME = "store_name"
KEY_STORE_ADDRESS = "store_address"
KEY_STORE_PHONE = "store_phone"
KEY_STORE_HOURS = "store_hours"

BRAND_KEYS = (
    KEY_BRAND_NAME,
    KEY_BRAND_SUBTITLE,
    KEY_STORE_NAME,
    KEY_STORE_ADDRESS,
    KEY_STORE_PHONE,
    KEY_STORE_HOURS,
)


class BrandResponse(BaseSchema):
    name: str
    subtitle: str
    store_name: str
    address: str = ""
    phone: str = ""
    hours: str = ""
    #: 地址或电话至少一个非空（前端据此显示"到店服务"区块，不拿空串渲染成"—"）
    configured: bool = False


@router.get("/brand", response_model=BrandResponse, responses=PUBLIC_CACHE_RESPONSES)
def get_brand(response: Response, db: Session = Depends(get_db)):
    """小程序读品牌与门店信息（**无需登录**）。

    B-43（批 273）：公开、无身份差异、值本身有 60s 配置缓存 → 下发
    `Cache-Control: public, max-age=60`，让端上与共享缓存挡掉重复请求。
    """
    response.headers["Cache-Control"] = PUBLIC_MAX_AGE_60
    cfg = ConfigService(db)
    address = cfg.get_value(KEY_STORE_ADDRESS, "")
    phone = cfg.get_value(KEY_STORE_PHONE, "")
    return BrandResponse(
        name=cfg.get_value(KEY_BRAND_NAME, "DmkWords"),
        subtitle=cfg.get_value(KEY_BRAND_SUBTITLE, ""),
        store_name=cfg.get_value(KEY_STORE_NAME, ""),
        address=address,
        phone=phone,
        hours=cfg.get_value(KEY_STORE_HOURS, ""),
        configured=bool(address.strip() or phone.strip()),
    )
