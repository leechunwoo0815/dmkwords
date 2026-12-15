# backend/domain/admin/saved_view_service.py — 我的筛选视图（批 279）
"""甲方：同一批筛选条件每天重选。按账号保存"视图"（只存参数，不存结果）。

口径：
- 视图属于**某个账号**：彼此不可见，也不能改别人的；
- 同一页面内名称唯一（软删行不占用）；参数 JSON 上限 2KB（防止存快照/大名单）；
- `is_default` 在页面内唯一：设成默认时把其它视图的默认清掉；
- 应用视图 = 前端把参数填回筛选控件后重新取数，**数据永远最新**。

为什么单独模块：`admin/service.py` 已 700+ 行，且这是独立能力（与配置中心无关）。
"""

from __future__ import annotations

import json

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.domain.admin.models import AdminSavedView
from backend.domain.catalog.audit_events import publish_audit

#: 允许的页面（新增页面时在这里登记，避免写入无意义 page_key）
PAGE_KEYS = {"books", "orders", "children"}

MAX_PARAMS_BYTES = 2048


def _validate(page_key: str, name: str, params: dict) -> tuple[str, str]:
    page = (page_key or "").strip()
    if page not in PAGE_KEYS:
        raise ValidationError(f"不支持的页面：{page_key}")
    text = (name or "").strip()
    if not 1 <= len(text) <= 32:
        raise ValidationError("视图名称需 1–32 个字")
    if not isinstance(params, dict):
        raise ValidationError("筛选参数格式错误")
    if len(json.dumps(params, ensure_ascii=False).encode("utf-8")) > MAX_PARAMS_BYTES:
        raise ValidationError("筛选条件过多，无法保存为视图")
    return page, text


def list_views(db: Session, admin_id: int, page_key: str) -> list[AdminSavedView]:
    return (
        db.query(AdminSavedView)
        .filter(
            AdminSavedView.admin_id == admin_id,
            AdminSavedView.page_key == page_key,
            AdminSavedView.is_deleted == 0,
        )
        .order_by(AdminSavedView.is_default.desc(), AdminSavedView.id.asc())
        .all()
    )


def _get_own(db: Session, admin_id: int, view_id: int) -> AdminSavedView:
    row = (
        db.query(AdminSavedView)
        .filter(
            AdminSavedView.id == view_id,
            AdminSavedView.admin_id == admin_id,
            AdminSavedView.is_deleted == 0,
        )
        .first()
    )
    if row is None:
        raise NotFoundError("视图不存在")
    return row


def _clear_other_defaults(db: Session, admin_id: int, page_key: str, keep_id: int) -> None:
    db.query(AdminSavedView).filter(
        AdminSavedView.admin_id == admin_id,
        AdminSavedView.page_key == page_key,
        AdminSavedView.id != keep_id,
        AdminSavedView.is_default == 1,
        AdminSavedView.is_deleted == 0,
    ).update({AdminSavedView.is_default: 0}, synchronize_session=False)


def create_view(db: Session, admin, page_key: str, name: str, params: dict, is_default: bool):
    page, text = _validate(page_key, name, params)
    dup = (
        db.query(AdminSavedView.id)
        .filter(
            AdminSavedView.admin_id == admin.id,
            AdminSavedView.page_key == page,
            AdminSavedView.name == text,
            AdminSavedView.is_deleted == 0,
        )
        .first()
    )
    if dup:
        raise ConflictError("同名视图已存在")
    row = AdminSavedView(
        admin_id=admin.id,
        page_key=page,
        name=text,
        params_json=json.dumps(params, ensure_ascii=False),
        is_default=1 if is_default else 0,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:
        # 批 285（七维 P2）：同名并发创建在 pre-check 之后撞唯一键 → 409 而非 500
        db.rollback()
        raise ConflictError("同名视图已存在") from exc
    if is_default:
        _clear_other_defaults(db, admin.id, page, row.id)
    publish_audit(
        db,
        admin=admin,
        action="saved_view.create",
        target_type="saved_view",
        target_id=str(row.id),
        detail={"page": page, "name": text, "default": bool(is_default)},
        reason="保存筛选视图",
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("同名视图已存在") from exc
    return row


def update_view(db: Session, admin, view_id: int, *, name=None, params=None, is_default=None):
    row = _get_own(db, admin.id, view_id)
    if name is not None:
        _, text = _validate(row.page_key, name, json.loads(row.params_json or "{}"))
        dup = (
            db.query(AdminSavedView.id)
            .filter(
                AdminSavedView.admin_id == admin.id,
                AdminSavedView.page_key == row.page_key,
                AdminSavedView.name == text,
                AdminSavedView.id != row.id,
                AdminSavedView.is_deleted == 0,
            )
            .first()
        )
        if dup:
            raise ConflictError("同名视图已存在")
        row.name = text
    if params is not None:
        _validate(row.page_key, row.name, params)
        row.params_json = json.dumps(params, ensure_ascii=False)
    if is_default is not None:
        row.is_default = 1 if is_default else 0
        if is_default:
            _clear_other_defaults(db, admin.id, row.page_key, row.id)
    publish_audit(
        db,
        admin=admin,
        action="saved_view.update",
        target_type="saved_view",
        target_id=str(row.id),
        detail={"name": row.name, "default": bool(row.is_default)},
        reason="更新筛选视图",
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("同名视图已存在") from exc
    return row


def delete_view(db: Session, admin, view_id: int) -> None:
    row = _get_own(db, admin.id, view_id)
    # 软删唯一键是 (admin, page, name, is_deleted)：同名“删→重建→再删”会与上一条
    # is_deleted=1 的墓碑撞唯一键（2026-12-11 复验实测 500）。墓碑没有保留价值，
    # 删除前先清掉同名的旧墓碑；当前行再按软删口径留一条。
    db.query(AdminSavedView).filter(
        AdminSavedView.admin_id == admin.id,
        AdminSavedView.page_key == row.page_key,
        AdminSavedView.name == row.name,
        AdminSavedView.is_deleted == 1,
    ).delete(synchronize_session=False)
    row.is_deleted = 1
    row.is_default = 0
    publish_audit(
        db,
        admin=admin,
        action="saved_view.delete",
        target_type="saved_view",
        target_id=str(row.id),
        detail={"page": row.page_key, "name": row.name},
        reason="删除筛选视图",
    )
    db.commit()


def view_payload(row: AdminSavedView) -> dict:
    return {
        "id": row.id,
        "page_key": row.page_key,
        "name": row.name,
        "params": json.loads(row.params_json or "{}"),
        "is_default": bool(row.is_default),
    }
