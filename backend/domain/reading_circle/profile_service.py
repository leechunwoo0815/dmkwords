# backend/domain/reading_circle/profile_service.py — 孩子名片页 + 名片海报（WM15 R4/R5）
"""名片页 = 阅读圈的社交枢纽（点帖子头像/名字进入；点赞通知深链目标）。

隐私红线（R-317/318 延伸，专家裁决 C2）：
- 只展示 **英文名（空则「小朋友NNN」兜底）/ 头像 / 成就数据**
- **不得出现**中文名、家长名、手机号、生日
- 可见域 = 馆内全部登录家长（与阅读圈信息流一致）
- 退会/过期孩子 **可见**（历史荣誉域）——与榜单「竞争排名域排除退会」分域声明；
  「历史小读者」标签只标身份不标原因，不暴露退会/退款原因
"""

from __future__ import annotations

import os

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.exceptions import NotFoundError
from backend.common.file_storage import generated_jpeg_quality
from backend.domain.growth.models import CheckinStreakRecord, MilestoneAward, WordsLedger
from backend.domain.identity.models import Child
from backend.domain.reading_circle import art
from backend.domain.reading_circle.art_mascot import mascot as art_mascot
from backend.domain.reading_circle.models import CirclePost

POSTER_W, POSTER_H = 750, 1150
#: 海报渲染版本：进入内容指纹 → 改品牌/版式后旧缓存海报不再命中（下次请求重绘并清旧图）。
#: 批 316（2026-12-25）：底部品牌 DmkWords → DMK Reading。
POSTER_RENDER_VERSION = "dmk-reading-1"


