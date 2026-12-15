# backend/common/config_service.py — 配置中心（全域共用；数值全配置化铁律的执行点）
"""TTL 缓存 + 类型强转 + 变更审计（审计依赖由 admin 域注入回调，避免 common→admin 反向依赖）。"""

from __future__ import annotations

import json
import time

from sqlalchemy.orm import Session

from backend.common.exceptions import NotFoundError, ValidationError
from backend.common.system_models import AuditLog, SystemConfig

# ---------- 配置缓存 ----------
_CACHE_TTL_SECONDS = 60
_config_cache: dict[str, tuple[str, float]] = {}


def _cache_get(key: str) -> str | None:
    entry = _config_cache.get(key)
    if entry is None:
        return None
    value, expires_at = entry
    if time.monotonic() > expires_at:
        _config_cache.pop(key, None)
        return None
    return value


def _cache_set(key: str, value: str) -> None:
    _config_cache[key] = (value, time.monotonic() + _CACHE_TTL_SECONDS)


def invalidate_config_cache(key: str | None = None) -> None:
    if key is None:
        _config_cache.clear()
    else:
        _config_cache.pop(key, None)


class ConfigService:
    def __init__(self, db: Session):
        self.db = db
        self._db = db

    def list_configs(self) -> list[SystemConfig]:
        return (
            self.db.query(SystemConfig)
            .filter(SystemConfig.is_deleted == 0)
            .order_by(SystemConfig.category, SystemConfig.config_key)
            .all()
        )

    def get_value(self, key: str, default: str | None = None) -> str:
        cached = _cache_get(key)
        if cached is not None:
            return cached
        config = (
            self._db.query(SystemConfig)
            .filter(SystemConfig.config_key == key, SystemConfig.is_deleted == 0)
            .first()
        )
        if not config:
            if default is not None:
                return default
            raise NotFoundError(f"配置项不存在: {key}")
        _cache_set(key, config.config_value)
        return config.config_value

    def get_int(self, key: str, default: int | None = None) -> int:
        raw = self.get_value(key, str(default) if default is not None else None)
        return int(raw)

    def update_config(self, admin, key: str, value: str, reason: str) -> SystemConfig:
        config = self._find(key)
        coerced = self._coerce(config.value_type, value, config.config_key)
        self._ensure_in_bounds(config, coerced)
        old_value = config.config_value
        if old_value == coerced:
            raise ValidationError("新值与当前值相同，无需修改")

        self._write(config, admin, coerced, AuditLog.ACTION_CONFIG_UPDATE, reason)
        return config

    def reset_config(self, admin, key: str) -> SystemConfig:
        """恢复默认值（B-02）：独立审计动作，运营能分清"改值"与"恢复默认"。"""
        config = self._find(key)
        default = config.default_value
        # 存量行的默认值理论上在值域内（种子有不变式用例），但历史数据不能假定——
        # 越界默认值宁可 422 也不许写进去（否则"恢复默认"本身成了破坏动作）。
        self._ensure_in_bounds(config, default)
        old_value = config.config_value
        if old_value == default:
            raise ValidationError("当前值已是默认值，无需恢复")

        self._write(config, admin, default, AuditLog.ACTION_CONFIG_RESET, "恢复默认值")
        return config

    def _find(self, key: str) -> SystemConfig:
        config = (
            self._db.query(SystemConfig)
            .filter(SystemConfig.config_key == key, SystemConfig.is_deleted == 0)
            .first()
        )
        if not config:
            raise NotFoundError(f"配置项不存在: {key}")
        return config

    def _write(self, config: SystemConfig, admin, new_value: str, action: str, reason: str) -> None:
        old_value = config.config_value
        config.config_value = new_value
        self._db.flush()
        self._db.add(
            AuditLog(
                actor_id=admin.id,
                actor_name=admin.display_name or admin.username,
                action=action,
                target_type="system_config",
                target_id=config.config_key,
                detail=json.dumps(
                    {"old": old_value, "new": new_value, "value_type": config.value_type},
                    ensure_ascii=False,
                ),
                reason=reason,
            )
        )
        self.db.commit()
        invalidate_config_cache(config.config_key)

    @staticmethod
    def _ensure_in_bounds(config: SystemConfig, coerced: str) -> None:
        """值域校验（B-02）：数值类型必须在 `config_bounds` 的闭区间内，越界 422。

        只对绑定在本表列上的边界做判断——`min_value/max_value` 为空表示该侧不设限
        （历史行尚未回填时不做静默拦截；部署迁移与种子都会回填）。
        """
        if config.value_type not in (SystemConfig.TYPE_INT, SystemConfig.TYPE_FLOAT):
            return
        low = _to_bound(config.min_value)
        high = _to_bound(config.max_value)
        if low is None and high is None:
            return
        number = float(coerced)
        if (low is not None and number < low) or (high is not None and number > high):
            raise ValidationError(
                f"配置 {config.config_key} 允许范围 {_range_text(low, high)}，收到 {coerced}"
            )

    @staticmethod
    def _coerce(value_type: str, value: str, key: str) -> str:
        """按声明类型解析并回写规范字符串；解析失败抛 ValidationError。"""
        if value_type == SystemConfig.TYPE_INT:
            try:
                return str(int(value.strip()))
            except (ValueError, TypeError) as e:
                raise ValidationError(f"配置 {key} 为整数类型，无法解析: {value!r}") from e
        if value_type == SystemConfig.TYPE_FLOAT:
            try:
                return str(float(value.strip()))
            except (ValueError, TypeError) as e:
                raise ValidationError(f"配置 {key} 为数值类型，无法解析: {value!r}") from e
        if value_type == SystemConfig.TYPE_BOOL:
            normalized = value.strip().lower()
            if normalized in ("true", "1", "yes", "on"):
                return "true"
            if normalized in ("false", "0", "no", "off"):
                return "false"
            raise ValidationError(f"配置 {key} 为布尔类型，仅接受 true/false: {value!r}")
        return value.strip()


def _to_bound(raw: str | None) -> float | None:
    """列里的边界（字符串存储）→ float；空/脏值按"该侧不设限"处理。"""
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):  # pragma: no cover - 只在手改库造成脏值时发生
        return None


def _range_text(low: float | None, high: float | None) -> str:
    def _fmt(value: float) -> str:
        return str(int(value)) if float(value).is_integer() else str(value)

    left = "" if low is None else _fmt(low)
    right = "" if high is None else _fmt(high)
    return f"{left}–{right}"
