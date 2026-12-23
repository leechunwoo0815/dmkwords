# backend/tasks/wechat_cert_task.py — 微信平台证书轮换任务（从 registry.py 拆出，控 800 行）
"""微信平台证书有效期约 1 年，到期后回调验签全部失败（钱照收、单不认——最坏的一种故障）。

非微信支付通道（mock / 未开线上支付）→ 0，纯 no-op。
"刷不到"与"不用刷"必须分开：证书缺失、或 30 天内到期而刷新失败 → 抛错，
让任务在看板上变红，而不是安静地返回 0。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session


def refresh_wechat_cert(db: Session) -> int:
    from backend.common.async_utils import run_coro
    from backend.config import get_settings

    settings = get_settings()
    if not settings.PAYMENT_ENABLED:
        return 0
    if settings.PAYMENT_PROVIDER.strip().lower() != "wechat":
        return 0
    from backend.integrations.wechat.pay_v3 import WeChatPayV3

    gateway = WeChatPayV3()
    if run_coro(gateway.refresh_platform_cert()):
        return 1
    cert = getattr(gateway, "platform_cert", None)
    if cert is None:
        raise RuntimeError(
            "微信平台证书缺失且自动下载失败——回调验签会全部失败"
            "（检查 WECHAT_PRIVATE_KEY_PATH / WECHAT_API_KEY_V3 / 服务器出网）"
        )
    expiry = cert.not_valid_after
    now = datetime.now(expiry.tzinfo) if expiry.tzinfo else datetime.now()
    if expiry <= now + timedelta(days=30):
        raise RuntimeError(
            f"微信平台证书将于 {expiry} 到期而自动轮换未成功——请人工下载新证书并更新配置"
        )
    return 0
