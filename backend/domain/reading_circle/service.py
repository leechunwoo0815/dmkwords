# backend/domain/reading_circle/service.py — 阅读圈家长端服务（WM14-A）
"""核心规则（FEAT-084 / PRD §7.5）：
- 权限红线：只能晒自己孩子的成就（伪造 ref_id → 422）；
- 防滥用：同一成就**同时至多一条活跃帖**（ix_circle_post_achievement 普通索引 +
  本文件 is_deleted=0 查重——删除即恢复晒权）+ 每日限晒 2 帖
  （配置 circle_daily_post_limit，按孩子计）+ 帖子不可编辑（card_data 快照冻结）；
- 点赞：**一孩一赞**（post_id+child_id 唯一，软删复活同 FavoriteService 先例；
  fix33 起社交主体=孩子，兄弟可各赞各的，家长不再参与），
  like_count 原子 UPDATE（禁读改写——并发红线），like 同事务发通知 scene=circle.liked；
- 删除权：家长删自己的帖（软删）；超管删任意帖必填原因（admin_service）。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.common.config_service import ConfigService
from backend.common.exceptions import NotFoundError, ValidationError
from backend.common.notification_models import Notification
from backend.common.notifications import SCENE_CIRCLE_LIKED, NotificationService
from backend.common.ttl_cache import TtlCache
from backend.domain.identity.models import Child, Parent
from backend.domain.reading_circle import card_engine
from backend.domain.reading_circle.models import CircleLike, CirclePost
from backend.domain.reading_circle.repository import CirclePostRepository

#: 社区横幅（本周全馆共读词数 / 在坚持的孩子数）的缓存 TTL（P2-40，2026-10-20 第八轮）。
#:
#: 为什么能缓存（三条判据都满足，见 `common/ttl_cache.py`）：① 它是**全馆周聚合**，
#: 随词账流水线性增长（12 万流水实测单次 8~20ms，且是全表级聚合）；② 它在
#: **信息流每个请求**上都会重算（`list_posts` → `_banner()`）；③ 它是展示型统计，
#: 60 秒陈旧对用户无感（口径仍与周榜同源，见 `_banner` docstring）。
BANNER_TTL_SECONDS = 60.0
_banner_cache = TtlCache(BANNER_TTL_SECONDS, name="circle.banner")


def invalidate_banner_cache() -> None:
    """清横幅缓存（测试夹具用；数据变更后要立刻看到新值也走这里）。"""
    _banner_cache.clear()


def _display_name(child: Child) -> str:
    """孩子英文名兜底（榜单口径 R-317/318）。"""
    return child.english_name or f"小朋友{child.id:03d}"


#: 馆长赞的合成头像墙条目（fix34d）——child_id=0 为哨兵（无对应 Child 行），
#: 前端凭 is_admin 换成 `/icons/special/gm_*` 的金光馆长头像 + 鎏金冠冕框。
ADMIN_LIKER = {
    "child_id": 0,
    "name": "馆长",
    "avatar": None,
    "level": "GM",
    "is_admin": True,
}


def _parent_display(parent: Parent) -> str:
    """家长署名（WM14-B/Q11 清偿）：display_name（如「Tommy妈妈」）优先，
    空则回退真实姓名。**三消费端必须走这里**：信息流署名 / 管理端列表 / 被赞通知文案
    ——新增显示字段枚举全部消费端（媒体消费点清单化同款纪律）。"""
    return (parent.display_name or "").strip() or parent.name


class CircleService:
    def __init__(self, db: Session):
        self.db = db

    # ---------- 可晒成就库 ----------

    def my_cards(self, child: Child) -> dict:
        """孩子全部可晒成就（已达成未晒 + 已晒分组）。"""
        achievements = card_engine.enumerate_cards(self.db, child)
        shared_rows = CirclePostRepository(self.db).list_by_child(child.id)
        shared_keys = {(r.card_type, r.ref_id) for r in shared_rows}
        available, shared = [], []
        for c in achievements:
            c["label"] = card_engine.CARD_TYPE_LABELS[c["card_type"]]
            if (c["card_type"], c["ref_id"]) in shared_keys:
                shared.append(c)
            else:
                available.append(c)
        return {"available": available, "shared": shared}

    # ---------- 晒卡 ----------

    def create_post(self, parent: Parent, child: Child, card_type: str, ref_id: int) -> dict:
        # ① 成就归属（伪造 ref_id 晒他人孩子成就 → 422）
        card_data = card_engine.assemble_card_data(self.db, child, card_type, ref_id)

        # ② 同成就同时至多一条活跃帖（Q9 裁决：删除即恢复晒权——家长误删可重晒、
        # 超管删也不永久封死）。MySQL 无部分索引故走普通索引 + is_deleted=0 查重
        # （同 BorrowRecord 副本先例）；并发双击竞态可容忍：无资金风险、日限 2 帖
        # 封顶、超管可删。
        existing = (
            self.db.query(CirclePost)
            .filter(
                CirclePost.child_id == child.id,
                CirclePost.card_type == card_type,
                CirclePost.ref_id == ref_id,
                CirclePost.is_deleted == 0,
            )
            .first()
        )
        if existing:
            raise ValidationError("该成就已晒过（删除原帖后可重新晒）")

        # ③ 每日限晒（当日 0 点起按孩子计数）
        # 时区口径（Q7 裁决）：业务时区 = Asia/Shanghai，依赖部署时区锚定
        # （dev 本机与生产 compose TZ 均 +8:00，docs/20 §二）——此处用 naive 本地
        # 时间；跨零点窗口由 now().date() 天然满足；禁 datetime.utcnow()（混用
        # aware/naive 会重现 T20a 撞车）
        limit = int(ConfigService(self.db).get_value("circle_daily_post_limit"))
        today_start = datetime.combine(datetime.now().date(), datetime.min.time())
        today_count = (
            self.db.query(func.count(CirclePost.id))
            .filter(
                CirclePost.child_id == child.id,
                CirclePost.created_at >= today_start,
                CirclePost.is_deleted == 0,
            )
            .scalar()
            or 0
        )
        if today_count >= limit:
            raise ValidationError(f"今日已晒 {today_count} 帖，每日限晒 {limit} 帖，明天再来吧")

        # ④ 渲染卡片图 + 落帖（card_data 快照冻结）
        from backend.common.file_storage import generated_jpeg_quality

        rendered = card_engine.render_card(  # WM15-R2：双规格（含字大图 + 无字缩略图）
            card_data, jpeg_quality=generated_jpeg_quality(self.db)
        )
        post = CirclePost(
            parent_id=parent.id,
            child_id=child.id,
            card_type=card_type,
            ref_id=ref_id,
            card_data=card_engine.card_data_json(card_data),
            image_path=rendered["image_path"],
            thumb_path=rendered["thumb_path"],
        )
        self.db.add(post)
        try:
            self.db.commit()
        except Exception:
            # 2026-12-08 审计 P2-05：渲染已经落盘，DB 提交失败时这两张图就没人引用了。
            # 先滚回事务，再把本次新增的文件删掉（删不掉也无害：cleanup_uploads 会兜底）。
            self.db.rollback()
            import os

            from backend.config import get_settings

            root = os.path.abspath(get_settings().UPLOADS_DIR)
            for rel in (rendered.get("image_path"), rendered.get("thumb_path")):
                if not rel:
                    continue
                full = os.path.abspath(os.path.join(root, rel))
                if full.startswith(root + os.sep) and os.path.isfile(full):
                    try:
                        os.remove(full)
                    except OSError:
                        pass
            raise
        return {
            "post_id": post.id,
            "card_type": card_type,
            "image_url": f"/api/miniapp/circle/posts/{post.id}/image",
        }

    # ---------- 信息流 ----------

    def list_posts(
        self, viewer: Parent, page: int = 1, page_size: int = 10, child_id: int | None = None
    ) -> dict:
        """时间倒序真分页 + 置顶帖置首（一条）。

        `child_id` = 观看方**当前选中的孩子**（fix33 R2：liked_by_me 按孩子算，
        兄弟之间互不串味）；不传则 liked_by_me 全 false（未选孩子的浏览态）。
        """
        base = self.db.query(CirclePost).filter(CirclePost.is_deleted == 0)
        total = base.count()

        # 置顶槽：取最新一条置顶帖（Q8 自愈——脏数据出现多条置顶时，其余置顶帖
        # 回落普通流按时间序显示，不再被 is_pinned==0 过滤静默丢帖）
        # P2-38（第八轮审查）：原先 `.all()` 把**全部**置顶帖捞进内存再取 [0]——
        # 配合新增索引 `ix_circle_posts_is_deleted_pinned_created_at` 改成 `.first()`：
        # 计划从"扫 29,932 行命中 0 条"变成 `ref=const,const` 扫 1 行（6 万帖实测 46ms → 0.4ms）。
        # 语义不变：Q8 自愈仍只看"最新一条置顶"，其余置顶帖回落普通流。
        pinned = (
            self.db.query(CirclePost)
            .filter(CirclePost.is_deleted == 0, CirclePost.is_pinned == 1)
            .order_by(CirclePost.created_at.desc(), CirclePost.id.desc())
            .first()
        )
        exclude_id = pinned.id if pinned else 0

        q = (
            self.db.query(CirclePost)
            .filter(CirclePost.is_deleted == 0, CirclePost.id != exclude_id)
            .order_by(CirclePost.created_at.desc(), CirclePost.id.desc())
        )
        pin_offset = 1 if pinned else 0
        if page == 1:
            rows = q.limit(max(0, page_size - pin_offset)).all()
            if pinned:
                rows = [pinned, *rows]
        else:
            rows = q.offset((page - 1) * page_size - pin_offset).limit(page_size).all()

        likers = self._likers_map([r.id for r in rows])
        levels = self._levels_map([r.child_id for r in rows])
        children, parents = self._name_maps(rows)
        liked_ids = self._liked_map([r.id for r in rows], child_id)
        items = [
            self._post_view(r, viewer.id, likers, child_id, levels, children, parents, liked_ids)
            for r in rows
        ]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "has_next": page * page_size < total,
            "banner": self._banner(),
        }

    def _banner(self) -> dict:
        """社区横幅（WM14-B）：本周全馆共读词数 + 在坚持的孩子数。

        计数同源：口径与周榜完全一致（LeaderboardService.period_entries——
        active_only 且在会、words>0），禁在此另写聚合（计数同源第 8 案预防）。

        P2-40（2026-10-20 第八轮）：结果进 `_banner_cache`（TTL 60 秒）。原先**每个信息流
        请求**都重算一次全馆周聚合（随流水线性增长）；横幅是展示型统计，秒级陈旧无感。
        口径未变——缓存的仍是 `period_entries` 的同一份结果（不是第二套算法）。
        """

        def _compute() -> dict:
            from backend.domain.growth.board_service import LeaderboardService

            today = datetime.now().date()
            monday = today - timedelta(days=today.weekday())
            entries = LeaderboardService(self.db).period_entries(
                datetime.combine(monday, datetime.min.time())
            )
            return {"words": sum(e["words"] for e in entries), "kids": len(entries)}

        return _banner_cache.get_or_compute("week", _compute)

    def _name_maps(self, rows: list[CirclePost]) -> tuple[dict[int, Child], dict[int, Parent]]:
        """发帖孩子/家长**批查**（P2-3，2026-10-11 审查）。

        原先 `_post_view` 每帖 2 条 SELECT（孩子 + 家长），10 帖页 = 22 条；与
        `_likers_map` / `_levels_map` 同款"一次查映射"（本模块既有纪律）。
        """
        child_ids = {r.child_id for r in rows if r.child_id}
        parent_ids = {r.parent_id for r in rows if r.parent_id}
        children = (
            {
                c.id: c
                for c in self.db.query(Child)
                .filter(Child.id.in_(child_ids), Child.is_deleted == 0)
                .all()
            }
            if child_ids
            else {}
        )
        parents = (
            {
                p.id: p
                for p in self.db.query(Parent)
                .filter(Parent.id.in_(parent_ids), Parent.is_deleted == 0)
                .all()
            }
            if parent_ids
            else {}
        )
        return children, parents

    def _liked_map(self, post_ids: list[int], viewer_child_id: int | None) -> set[int]:
        """观看方当前孩子点过赞的帖子集合（批查；原先每帖一条 COUNT，10 帖 10 条）。"""
        from backend.domain.reading_circle.models import CircleLike

        if not post_ids or not viewer_child_id:
            return set()
        rows = (
            self.db.query(CircleLike.post_id)
            .filter(
                CircleLike.post_id.in_(post_ids),
                CircleLike.child_id == viewer_child_id,
                CircleLike.is_deleted == 0,
            )
            .all()
        )
        return {pid for (pid,) in rows}

    def _levels_map(self, child_ids: list[int]) -> dict[int, str]:
        """发帖孩子等级（fix34 R4 头像框数据面）——**批查，不在 _post_view 里逐条查**（禁 N+1）。"""
        from backend.domain.growth.service import levels_map

        return levels_map(self.db, child_ids)

    def _likers_map(self, post_ids: list[int], limit: int | None = None) -> dict[int, list]:
        """点赞头像墙（批查，禁 N+1）：按社交主体 child_id 关联（fix33 R2）。
        按点赞先后 id 升序；含等级（fix34 R4 头像框数据面）。

        fix34d：**馆长排第一**。馆长的赞只落在 `CirclePost.admin_liked`（不建 CircleLike 行），
        所以此处按 admin_liked 合成一个条目（is_admin=True）——前端据此换成
        「金光馆长头像 + 鎏金冠冕框」，孩子点赞墙不再"只见数字不见人"。

        2026-11-06（产品口径）：信息流默认返回**全部**点赞（前端每行 8 个、自动换行）。
        目标规模 ≤100 会员，单页 10 帖最多约千行，可接受；若用户量增长，调用方可传
        `limit=` 恢复 SQL 层窗口限量（`limit=None` 才是全量）。
        """
        from backend.domain.growth.service import levels_map
        from backend.domain.reading_circle.models import CircleLike

        if not post_ids:
            return {}
        out: dict[int, list] = {}
        admin_ids = [
            pid
            for (pid,) in self.db.query(CirclePost.id)
            .filter(CirclePost.id.in_(post_ids), CirclePost.admin_liked == 1)
            .all()
        ]
        for pid in admin_ids:
            out.setdefault(pid, []).append(dict(ADMIN_LIKER))

        if limit is None:
            rows = (
                self.db.query(CircleLike.post_id, Child.id, Child.english_name, Child.avatar)
                .join(Child, Child.id == CircleLike.child_id)
                .filter(
                    CircleLike.post_id.in_(post_ids),
                    CircleLike.is_deleted == 0,
                    Child.is_deleted == 0,
                )
                .order_by(CircleLike.post_id.asc(), CircleLike.id.asc())
                .all()
            )
        else:
            # 限量分支（其它调用方显式传 limit 时）：SQL 层窗口函数只取每帖前 limit 条，
            # 不把热帖的全部点赞行拉回 Python（P3 性能族 2026-10-22）。
            from sqlalchemy import func as _func
            from sqlalchemy import select as _select

            sub = (
                _select(
                    CircleLike.post_id.label("post_id"),
                    Child.id.label("child_id"),
                    Child.english_name.label("english_name"),
                    Child.avatar.label("avatar"),
                    _func.row_number()
                    .over(partition_by=CircleLike.post_id, order_by=CircleLike.id.asc())
                    .label("rn"),
                )
                .join(Child, Child.id == CircleLike.child_id)
                .where(
                    CircleLike.post_id.in_(post_ids),
                    CircleLike.is_deleted == 0,
                    Child.is_deleted == 0,
                )
                .subquery()
            )
            rows = (
                self.db.query(sub.c.post_id, sub.c.child_id, sub.c.english_name, sub.c.avatar)
                .filter(sub.c.rn <= limit)
                .order_by(sub.c.post_id, sub.c.rn)
                .all()
            )

        lv = levels_map(self.db, [cid for _, cid, _, _ in rows])
        # X-02：点赞头像墙同样带真实英文名/头像 —— 演示会话一并脱敏（同一出口，不另开分支）
        from backend.domain.identity.demo_mask import avatar_if_demo, name_if_demo

        for pid, cid, en, av in rows:
            bucket = out.setdefault(pid, [])
            if limit is not None and len(bucket) >= limit:
                continue
            bucket.append(
                {
                    "child_id": cid,
                    "name": name_if_demo(self.db, en or f"小朋友{cid:03d}"),
                    "avatar": avatar_if_demo(self.db, av),
                    "level": lv.get(cid, "A"),
                    "is_admin": False,  # 形状统一（馆长那条为 True，前端一处判断）
                }
            )
        return out

    @staticmethod
    def _card_fields(post: CirclePost) -> tuple[str, str]:
        """从冻结的 card_data 快照取原生渲染文本（WM15-R1：文字脱离图片原生化）。"""
        try:
            d = json.loads(post.card_data or "{}")
        except (ValueError, TypeError):
            return "", ""
        return str(d.get("title", "")), str(d.get("value_label", ""))

    def _post_view(
        self,
        post: CirclePost,
        viewer_parent_id: int,
        likers: dict[int, list] | None = None,
        viewer_child_id: int | None = None,
        levels: dict[int, str] | None = None,
        children: dict[int, Child] | None = None,
        parents: dict[int, Parent] | None = None,
        liked_ids: set[int] | None = None,
    ) -> dict:
        # P2-3（2026-10-11）：列表路径传入批查结果（`children`/`parents`/`liked_ids`），
        # 单帖路径（详情）不传则回退单条查询——语义不变，只是不再 10 帖 22 条。
        if children is None or parents is None:
            child = (
                self.db.query(Child)
                .filter(Child.id == post.child_id, Child.is_deleted == 0)
                .first()
            )
            parent = (
                self.db.query(Parent)
                .filter(Parent.id == post.parent_id, Parent.is_deleted == 0)
                .first()
            )
        else:
            child = children.get(post.child_id)
            parent = parents.get(post.parent_id)
        # liked_by_me 按**观看方当前孩子**判定（fix33 R2）；未选孩子 → false
        liked = False
        if viewer_child_id:
            if liked_ids is not None:
                liked = post.id in liked_ids
            else:
                liked = bool(
                    self.db.query(func.count(CircleLike.id))
                    .filter(
                        CircleLike.post_id == post.id,
                        CircleLike.child_id == viewer_child_id,
                        CircleLike.is_deleted == 0,
                    )
                    .scalar()
                )
        title, subtitle = self._card_fields(post)
        # X-02（2026-12-06 终审 P0）：演示会话下的信息流同样脱敏——演示 token 无凭据签发，
        # 若帖子带真实英文名/头像，匿名者仍可逐页翻看全馆儿童。姓名打码、头像不下发。
        from backend.domain.identity.demo_mask import avatar_if_demo, name_if_demo

        return {
            "id": post.id,
            "child_id": post.child_id,
            "parent_name": name_if_demo(self.db, _parent_display(parent)) if parent else "",
            "child_name": name_if_demo(self.db, _display_name(child)) if child else "",
            "avatar": avatar_if_demo(self.db, child.avatar if child else None),
            # fix34 R4：等级头像框数据面（前端按等级映射档位；批查注入，缺失兜底 A）
            "level": (levels or {}).get(post.child_id, "A"),
            "card_type": post.card_type,
            "card_type_label": card_engine.CARD_TYPE_LABELS.get(post.card_type, post.card_type),
            "title": title,
            "subtitle": subtitle,
            "image_url": f"/api/miniapp/circle/posts/{post.id}/image",
            "thumb_url": f"/api/miniapp/circle/posts/{post.id}/thumb",
            "likers": (likers or {}).get(post.id, []),
            "like_count": post.like_count,
            "liked_by_me": liked,
            "admin_liked": bool(post.admin_liked),
            "is_pinned": bool(post.is_pinned),
            "is_mine": post.parent_id == viewer_parent_id,
            "created_at": post.created_at.strftime("%Y-%m-%d %H:%M") if post.created_at else "",
        }

    # ---------- 点赞 ----------

    def like(self, parent: Parent, post_id: int, child: Child) -> dict:
        """点赞（fix33 R2：社交主体=孩子，必传）。

        一孩一赞：同一孩子重复点赞幂等；兄弟各赞各的（唯一索引 (post_id, child_id)）。
        软删行复活（同 FavoriteService B5 先例——唯一索引不含 is_deleted）。
        fix44 R1：**不自赞**——同家长名下任意孩子都不许赞自家帖（与下方通知排除同口径）。
        """
        post = (
            self.db.query(CirclePost)
            .filter(CirclePost.id == post_id, CirclePost.is_deleted == 0)
            .first()
        )
        if not post:
            raise NotFoundError("帖子不存在")
        # N1：产品语义「不自赞」。前端已把自家帖的点赞钮置灰，此处兜底防绕过
        # （发通知时也排除自家帖，两处同口径：parent_id 相等即自家，跨孩一并拦）
        if post.parent_id == parent.id:
            raise ValidationError("不能给自己的帖子点赞")
        existing = (
            self.db.query(CircleLike)
            .filter(CircleLike.post_id == post_id, CircleLike.child_id == child.id)
            .first()
        )
        if existing and existing.is_deleted == 0:
            return {"post_id": post_id, "like_count": post.like_count, "liked": True}
        if existing:
            # B2/P2-4（第九轮审查）：复活走**条件 UPDATE**（`WHERE is_deleted=1`）——原先"读到软删行
            # 就置 0 再 +1"，两个并发请求都读到软删行时会**各自 +1**（同一行不会撞唯一索引，
            # 计数双增且不自愈）。现在只有真正把行从软删改成有效的那一个请求拿到 rowcount=1。
            revived = self.db.execute(
                update(CircleLike)
                .where(CircleLike.id == existing.id, CircleLike.is_deleted == 1)
                .values(is_deleted=0, parent_id=parent.id, liker_child_id=child.id)
            ).rowcount
            if not revived:  # 并发对手已复活该行 → 计数由它 +1，这里幂等返回
                return {"post_id": post_id, "like_count": post.like_count, "liked": True}
        else:
            self.db.add(
                CircleLike(
                    post_id=post_id,
                    parent_id=parent.id,
                    child_id=child.id,
                    liker_child_id=child.id,
                )
            )
        # 原子 UPDATE（禁读改写——并发红线）
        self.db.execute(
            update(CirclePost)
            .where(CirclePost.id == post_id)
            .values(like_count=CirclePost.like_count + 1)
        )
        try:
            self.db.flush()
        except IntegrityError:
            # B2/P2-4：并发双击点赞 → 后到者撞 `uq_circle_like`（唯一索引不含 is_deleted）。
            # 原先裸 500；现在整笔回滚（计数 +1 也一并回滚）并按"已点赞"幂等返回。
            self.db.rollback()
            fresh = self.db.query(CirclePost.like_count).filter(CirclePost.id == post_id).scalar()
            return {"post_id": post_id, "like_count": fresh, "liked": True}
        # 被赞通知（同事务；自家帖不打扰——同一家长名下多孩互赞也不提醒）
        # fix44 R1 起本条判断对**家长端**恒真（上面的自赞守卫已拦）；保留为纵深防御：
        # 守卫口径若放宽（如未来引入馆内互赞场景），通知排除仍必须独立成立。
        if post.parent_id != parent.id:
            # 去重键含 post：同一孩子赞了你**两帖**应各通知一次
            # （send() 的去重键 = parent+scene+ref_type+ref_id+dedup_key，而 ref_id 是点赞孩子
            #   用于深链，故帖子维度只能落在 dedup_key 上）
            self._notify_liked(
                post,
                liker_name=_display_name(child),
                dedup_key=f"child:{child.id}:post:{post.id}",
                liker_child_id=child.id,
            )
        self.db.commit()
        fresh = self.db.query(CirclePost.like_count).filter(CirclePost.id == post_id).scalar()
        return {"post_id": post_id, "like_count": fresh, "liked": True}

    def _consume_like_row(self, like_id: int) -> bool:
        """把点赞行 `is_deleted` 0→1 **原子消费**；只有真正消费到的请求返回 True（R11-b/B1）。"""
        return bool(
            self.db.execute(
                update(CircleLike)
                .where(CircleLike.id == like_id, CircleLike.is_deleted == 0)
                .values(is_deleted=1)
            ).rowcount
        )

    def unlike(self, post_id: int, child: Child) -> dict:
        """取消点赞（按孩子主体定位行；未赞过则幂等返回）。"""
        post = (
            self.db.query(CirclePost)
            .filter(CirclePost.id == post_id, CirclePost.is_deleted == 0)
            .first()
        )
        if not post:
            raise NotFoundError("帖子不存在")
        row = (
            self.db.query(CircleLike)
            .filter(
                CircleLike.post_id == post_id,
                CircleLike.child_id == child.id,
                CircleLike.is_deleted == 0,
            )
            .first()
        )
        if not row:
            return {"post_id": post_id, "like_count": post.like_count, "liked": False}
        # R11-b/B1（2026-10-26）：**条件 UPDATE 消费点赞行**——原先是"读到未删 → 置 1 → 无条件 -1"，
        # 并发双击两个请求都读到旧行、各减 1（计数 -2 且永不自愈）。与 like/复活路径同款：
        # 只有真正把 `is_deleted` 0→1 的那一个请求拿到 rowcount=1，才允许扣减。
        if self._consume_like_row(row.id):
            # 原子 UPDATE -1（0 下限防负数）
            self.db.execute(
                update(CirclePost)
                .where(CirclePost.id == post_id, CirclePost.like_count > 0)
                .values(like_count=CirclePost.like_count - 1)
            )
        self.db.commit()
        fresh = self.db.query(CirclePost.like_count).filter(CirclePost.id == post_id).scalar()
        return {"post_id": post_id, "like_count": fresh, "liked": False}

    def _notify_liked(
        self,
        post: CirclePost,
        *,
        liker_name: str,
        dedup_key: str,
        admin: bool = False,
        liker_child_id: int | None = None,
    ) -> None:
        """被赞通知（scene=circle.liked；馆长赞特殊文案「馆长赞了 X 的成就」；
        dedup_key=点赞者（同帖同家长重赞不重复轰炸；馆长走 admin 键）。"""
        child = self.db.query(Child).filter(Child.id == post.child_id).first()
        child_name = _display_name(child) if child else ""
        if admin:
            content = f"馆长赞了 {child_name} 的成就"
            title = "馆长为你点赞"
        else:
            content = f"{liker_name} 赞了 {child_name} 的成就"
            title = "收到点赞"
        # fix34e：深链类型显式化——馆长赞单独一个 ref_type，前端才能认出"馆长亲赞"
        # （弹金光播报、消息中心换文案）；孩子赞仍指名片页
        if admin:
            ref_type, ref_id = "circle_admin", str(post.id)
        elif liker_child_id:
            ref_type, ref_id = "child", str(liker_child_id)
        else:
            ref_type, ref_id = "circle_post", str(post.id)  # 兼容历史（无名义的老赞）
        # 第八轮审查 P2-10：openid 原先漏传 → 微信通道恒 skipped；跨域取用延迟 import
        from backend.domain.identity.wm_notify import parent_openid

        NotificationService(self.db).send(
            parent_id=post.parent_id,
            scene=SCENE_CIRCLE_LIKED,
            title=title,
            content=content,
            category=Notification.CATEGORY_OTHER,
            child_id=post.child_id,
            ref_type=ref_type,
            ref_id=ref_id,
            dedup_key=dedup_key,
            openid=parent_openid(self.db, post.parent_id),
        )

    # ---------- 删除 ----------

    def delete_post(self, parent: Parent, post_id: int) -> dict:
        """家长删自己的帖（软删；帖子不可编辑+终身一晒口径保留）。"""
        post = (
            self.db.query(CirclePost)
            .filter(CirclePost.id == post_id, CirclePost.is_deleted == 0)
            .first()
        )
        if not post:
            raise NotFoundError("帖子不存在")
        if post.parent_id != parent.id:
            # P2 #25（2026-10-16）：越权与不存在同回应（铁律 128）——原 422 可与 404 区分
            raise NotFoundError("帖子不存在")
        post.is_pinned = 0  # 删帖联动取消置顶
        post.soft_delete()
        self.db.commit()
        return {"id": post_id, "deleted": True}
