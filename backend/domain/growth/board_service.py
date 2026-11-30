# backend/domain/growth/board_service.py — 五榜单 + 阅读护照（WM8）
"""隐私口径（R-317/R-318）：英文名/昵称展示；无手机号无全名；周期榜仅有效会员。"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from backend.common.config_service import ConfigService
from backend.common.exceptions import ValidationError
from backend.domain.growth.models import WordsLedger
from backend.domain.growth.service import GrowthService
from backend.domain.identity.demo_mask import (
    avatar_if_demo,
    is_demo_session,
    mask_name,
    name_if_demo,
)
from backend.domain.identity.models import Child


def _mask_board_name(entry: dict) -> str:
    """演示会话下的榜单展示名：真英文名留首字；`小朋友012` 这类匿名兜底名本就不可识别，原样。

    兜底名由 `_display_name` 生成（`english_name or 小朋友{id:03d}`）——只认这一个形态，
    避免把"已经匿名"的名字再打一遍星（`小朋友012` → `小*****` 反而看不出是哪个孩子）。
    """
    fallback = f"小朋友{entry['child_id']:03d}"
    return entry["name"] if entry["name"] == fallback else mask_name(entry["name"])


class LeaderboardService:
    """五榜单（R-317/R-318）：周/月/年/总/进步；隐私口径（英文名/昵称，无手机号全名）。"""

    def __init__(self, db: Session):
        self.db = db

    @staticmethod
    def _week_start(d: date) -> date:
        """自然周（周一）。"""
        return d - timedelta(days=d.weekday())

    @staticmethod
    def _display_name(child: Child) -> str:
        return child.english_name or f"小朋友{child.id:03d}"

    def _entries(
        self, start: datetime | None, active_only: bool, end: datetime | None = None
    ) -> list[dict]:
        q = (
            self.db.query(Child, func.coalesce(func.sum(WordsLedger.word_count), 0))
            .outerjoin(
                WordsLedger,
                (WordsLedger.child_id == Child.id) & (WordsLedger.is_deleted == 0),
            )
            .filter(Child.is_deleted == 0)
        )
        if start is not None:
            q = q.filter(WordsLedger.created_at >= start)
        if end is not None:
            q = q.filter(WordsLedger.created_at < end)
        if not active_only:
            # G10（2026-10-14 第五十九批）：总榜是"历史荣誉"，但**「未入会却有词账」是异常数据**
            # （正常流程词账必须经测验入账、而测验要求入会）——它只可能出现在数据修复之后，
            # 原先会直接出现在总榜上（家长看到没入会的孩子在榜上）。这里按 member_status 过滤掉；
            # 过期/退会孩子**保留**（他们的历史荣誉口径不变，`is_history` 标记照旧）。
            q = q.filter(Child.member_status != Child.MEMBER_NONE)
        if active_only:
            # 周期榜仅有效会员（R-317）；正式会员到期即剔除（D1：不依赖定时任务落库）
            today = datetime.now().date()
            q = q.filter(
                or_(
                    Child.member_status.in_(
                        [Child.MEMBER_OBSERVATION, Child.MEMBER_PENDING_EVALUATION]
                    ),
                    and_(
                        Child.member_status == Child.MEMBER_FORMAL,
                        Child.member_expire >= today,
                    ),
                )
            )
        rows = q.group_by(Child.id).all()
        entries = [
            {
                "child_id": child.id,
                "name": self._display_name(child),
                "avatar": child.avatar,
                "words": int(words),
                "member_status": child.member_status,
                "is_history": child.is_expired_member
                or child.member_status == Child.MEMBER_WITHDRAWN,
            }
            for child, words in rows
        ]
        entries.sort(key=lambda e: e["words"], reverse=True)
        return entries

    def period_entries(self, start: datetime, end: datetime | None = None) -> list[dict]:
        """周期榜条目（有效会员 + 词数倒序 + 已滤 words>0）——**周榜同款口径**。

        计数同源纪律（已有 7 案前科）：周快照 / 阅读圈横幅等一切「本周/上周」聚合
        必须走这里，禁在别处自创第二套聚合。名次 = 返回列表下标 + 1。
        """
        return [e for e in self._entries(start, active_only=True, end=end) if e["words"] > 0]

    def board(self, viewer: Child, period: str) -> dict:
        if period not in ("week", "month", "year", "total", "progress"):
            raise ValidationError("榜单类型不正确")
        today = datetime.now().date()
        min_increment = int(ConfigService(self.db).get_value("progress_min_increment"))

        if period == "week":
            start = datetime.combine(self._week_start(today), datetime.min.time())
            entries = self.period_entries(start)
            title = "本周词数榜"
        elif period == "month":
            start = datetime.combine(today.replace(day=1), datetime.min.time())
            entries = [e for e in self._entries(start, active_only=True) if e["words"] > 0]
            title = "本月词数榜"
        elif period == "year":
            start = datetime.combine(today.replace(month=1, day=1), datetime.min.time())
            entries = [e for e in self._entries(start, active_only=True) if e["words"] > 0]
            title = "年度词数榜"
        elif period == "total":
            entries = [e for e in self._entries(None, active_only=False) if e["words"] > 0]
            title = "总榜（历史荣誉）"
        else:  # progress
            this_start = datetime.combine(self._week_start(today), datetime.min.time())
            last_start = this_start - timedelta(days=7)
            this_week = {
                e["child_id"]: e["words"] for e in self._entries(this_start, active_only=True)
            }
            last_week = {
                e["child_id"]: e["words"]
                for e in self._entries(last_start, active_only=True, end=this_start)
            }
            entries = []
            # N-2/B5（第九轮专家复核 P2／第七轮 P2-3 结转）：**批量取孩子**——原先循环内
            # `query(Child).filter(id==cid).first()` 是逐人一次 SELECT（榜上有 N 人就 N 条 SQL）。
            # 口径与逐人版一致（不过滤 is_deleted；取不到的孩子照旧跳过）。
            kids = (
                {c.id: c for c in self.db.query(Child).filter(Child.id.in_(list(this_week))).all()}
                if this_week
                else {}
            )
            for cid, cur in this_week.items():
                delta = cur - last_week.get(cid, 0)
                if delta >= min_increment:
                    child = kids.get(cid)
                    if child:
                        entries.append(
                            {
                                "child_id": cid,
                                "name": self._display_name(child),
                                "avatar": child.avatar,
                                "words": delta,
                                "member_status": child.member_status,
                                "is_history": False,
                            }
                        )
            entries.sort(key=lambda e: e["words"], reverse=True)
            title = "进步榜（本周比上周多读）"

        # fix34 R4：等级头像框数据面——**在 board() 统一批查**（progress 榜是另一条构造路径，
        # 放 _entries 里会让周快照/横幅等只读词数的调用方白付一次查询）
        from backend.domain.growth.service import levels_map

        lv = levels_map(self.db, [e["child_id"] for e in entries])
        for e in entries:
            e["level"] = lv.get(e["child_id"], "A")

        my_rank = None
        for i, e in enumerate(entries):
            if e["child_id"] == viewer.id:
                my_rank = i + 1
                e["is_me"] = True
        # R9（2026-11-30，专家复审）：榜单是演示 session 能看到的"别家孩子"名字/头像。
        # 只在这种会话里脱敏（非演示会话一条都不动）；名次/词数/等级不变。
        top = entries[:50]
        if is_demo_session(self.db):
            for e in top:
                e["name"] = _mask_board_name(e)
                e["avatar"] = None
        return {
            "period": period,
            "title": title,
            "entries": top,
            "my_rank": my_rank,
            "progress_min_increment": min_increment if period == "progress" else None,
        }


class PassportService:
    """阅读护照（FEAT-052：词数/等级/勋章/里程碑/最近读完；退会只读）。"""

    def __init__(self, db: Session):
        self.db = db

    def passport(self, child: Child) -> dict:
        summary = GrowthService(self.db).summary(child)
        recent = GrowthService(self.db).words_list(child.id, limit=10)
        from backend.domain.reading.models import CheckIn

        checkins = (
            self.db.query(func.count(CheckIn.id))
            .filter(CheckIn.child_id == child.id, CheckIn.is_deleted == 0)
            .scalar()
        )
        return {
            **summary,
            # R9：演示会话的护照页同样不得回真实姓名/英文名/头像（summary 里的 child_name 已脱）
            "child_name": name_if_demo(self.db, child.name),
            "english_name": name_if_demo(self.db, child.english_name),
            "avatar": avatar_if_demo(self.db, child.avatar),
            "total_checkin_days": int(checkins or 0),
            "read_only": child.member_status == Child.MEMBER_WITHDRAWN or child.is_expired_member,
            "recent_books": recent,
        }
