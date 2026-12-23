# backend/domain/admin/file_manager_service.py — 运维「文件管理」页的只读盘点 + 安全清理
"""为什么单开：媒体体检（`media_service`）只回答"有没有孤儿"，运维要在同一页看清
"服务器上到底有哪些文件、多大、谁在用、能不能清"。本模块只做**只读盘点**与
**临时文件清理**，不动任何在用文件。

安全边界（与 media_service 同一套口径）：
- 业务文件只允许 `uploads/` 下的相对路径（`norm_rel` + `is_within`）；
- 系统文件（词典库/备份/前端产物/日志）**只读展示**，没有删除入口；
- 清理只针对 `uploads/.tmp-upload` 里**超龄**的转码临时文件（默认 60 分钟）。
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from backend.common.media_paths import TRASH_DIRNAME, is_within, norm_rel
from backend.config import get_settings
from backend.domain.admin.media_service import REFERENCE_SPECS

#: 业务媒体分类（key, 中文名, 前缀）。`book_cover` 需要排除 `cover/activity/`。
CATEGORIES: tuple[tuple[str, str, str], ...] = (
    ("book_cover", "书目封面", "cover/"),
    ("activity_cover", "活动封面", "cover/activity/"),
    ("book_audio", "书目音频", "book_audio/"),
    ("activity_detail", "活动图文配图", "activity_detail/"),
    ("voucher", "收款凭证", "voucher/"),
    ("observation", "评估报告图", "observation/"),
    ("circle", "阅读圈卡片", "circle/"),
    ("report", "周报/月报", "reports/"),
)
CATEGORY_LABEL = {k: label for k, label, _p in CATEGORIES}
TRASH_CATEGORY = "trash"
TMP_DIRNAME = ".tmp-upload"
TMP_MIN_AGE_MINUTES = 60

#: 图片/音频预览（其余类型只给下载）
_PREVIEW_IMAGE = {".jpg", ".jpeg", ".png", ".webp"}
_PREVIEW_AUDIO = {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".flac"}


def category_of(rel: str) -> str | None:
    """相对路径 → 分类 key（未知返回 None，不猜）。"""
    rel = norm_rel(rel)
    if rel.startswith(TRASH_DIRNAME + "/"):
        return TRASH_CATEGORY
    if rel.startswith("cover/activity/") or rel.startswith("cover/activity_series/"):
        return "activity_cover"
    for key, _label, prefix in CATEGORIES:
        if key == "book_cover":
            continue
        if rel.startswith(prefix):
            return key
    if rel.startswith("cover/"):
        return "book_cover"
    return None


def _project_root() -> str:
    # uploads 的上一级就是部署根（/opt/dmkwords 或本地仓库根）
    return os.path.dirname(os.path.abspath(get_settings().UPLOADS_DIR))


def _stat(path: str) -> tuple[int, str]:
    try:
        st = os.stat(path)
        return int(st.st_size), datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return 0, ""


def _tree_size(path: str) -> tuple[int, int]:
    """(文件数, 字节数)；无权限/不存在返回 (0, 0)。"""
    files = 0
    size = 0
    if not os.path.isdir(path):
        return 0, 0
    try:
        for dirpath, _dirnames, filenames in os.walk(path):
            for fn in filenames:
                files += 1
                size += _file_size(os.path.join(dirpath, fn))
    except OSError:
        return files, size
    return files, size


def _file_size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _owner_label(spec, obj) -> str:
    for attr in ("title", "name", "order_no", "book_code"):
        value = getattr(obj, attr, None)
        if value:
            return str(value)[:60]
    return f"#{getattr(obj, 'id', '')}"


def reference_map(db: Session) -> dict[str, dict]:
    """被业务引用的路径 → {kind, owner}（用于列表标注"谁在用"）。

    口径与体检一致：`REFERENCE_SPECS` 是唯一来源；软删行的引用也算在用。
    """
    out: dict[str, dict] = {}
    for spec in REFERENCE_SPECS:
        for obj in db.query(spec.model).all():
            value = getattr(obj, spec.attr, None)
            if not value:
                continue
            paths: list[str] = []
            if spec.kind == "scalar":
                paths = [str(value)]
            elif spec.kind == "json_list":
                try:
                    paths = [str(x) for x in json.loads(value) if x]
                except (TypeError, ValueError):
                    paths = []
            elif spec.kind == "json_blocks":
                try:
                    paths = [
                        str(b["path"])
                        for b in json.loads(value)
                        if isinstance(b, dict) and b.get("path")
                    ]
                except (TypeError, ValueError):
                    paths = []
            for rel in paths:
                out[norm_rel(rel)] = {"kind": spec.label, "owner": _owner_label(spec, obj)}
    return out


class FileManagerService:
    def __init__(self, db: Session):
        self.db = db

    def _root(self) -> str:
        return os.path.abspath(get_settings().UPLOADS_DIR)

    # ---------- 总览 ----------

    def storage_overview(self) -> dict:
        root = self._root()
        uploads_files, uploads_bytes = _tree_size(root)
        # 回收站与临时目录单独计量（避免混进业务分类）
        trash_files, trash_bytes = _tree_size(os.path.join(root, TRASH_DIRNAME))
        tmp_files, tmp_bytes = _tree_size(os.path.join(root, TMP_DIRNAME))

        per_category: dict[str, list[int]] = {k: [0, 0] for k, _l, _p in CATEGORIES}
        if os.path.isdir(root):
            for dirpath, dirnames, filenames in os.walk(root):
                if dirpath == root:
                    dirnames[:] = [d for d in dirnames if d not in (TRASH_DIRNAME, TMP_DIRNAME)]
                for fn in filenames:
                    full = os.path.join(dirpath, fn)
                    rel = norm_rel(os.path.relpath(full, root))
                    key = category_of(rel)
                    if key in per_category:
                        per_category[key][0] += 1
                        per_category[key][1] += _file_size(full)

        project = _project_root()
        dist = os.path.join(project, "admin-web", "dist")
        dist_files, dist_bytes = _tree_size(dist)
        dist_backups = []
        admin_web = os.path.join(project, "admin-web")
        if os.path.isdir(admin_web):
            for name in sorted(os.listdir(admin_web), reverse=True):
                if name.startswith("dist.bak-"):
                    path = os.path.join(admin_web, name)
                    size, mtime = _stat_dir(path)
                    dist_backups.append({"name": name, "bytes": size, "mtime": mtime})

        backups = os.path.join(project, "backups")
        backup_rows = []
        for name in ("binlog", "weekly", "releases"):
            size, _m = _stat_dir(os.path.join(backups, name))
            backup_rows.append({"name": name, "bytes": size, "mtime": ""})
        full_dumps = []
        if os.path.isdir(backups):
            for name in sorted(os.listdir(backups), reverse=True):
                if name.startswith("dmkwords_full_") and name.endswith(".sql.gz"):
                    size, mtime = _stat(os.path.join(backups, name))
                    full_dumps.append({"name": name, "bytes": size, "mtime": mtime})
                    if len(full_dumps) >= 5:
                        break
        releases = []
        rel_dir = os.path.join(backups, "releases")
        if os.path.isdir(rel_dir):
            for name in sorted(os.listdir(rel_dir), reverse=True)[:8]:
                size, mtime = _stat_dir(os.path.join(rel_dir, name))
                releases.append({"name": name, "bytes": size, "mtime": mtime})

        dictionary = os.path.join(project, "data", "ecdict.db")
        dict_bytes, dict_mtime = _stat(dictionary)

        logs_dir = "/www/wwwlogs"
        logs_readable = os.access(logs_dir, os.R_OK | os.X_OK)
        logs_files, logs_bytes = _tree_size(logs_dir) if logs_readable else (0, 0)

        usage = shutil.disk_usage(root if os.path.isdir(root) else project)

        return {
            "uploads": {
                "files": uploads_files,
                "bytes": uploads_bytes,
                "categories": [
                    {
                        "key": k,
                        "label": label,
                        "files": per_category[k][0],
                        "bytes": per_category[k][1],
                    }
                    for k, label, _p in CATEGORIES
                ],
                "trash": {"files": trash_files, "bytes": trash_bytes},
                "tmp": {"files": tmp_files, "bytes": tmp_bytes},
            },
            "dist": {"files": dist_files, "bytes": dist_bytes, "backups": dist_backups},
            "backups": {
                "root": backups,
                "dirs": backup_rows,
                "full_dumps": full_dumps,
                "releases": releases,
            },
            "dictionary": {"path": dictionary, "bytes": dict_bytes, "mtime": dict_mtime},
            "logs": {
                "path": logs_dir,
                "readable": logs_readable,
                "files": logs_files,
                "bytes": logs_bytes,
            },
            "disk": {
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
            },
        }

    # ---------- 文件列表 ----------

    def list_files(
        self,
        *,
        category: str = "",
        keyword: str = "",
        status: str = "",
        page: int = 1,
        page_size: int = 50,
    ) -> dict:
        root = self._root()
        refs = reference_map(self.db)
        trash_ids: dict[str, int] = {}
        if category == TRASH_CATEGORY:
            from backend.domain.admin.media_models import MediaTrashEntry

            for entry in (
                self.db.query(MediaTrashEntry)
                .filter(MediaTrashEntry.state == MediaTrashEntry.STATE_TRASHED)
                .all()
            ):
                # P2（2026-12-04 验收实测）：台账记的是**原路径**（`rel_path`，如 `voucher/x.jpg`），
                # 而磁盘 walk 出来的 rel 是 `.trash/<批次>/<原路径>`——原先直接拿原路径当键，
                # 与 walk 出的串永不相等 → `trash_entry_id` 恒 null，前端「还原」按钮永不渲染
                # （实测 239/239 全 null）。键按**磁盘上的真实位置**拼，历史形态（rel_path 已带
                # `.trash/` 前缀）保留两条兜底，避免老数据再次指不到。
                orig = norm_rel(entry.rel_path)
                batch = (entry.batch or "").strip()
                if orig.startswith(TRASH_DIRNAME + "/"):
                    trash_ids.setdefault(orig, entry.id)
                    continue
                if batch:
                    trash_ids[f"{TRASH_DIRNAME}/{batch}/{orig}"] = entry.id
                trash_ids.setdefault(TRASH_DIRNAME + "/" + orig, entry.id)

        items: list[dict] = []
        if os.path.isdir(root):
            for dirpath, dirnames, filenames in os.walk(root):
                if dirpath == root:
                    if category == TRASH_CATEGORY:
                        dirnames[:] = [d for d in dirnames if d == TRASH_DIRNAME]
                    else:
                        dirnames[:] = [d for d in dirnames if d not in (TRASH_DIRNAME, TMP_DIRNAME)]
                for fn in filenames:
                    full = os.path.join(dirpath, fn)
                    rel = norm_rel(os.path.relpath(full, root))
                    key = category_of(rel)
                    if not key:
                        continue
                    if category and key != category:
                        continue
                    ref = refs.get(rel)
                    if status == "in_use" and not ref:
                        continue
                    if status == "orphan" and (ref or key == TRASH_CATEGORY):
                        continue
                    if keyword:
                        hay = f"{rel} {ref['owner'] if ref else ''}".lower()
                        if keyword.lower() not in hay:
                            continue
                    size, mtime = _stat(full)
                    ext = os.path.splitext(fn)[1].lower()
                    items.append(
                        {
                            "rel_path": rel,
                            "name": fn,
                            "category": key,
                            "category_label": CATEGORY_LABEL.get(key, "回收站"),
                            "bytes": size,
                            "mtime": mtime,
                            "ext": ext,
                            "kind": "image"
                            if ext in _PREVIEW_IMAGE
                            else ("audio" if ext in _PREVIEW_AUDIO else "other"),
                            "referenced": bool(ref),
                            "owner": ref["owner"] if ref else "",
                            "owner_kind": ref["kind"] if ref else "",
                            "previewable": ext in _PREVIEW_IMAGE or ext in _PREVIEW_AUDIO,
                            "trash_entry_id": trash_ids.get(rel),
                        }
                    )
        items.sort(key=lambda x: (x["mtime"], x["rel_path"]), reverse=True)
        total = len(items)
        page = max(1, page)
        page_size = min(max(1, page_size), 200)
        start = (page - 1) * page_size
        return {
            "items": items[start : start + page_size],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    # ---------- 临时文件清理 ----------

    def clean_tmp(self, admin, min_age_minutes: int = TMP_MIN_AGE_MINUTES) -> dict:
        """删 `uploads/.tmp-upload` 里超龄的转码临时文件（只删该目录、只删文件）。"""
        from backend.domain.catalog.audit_events import publish_audit

        tmp_root = os.path.join(self._root(), TMP_DIRNAME)
        cutoff = datetime.now() - timedelta(minutes=min_age_minutes)
        removed = 0
        freed = 0
        if os.path.isdir(tmp_root):
            for fn in os.listdir(tmp_root):
                full = os.path.join(tmp_root, fn)
                if not os.path.isfile(full) or not is_within(tmp_root, full):
                    continue
                try:
                    mtime = datetime.fromtimestamp(os.path.getmtime(full))
                except OSError:
                    continue
                if mtime > cutoff:
                    continue
                size = _file_size(full)
                try:
                    os.remove(full)
                except OSError:
                    continue
                removed += 1
                freed += size
        publish_audit(
            self.db,
            admin=admin,
            action="media.tmp_clean",
            target_type="media",
            target_id="tmp-upload",
            detail={"removed": removed, "bytes": freed, "min_age_minutes": min_age_minutes},
        )
        self.db.commit()
        return {"removed": removed, "bytes": freed, "min_age_minutes": min_age_minutes}


def _stat_dir(path: str) -> tuple[int, str]:
    size, _f = _tree_size(path)
    try:
        mtime = datetime.fromtimestamp(os.stat(path).st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        mtime = ""
    return size, mtime