class CircleProfileService:
    def __init__(self, db: Session):
        self.db = db

    # ---------- 名片数据 ----------

    def child_profile(self, child: Child) -> dict:
        from backend.domain.growth.service import GrowthService
        from backend.domain.identity.demo_mask import (
            avatar_if_demo,
            is_demo_session,
            name_if_demo,
        )

        summary = GrowthService(self.db).summary(child)
        books = (
            self.db.query(func.count(WordsLedger.id))
            .filter(WordsLedger.child_id == child.id, WordsLedger.is_deleted == 0)
            .scalar()
            or 0
        )
        badges = self._badges(child)
        # X-02（2026-12-06 终审 P0）：演示会话读的是**真实在馆孩子**（演示账号指向真实会员家庭），
        # 原先名片不脱敏 → 匿名者拿到演示 token 就能枚举全馆儿童的英文名/头像/会员态，
        # 还能用 `is_birthday` 逐日推断生日。演示态一律：姓名打码、头像不下发、
        # 生日彩蛋关闭、会员态不暴露（累计词数/等级是晒卡本就公开的展示值，保留）。
        demo = is_demo_session(self.db)
        return {
            "child_id": child.id,
            "english_name": name_if_demo(self.db, child.english_name or f"小朋友{child.id:03d}"),
            "avatar": avatar_if_demo(self.db, child.avatar),
            "level": summary.get("level", "A"),
            "words_total": summary.get("words_total", 0),
            "books": int(books),
            "checkin_days": self._checkin_days(child),
            "badges": badges,
            "member_status": None if demo else child.member_status,
            # fix34 R6 生日彩蛋：**只回布尔**（不暴露生日日期本身 —— 隐私红线不破）
            "is_birthday": False if demo else self._is_birthday(child),
            # 历史荣誉态：退会/过期孩子名片可见但只展示累计值（无"本周"类动态元素）
            "is_history": False
            if demo
            else bool(child.is_expired_member) or child.member_status == Child.MEMBER_WITHDRAWN,
        }

    @staticmethod
    def _is_birthday(child: Child) -> bool:
        """今天是否是孩子的生日（月日比对；生日缺失 → False）。

        业务时区口径同晒卡日限：naive 本地时间（部署时区锚定 +8）。
        """
        from datetime import datetime

        b = child.birthday
        if not b:
            return False
        today = datetime.now().date()
        return (b.month, b.day) == (today.month, today.day)

    def _checkin_days(self, child: Child) -> int:
        from backend.domain.reading.models import CheckIn

        return int(
            self.db.query(func.count(CheckIn.id))
            .filter(CheckIn.child_id == child.id, CheckIn.is_deleted == 0)
            .scalar()
            or 0
        )

    def _badges(self, child: Child) -> list[dict]:
        """勋章墙（C5）：里程碑节点 + 等级 + 连击，资产 id 对应三端 badges 目录。"""
        from backend.domain.growth.models import ChildGrowthState

        out: list[dict] = []
        nodes = [
            int(r[0])
            for r in self.db.query(MilestoneAward.node_words)
            .filter(MilestoneAward.child_id == child.id, MilestoneAward.is_deleted == 0)
            .order_by(MilestoneAward.node_words)
            .all()
        ]
        # 里程碑 6 档：按节点序号映射到 milestone_m1..m6（超出取最高档）
        for i, node in enumerate(nodes[:6]):
            out.append({"badge_id": f"milestone_m{i + 1}", "label": self._node_label(node)})
        state = (
            self.db.query(ChildGrowthState)
            .filter(ChildGrowthState.child_id == child.id, ChildGrowthState.is_deleted == 0)
            .first()
        )
        if state:
            out.append({"badge_id": "level_template", "label": f"{state.level} 级小读者"})
        streaks = [
            int(r[0])
            for r in self.db.query(CheckinStreakRecord.streak_at)
            .filter(
                CheckinStreakRecord.child_id == child.id,
                CheckinStreakRecord.is_deleted == 0,
            )
            .order_by(CheckinStreakRecord.streak_at.desc())
            .all()
        ]
        if streaks:
            top = streaks[0]
            out.append(
                {
                    "badge_id": "streak_30" if top >= 30 else "streak_7",
                    "label": f"连续打卡 {top} 天",
                }
            )
        return out

    @staticmethod
    def _node_label(node: int) -> str:
        if node >= 10000:
            return f"累计阅读 {node / 10000:.0f} 万词"
        return f"累计阅读 {node} 词"

    def child_posts(self, child: Child, viewer_parent_id: int) -> list[dict]:
        """TA 晒过的帖子（复用信息流视图；批查点赞头像墙）。"""
        from backend.domain.reading_circle.service import CircleService

        svc = CircleService(self.db)
        rows = (
            self.db.query(CirclePost)
            .filter(CirclePost.child_id == child.id, CirclePost.is_deleted == 0)
            .order_by(CirclePost.created_at.desc(), CirclePost.id.desc())
            .limit(50)
            .all()
        )
        likers = svc._likers_map([r.id for r in rows])
        return [svc._post_view(r, viewer_parent_id, likers) for r in rows]

    def get_child(self, child_id: int) -> Child:
        child = self.db.query(Child).filter(Child.id == child_id, Child.is_deleted == 0).first()
        if not child:
            raise NotFoundError("孩子不存在")
        return child

    # ---------- 名片海报（R5） ----------

    @staticmethod
    def _poster_fingerprint(data: dict, base_key: str) -> str:
        """海报**内容指纹**（只取真正画进图里的字段：头像/英文名/等级/三数字/勋章前 6 枚）。

        `is_birthday`、`is_history`、`member_status` 不上海报 → 不进指纹（否则生日当天会
        白重画一次、第二天又白重画一次）。
        """
        import hashlib
        import json

        payload = {
            "render_version": POSTER_RENDER_VERSION,
            "base": base_key,
            "avatar": data.get("avatar"),
            "english_name": data.get("english_name"),
            "level": data.get("level"),
            "words_total": data.get("words_total"),
            "books": data.get("books"),
            "checkin_days": data.get("checkin_days"),
            "badges": [b.get("badge_id") for b in (data.get("badges") or [])][:6],
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def _prune_old_posters(out_dir: str, child_id: int, keep: str) -> None:
        """删掉该孩子的**历史版本**海报（含旧命名 `poster_{id}.jpg/.png`）——派生文件不留历史。

        清不掉只留一个孤儿文件，不影响正确性（与原先 legacy png 的删法同口径）。
        """
        import glob

        for path in glob.glob(os.path.join(out_dir, f"poster_{child_id}[_.]*")):
            if os.path.basename(path) == keep:
                continue
            try:
                os.remove(path)
            except OSError:
                pass

    def render_poster(self, child: Child) -> str:
        """生成「阅读名片」海报 → uploads/posters/poster_{child_id}_{内容指纹}.jpg（幂等）。

        消费通道：GET /api/miniapp/circle/children/{child_id}/poster（query token，
        照抄 posts/{id}/image 先例）——小程序没有通用 uploads 取图通道（A3 裁决）。

        P3（第九轮审查）：原先是**就地覆盖** `poster_{id}.jpg`，于是每个 GET 都全量重绘
        （750×1150 + 纸纹 + 头像/勋章合成）再覆盖写盘——分享预览、每次进页面都白算一遍。
        现在按本仓生成图的既有惯例改成**内容指纹命名**（同 `cover/{id}/{isbn}_{fp}.jpg`）：
        指纹相同 ⇒ 内容逐像素同源 ⇒ 直接返回已有文件，既不重绘也不写盘；内容变了才画新指纹，
        并顺手清掉该孩子上一版（不堆积）。`posters/` 本就是受保护目录（清理不回白名单），
        文件名变化不影响任何清盘口径。
        """
        data = self.child_profile(child)
        base_key = self._mascot_for(child)
        out_dir = os.path.join(self._uploads_root(), "posters")
        filename = f"poster_{child.id}_{self._poster_fingerprint(data, base_key)}.jpg"
        full = os.path.join(out_dir, filename)
        if os.path.isfile(full) and os.path.getsize(full) > 0:
            return f"posters/{filename}"  # 命中缓存：不重绘、不写盘
        base = art.KIND_BASE[base_key]
        pal = {"top": "#FFF6E4", "bot": "#FFE3D2", "accent": "#F2935B", "deep": "#C4693A"}

        cv = art.Canvas(POSTER_W, POSTER_H, pal)
        art.glow(cv, 375, 150, 240, "#FFFFFF", 110)
        art.cloud(cv, 116, 120, 138, "#FFFFFF", 200)
        art.cloud(cv, 636, 150, 104, "#FFFFFF", 160)
        for cx, cy, r in ((60, 380, 12), (692, 470, 11), (54, 760, 10)):
            art.star(cv, cx, cy, r, "#FFFFFF", outline=pal["accent"], width=2.0, rotate=0.2)

        art.sticker_text(
            cv, (375, 86), "阅读名片", art.font_cn(44), "#FFFFFF", stroke=pal["deep"], stroke_w=6
        )

        # 头像（本地包资产按 id 取源图；后端入库目录 backend/assets/avatars）
        avatar_path = self._avatar_asset(child.avatar)
        if avatar_path:
            from PIL import Image

            av = Image.open(avatar_path).convert("RGBA").resize((260, 260), Image.LANCZOS)
            cv.img.alpha_composite(av, (int((POSTER_W / 2 - 130) * art.SS), int(150 * art.SS)))

        art.sticker_text(cv, (375, 470), data["english_name"], art.font_cn(54), art.INK)
        art.bubble(cv, (206, 516, 544, 576), radius=30, fill=pal["accent"], outline=None)
        art.sticker_text(
            cv,
            (375, 546),
            f"{data['level']} 级 · 已读 {data['books']} 本",
            art.font_cn(28),
            "#FFFFFF",
        )

        # 三数据块
        stats = (
            ("总词数", f"{data['words_total']:,}"),
            ("读本数", str(data["books"])),
            ("打卡", f"{data['checkin_days']} 天"),
        )
        for i, (k, v) in enumerate(stats):
            x0 = 66 + i * 208
            art.bubble(
                cv,
                (x0, 618, x0 + 184, 752),
                radius=32,
                fill=art.PAPER,
                outline=pal["deep"],
                width=5,
            )
            art.sticker_text(cv, (x0 + 92, 662), v, art.font_round(46), pal["deep"])
            art.sticker_text(cv, (x0 + 92, 716), k, art.font_cn(24), art.INK)

        # 勋章墙
        art.sticker_text(cv, (375, 800), "我的勋章", art.font_cn(30), art.INK)
        for i, badge in enumerate(data["badges"][:6]):
            bp = self._badge_asset(badge["badge_id"])
            if not bp:
                continue
            from PIL import Image

            bi = Image.open(bp).convert("RGBA").resize((96, 96), Image.LANCZOS)
            cv.img.alpha_composite(bi, (int((66 + i * 110) * art.SS), int(830 * art.SS)))

        art_mascot(
            cv, 375, 1010, 74, kind=base_key, fur=base["fur"], ear=base["ear"], blush=base["blush"]
        )
        art.bubble(cv, (48, 1090, 702, 1140), radius=26, fill=pal["accent"], outline=None)
        art.sticker_text(cv, (375, 1115), "DMK Reading 少儿英语阅读馆", art.font_cn(26), "#FFFFFF")
        art.paper_grain(cv)

        os.makedirs(out_dir, exist_ok=True)

        # fix34 R2：PNG → JPEG q85。海报 750×1150 的 723KB 体积主因是**纸纹噪点**
        # （PNG 压不动噪点），JPEG 对噪点友好 → 降到约 1/4，真机加载明显更快。
        # 2026-09-17：改走 `cv.finish(quality=)` 统一出口（卡片/报告同一口径，不再各写一份 save）。
        # 第九轮 P3：文件名带内容指纹（见上），写完清掉同孩子的上一版（含旧 `poster_{id}.jpg/.png`）
        # ——派生文件无需留历史，也不让换头像/涨词数时堆积旧图。
        cv.finish(full, quality=generated_jpeg_quality(self.db))
        self._prune_old_posters(out_dir, child.id, keep=filename)
        return f"posters/{filename}"

    @staticmethod
    def _mascot_for(child: Child) -> str:
        """按头像 id 推出海报底纹吉祥物；认不出用猫兜底。

        第两百批：新库 id 形如 `forest_fox` / `cosmos_rocket`，前缀是**套装**不是动物，
        直接 split("_")[0] 会永远落到兜底猫 → 先查 `art.AVATAR_MASCOT_KIND` 的单点映射。
        """
        av = child.avatar or "cat_sun"
        kind = art.AVATAR_MASCOT_KIND.get(av) or av.split("_")[0]
        return kind if kind in art.KIND_BASE else "cat"

    @staticmethod
    def _asset_root() -> str:
        return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assets"))

    def _avatar_asset(self, avatar_id: str | None) -> str | None:
        # 第两百批：新库 32 枚也在白名单（原来写死旧库 24 枚 → 选新头像的孩子
        # 阅读护照海报上根本没有头像图，子代理复审实测 _avatar_asset('ocean_turtle') 为 None）
        from backend.domain.reading_circle.art_avatar import ITEMS as _LIBRARY

        if not avatar_id or (avatar_id not in art.AVATAR_IDS and avatar_id not in _LIBRARY):
            return None
        path = os.path.join(self._asset_root(), "avatars", f"{avatar_id}.png")
        return path if os.path.isfile(path) else None

    def _badge_asset(self, badge_id: str) -> str | None:
        if badge_id not in art.BADGE_IDS:
            return None
        path = os.path.join(self._asset_root(), "badges", f"{badge_id}.png")
        return path if os.path.isfile(path) else None

    @staticmethod
    def _uploads_root() -> str:
        from backend.config import get_settings

        return os.path.abspath(get_settings().UPLOADS_DIR)
