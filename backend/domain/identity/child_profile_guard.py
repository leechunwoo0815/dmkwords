# backend/domain/identity/child_profile_guard.py — 孩子资料编辑的订单守卫（批 289 补丁）
"""从 `service.py` 抽出的判据（service 已 800 行贴线）：有订单时身份字段锁定的边界。

口径（F7，2026-09-01 + 2026-12-17 用户现场补丁）：
- 有订单：姓名、性别禁改；学籍动态字段（英文名/年级/AR/头像）放开；
- 生日：**只在已填过时锁定**（修改/清空都拒）；从未填过的老会员允许补录一次
  （前端不能只按 has_orders 禁用生日——否则缺生日永远补不上）；
- 守卫判"值变更"而非"字段提交"：全量表单原样回传身份字段不误拦。
"""

from __future__ import annotations

from backend.common.exceptions import ConflictError, ValidationError


def parse_ar_level(raw) -> float:
    """AR 值解析（建档与编辑共用）：必须是数字且非负。"""
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        raise ValidationError("AR 值必须是数字（如 3.5）") from None
    if value < 0:
        raise ValidationError("AR 值不能为负数")
    return value


def normalize_create_ar_level(raw) -> str | None:
    """建档 AR 值：留空 = 未配置；有值统一格式化为一位小数。"""
    if raw is None or not str(raw).strip():
        return None
    return f"{parse_ar_level(raw):.1f}"


def assert_identity_fields_changeable(
    has_orders: bool,
    child,
    *,
    name: str | None = None,
    gender: int | None = None,
    birthday=None,
    clear_birthday: bool = False,
) -> None:
    if not has_orders:
        return
    identity_changed = any(
        f is not None and f != cur for f, cur in ((name, child.name), (gender, child.gender))
    )
    birthday_changed = child.birthday is not None and (
        clear_birthday or (birthday is not None and birthday != child.birthday)
    )
    if identity_changed or birthday_changed:
        raise ConflictError(
            "身份字段（姓名/性别/已填写的生日）已创建订单禁止修改"
            "（未填过的生日可补录一次），英文名/年级/AR 可改"
        )
