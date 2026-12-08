# backend/domain/identity/consent.py — 隐私政策同意留痕（FEAT-006 / B4-3，2026-11-29）
"""为什么单开一个模块：这是**合规留痕**，不是业务状态（不进 Child/Order 那条锁序，也不需要行锁）。

三条口径（改动先读）：
1. **版本号由服务端说**（`settings.PRIVACY_POLICY_VERSION`）：小程序只负责"上报发生了同意/撤回"，
   不自己判断当前是哪一版。客户端各写一份版本号必然漂移（历史上 `privacy_agreed_version='v2'`
   就散在 login.js 与 app.js 两处）。
2. **只记状态变化**：同 `(parent, version, action)` 连续重复提交不再新增行——否则每次登录都写一行，
   表很快变成日志垃圾，"哪一刻真的同意了新版"反而更难查。
3. **撤回必须留痕**：`withdraw` 是一等公民（PIPL 要求的撤回权）。撤回后 `needs_consent` 仍为 True，
   业务侧据此决定是否拦写操作（当前实现只留痕 + 由小程序引导重新同意；不阻断只读浏览）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from backend.common.exceptions import ValidationError
from backend.config import get_settings
from backend.domain.identity.models import ConsentRecord

ALLOWED_ACTIONS = (ConsentRecord.ACTION_GRANT, ConsentRecord.ACTION_WITHDRAW)
ALLOWED_SOURCES = (
    ConsentRecord.SOURCE_LOGIN,
    ConsentRecord.SOURCE_UPGRADE,
    ConsentRecord.SOURCE_SETTINGS,
)


def policy_version() -> str:
    return (get_settings().PRIVACY_POLICY_VERSION or "").strip() or "v1"


def latest(db: Session, parent_id: int) -> ConsentRecord | None:
    """该家长最近一条留痕（按时间倒序；同秒并发用 id 兜底）。"""
    return (
        db.query(ConsentRecord)
        .filter(ConsentRecord.parent_id == parent_id, ConsentRecord.is_deleted == 0)
        .order_by(ConsentRecord.created_at.desc(), ConsentRecord.id.desc())
        .first()
    )


def record(db: Session, parent_id: int, *, action: str, source: str) -> ConsentRecord:
    """记录一次同意/撤回。**只在状态变化时落行**（返回"当前生效的那一行"）。"""
    act = (action or "").strip()
    src = (source or "").strip() or ConsentRecord.SOURCE_LOGIN
    if act not in ALLOWED_ACTIONS:
        raise ValidationError(f"未知的同意动作：{action}")
    if src not in ALLOWED_SOURCES:
        raise ValidationError(f"未知的同意来源：{source}")

    version = policy_version()
    last = latest(db, parent_id)
    if last is not None and last.action == act and last.policy_version == version:
        # 状态没变：不新增行，但把"最近一次确认"的语义留给调用方（返回旧行）
        return last

    row = ConsentRecord(
        parent_id=parent_id,
        policy_version=version,
        action=act,
        source=src,
    )
    db.add(row)
    db.flush()
    return row


def record_and_commit(db: Session, parent_id: int, *, action: str, source: str) -> ConsentRecord:
    """Router 用的入口：记录 + 提交（`miniapp_router` 里不允许出现 `db.commit()`——
    架构关 Router 零 ORM 纪律）。事务边界仍由服务层掌握，与其它写接口一致。"""
    row = record(db, parent_id, action=action, source=source)
    db.commit()
    return row


def enforced() -> bool:
    """生产态（或显式 `CONSENT_ENFORCE`）才把"未同意"当作拦写判据。

    为什么抽出来（2026-12-08 审计 P1-07）：拦写判据原先只写在鉴权依赖里，端点自己
    判断"这个 GET 会不会写库"时又抄一遍条件——两处必然漂移。判据只留这一份。
    """
    from backend.config import is_production_env

    settings = get_settings()
    return not settings.CONSENT_DISABLE and (
        settings.CONSENT_ENFORCE or is_production_env(settings.APP_ENV)
    )


def write_allowed(db: Session, parent_id: int) -> bool:
    """该家长此刻是否允许"写/处理数据"（未强制环境一律放行，与鉴权依赖同口径）。"""
    if not enforced():
        return True
    return bool(status(db, parent_id)["granted"])


def status(db: Session, parent_id: int) -> dict[str, Any]:
    """当前同意状态（小程序启动/设置页读它决定要不要提示重新同意）。"""
    version = policy_version()
    last = latest(db, parent_id)
    granted = bool(
        last is not None
        and last.action == ConsentRecord.ACTION_GRANT
        and last.policy_version == version
    )
    return {
        "policy_version": version,
        "granted": granted,
        "needs_consent": not granted,
        "latest": (
            None
            if last is None
            else {
                "action": last.action,
                "policy_version": last.policy_version,
                "source": last.source,
                "at": last.created_at.isoformat(timespec="seconds") if last.created_at else None,
            }
        ),
    }
