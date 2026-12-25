# backend/domain/growth/report_service.py — 周报/月报数据与图片生成（WM8，FEAT-053）
"""图片为家长传播素材：Pillow 绘制存 uploads/reports/，家长端可保存转发。

绘制**必须走 `reading_circle.art` 引擎**（阅读圈卡片/头像/勋章同一套视觉语言）——
禁止在本模块手搓矩形+系统字体（2026-09-15 用户报障「跟本项目的样式风格格格不入」的根因）。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.exceptions import ValidationError
from backend.domain.growth.models import QuizAttempt, WordsLedger
from backend.domain.growth.service import GrowthService
from backend.domain.identity.demo_mask import name_if_demo
from backend.domain.identity.models import Child


class ReportService:
    """周报/月报图片（FEAT-053：家长可保存转发）。Pillow 绘制，存 uploads/reports/。"""

    def __init__(self, db: Session):
        self.db = db

    def period_range(self, kind: str) -> tuple[datetime, datetime, str]:
        """报告覆盖区间。

        - `weekly` / `monthly`：**上一个完整**自然周 / 自然月（原有口径，通知任务用）；
        - `weekly_current` / `monthly_current`：**本周 / 本月至今**（2026-12-07 甲方要求：
          家长更关心本周、本月，而不是只能看上周、上月）。
        """
        now = datetime.now()
        today = now.date()
        if kind in ("weekly", "weekly_current"):
            this_monday = today - timedelta(days=today.weekday())
            if kind == "weekly":
                start = datetime.combine(this_monday - timedelta(days=7), datetime.min.time())
                end = datetime.combine(this_monday, datetime.min.time())
                # R11-c/G9：end 是**排他上界**（本周一），label 直接用会显示成 8 个日历日。
                label = f"{start:%Y年%m月%d日} - {end - timedelta(days=1):%m月%d日}"
            else:
                start = datetime.combine(this_monday, datetime.min.time())
                end = now
                label = f"{start:%Y年%m月%d日} - {now:%m月%d日}（截至今日）"
        elif kind in ("monthly", "monthly_current"):
            first_this_month = today.replace(day=1)
            if kind == "monthly":
                end = datetime.combine(first_this_month, datetime.min.time())
                last_month_end = end - timedelta(days=1)
                start = datetime.combine(last_month_end.replace(day=1), datetime.min.time())
                label = f"{start:%Y年%m月}"
            else:
                start = datetime.combine(first_this_month, datetime.min.time())
                end = now
                label = f"{start:%Y年%m月}（截至今日）"
        else:
            raise ValidationError("报告类型仅支持 weekly/monthly/weekly_current/monthly_current")
        return start, end, label

    def range_summary(
        self,
        child: Child,
        start: datetime,
        end: datetime,
        *,
        include_end_date: bool = False,
    ) -> dict:
        """任意区间阅读汇总（本数/词数/打卡天数）——**report_data 同源口径**。

        WM14-B：阅读圈周报卡需回溯任意历史周，故把区间聚合抽成公开方法，
        禁止在阅读圈侧另写一套（计数同源纪律）。

        `include_end_date`（批 285 / 七维 P2）：打卡按**日期**存，历史周/月的 `end`
        是排他上界（次日 00:00），所以用 `< end.date()` 正确；但“本周/本月至今”的
        `end=now` 在当天，`< end.date()` 会把**今天**的打卡排除（当天显示 0，次日才 +1）。
        current 报告传 True → 日期上界用 `end.date() + 1 天`；`created_at` 仍按 `end`
        时间上界（不会把明天零点的词账算进来）。
        """
        from backend.domain.reading.models import CheckIn

        # P3 性能族（2026-10-22 第一百一十五批）：**聚合下推 SQL**——原先把区间内全部
        # 词账行拉回来在 Python 里 len/sum（一个孩子一学期几千行）。口径不变：
        # `books` = 词账**行数**（= 读完本数），`words` = word_count 求和。
        agg = (
            self.db.query(
                func.count(WordsLedger.id),
                func.coalesce(func.sum(WordsLedger.word_count), 0),
            )
            .filter(
                WordsLedger.child_id == child.id,
                WordsLedger.created_at >= start,
                WordsLedger.created_at < end,
                WordsLedger.is_deleted == 0,
            )
            .one()
        )
        checkin_end = end.date() + timedelta(days=1) if include_end_date else end.date()
        checkin_days = (
            self.db.query(func.count(CheckIn.id))
            .filter(
                CheckIn.child_id == child.id,
                CheckIn.checkin_date >= start.date(),
                CheckIn.checkin_date < checkin_end,
                CheckIn.is_deleted == 0,
            )
            .scalar()
        )
        return {
            "books": int(agg[0] or 0),
            "words": int(agg[1] or 0),
            "checkin_days": int(checkin_days or 0),
        }

    def report_data(self, child: Child, kind: str) -> dict:
        start, end, label = self.period_range(kind)
        summary_range = self.range_summary(
            child, start, end, include_end_date=kind.endswith("_current")
        )
        # 同上：测验区间聚合也下推（原先拉回整段作答行再 Python 求和）
        q_agg = (
            self.db.query(
                func.count(QuizAttempt.id),
                func.coalesce(func.sum(QuizAttempt.score), 0),
                func.coalesce(func.sum(QuizAttempt.total_questions), 0),
            )
            .filter(
                QuizAttempt.child_id == child.id,
                QuizAttempt.submitted_at >= start,
                QuizAttempt.submitted_at < end,
                QuizAttempt.is_deleted == 0,
            )
            .one()
        )
        summary = GrowthService(self.db).summary(child)
        attempts_n = int(q_agg[0] or 0)
        score_sum = int(q_agg[1] or 0)
        total_sum = int(q_agg[2] or 0)
        avg_score = round(100 * score_sum / total_sum) if attempts_n and total_sum else None
        return {
            "kind": kind,
            "period_label": label,
            # R9（2026-11-30，专家复审）：演示会话的周报/月报不得回真实姓名。
            # `generate_image` 的落盘图与摘要都取本 dict → 图片上的署名同源脱敏（不是第二条路径）。
            "child_name": name_if_demo(self.db, child.name),
            "english_name": name_if_demo(self.db, child.english_name),
            "books": summary_range["books"],
            "words": summary_range["words"],
            "checkin_days": summary_range["checkin_days"],
            "quiz_count": attempts_n,
            "quiz_avg_percent": avg_score,
            "total_words": summary["words_total"],
            "level": summary["level"],
            "points_total": summary["points_total"],
        }

    def generate_image(self, child: Child, kind: str) -> str:
        """生成报告图片，返回相对路径（uploads/ 下）。**幂等**：同内容只落一份文件。

        2026-09-17 两处修（用户点名"自动生成的图片也要控体积 / 服务器磁盘有限"）：
        ① 落盘 PNG → **JPEG**（实测单张 781KB → 92KB；报告图带 paper_grain 噪点，PNG 压不动）；
        ② 文件名改为 **内容摘要**。此前是 `uuid4()`：家长**每看一次报告就多一个文件**（报告图
           端点每次请求都会调本方法），磁盘无上限增长。现在内容不变 → 命中同一文件名、连重绘
           都省了；内容变了（新周期/新数据）→ 摘要变 → 名字变 → 端上不吃旧图。落盘后清掉同
           (孩子, 类型) 的历史文件（派生数据无需留历史，同 passport 海报口径）。
        """
        import glob
        import hashlib
        import json
        import os

        from backend.common.file_storage import generated_jpeg_quality

        data = self.report_data(child, kind)
        digest = hashlib.sha256(
            json.dumps(
                {"render_version": REPORT_RENDER_VERSION, "data": data},
                sort_keys=True,
                ensure_ascii=False,
                default=str,
            ).encode()
        ).hexdigest()[:10]
        out_dir = os.path.join(_uploads_root(), "reports")
        filename = f"report_{kind}_{child.id}_{digest}.jpg"
        full = os.path.join(out_dir, filename)
        if not os.path.isfile(full):  # 同内容已有图 → 直接复用（省 CPU 也不堆文件）
            paint_report(data, child, kind).finish(full, quality=generated_jpeg_quality(self.db))
        for stale in glob.glob(os.path.join(out_dir, f"report_{kind}_{child.id}_*")):
            if os.path.abspath(stale) != os.path.abspath(full):
                try:
                    os.remove(stale)  # 旧摘要 / 存量 .png / uuid 命名的历史文件
                except OSError:
                    pass  # 删不掉只留孤儿，清理任务兜底
        return f"reports/{filename}"


# ---------------- 报告图绘制（WM8 / 2026-09-15 绘本风重做） ----------------
# 用户原话：「生成的周报和月报，跟本项目的样式风格格格不入」。旧版是**手搓的通用报表**：
# 深蓝横幅（#2c4a6e）+ 系统字体（Hiragino/STHeiti）+ 细线白卡——与本项目绘本令牌
# （暖纸底 / 粗描边 / 圆体数字 / 云朵星闪 / 吉祥物）毫无关系，正是 art.py 开头警告的
# 「各画各的必然割裂」。本版**全部改用 reading_circle.art 绘制引擎**（阅读圈卡片的同一套：
# 超采样画布 + 马卡龙渐变 + 白描边贴纸字 + 圆角气泡 + 纸纹），与卡片/头像/勋章同源。
#
# 版式（750×1100，尺寸与旧版一致，家长端与管理端展示布局零改动）：
#   标题胶囊 → 孩子·周期 → 主数字卡（大词数 + 吉祥物探头）→ 2×2 统计卡 → 鼓励语 → 日期条 → 馆标

REPORT_W, REPORT_H = 750, 1100
#: 周报=薰衣草紫（art 里 weekly_report 专用色），月报=薄荷绿（复用 books_count 色）
REPORT_PALETTES = {"weekly": "weekly_report", "monthly": "books_count"}
#: 报告图渲染版本：进入内容摘要 → 改品牌/版式后旧缓存文件不再命中（下一请求重绘并清旧图）。
#: 批 316（2026-12-25）：品牌 DmkWords → DMK Reading（标题/页脚）。
REPORT_RENDER_VERSION = "dmk-reading-1"


def _base_kind(kind: str) -> str:
    """`weekly_current` / `monthly_current` 与既有两个 kind 共用版式与配色（只换周期区间）。"""
    return "weekly" if kind in ("weekly", "weekly_current") else "monthly"


def _mascot_kind(child: Child) -> str:
    """报告吉祥物 = 孩子自己的头像动物（`owl_sun` → `owl`），认不出则用小熊兜底。

    第两百批：新库 id（`forest_fox`/`cosmos_rocket`）前缀是**套装**不是动物，
    直接切前缀会让所有新头像退化成熊（复审实测 `ocean_turtle` → `bear`）。
    """
    from backend.domain.reading_circle import art

    av = str(child.avatar or "")
    kind = art.AVATAR_MASCOT_KIND.get(av) or av.split("_")[0]
    return kind if kind in art.KIND_BASE else "bear"


def paint_report(data: dict, child: Child, kind: str):
    """按绘本视觉语言绘制周报/月报画布（返回超采样 Canvas，调用方落盘）。"""
    from backend.domain.reading_circle import art
    from backend.domain.reading_circle.art_mascot import mascot as art_mascot

    pal = art.PALETTES[REPORT_PALETTES.get(_base_kind(kind), "weekly_report")]
    cv = art.Canvas(REPORT_W, REPORT_H, pal)

    # ---- 页面级装饰：只放卡片框外的安全边距，杜绝"被边框裁切" ----
    art.glow(cv, 620, 92, 150, "#FFFFFF", 95)
    art.glow(cv, 118, 84, 112, "#FFFFFF", 70)
    # 云朵从标题横幅两侧探出来（横幅 100..650 压在云上，露出的部分即装饰）
    art.cloud(cv, 70, 104, 140, "#FFFFFF", 200)
    art.cloud(cv, 682, 100, 128, "#FFFFFF", 160)
    art.sparkle(cv, 30, 176, 12, "#FFFFFF", 225)
    art.sparkle(cv, 720, 184, 11, "#FFFFFF", 215)
    art.star(cv, 24, 258, 11, "#FFFFFF", outline=pal["accent"], width=2.0, rotate=0.3)
    art.star(cv, 726, 326, 10, "#FFFFFF", outline=pal["accent"], width=1.8, rotate=-0.2)
    art.sparkle(cv, 22, 640, 11, "#FFFFFF", 205)
    art.sparkle(cv, 728, 712, 10, "#FFFFFF", 200)
    art.star(cv, 726, 906, 10, "#FFFFFF", outline=pal["accent"], width=1.7, rotate=0.24)

    # ---- 标题横幅 + 孩子·周期 ----
    # 横幅宽度按实测字宽（40px「DMK Reading 阅读周报」= 465px）+ 左右各约 42px 内边距定，
    # 别再靠目测写死：首版 450 宽恰好比字窄 4px，白字直接糊在渐变背景上（已目视暴露）。
    # 批 316 品牌更名后原 44px 宽 511px 几乎顶满横幅，降为 40px 保持两侧留白。
    art.bubble(cv, (100, 54, 650, 146), radius=46, fill=pal["accent"], outline=None)
    title = "DMK Reading 阅读周报" if _base_kind(kind) == "weekly" else "DMK Reading 阅读月报"
    art.sticker_text(cv, (375, 100), title, art.font_cn(40), "#FFFFFF")
    art.sticker_text(
        cv,
        (375, 176),
        f"{data['child_name']} · {data['period_label']}",
        art.font_cn(29),
        art.INK,
        alpha=205,
    )

    # ---- 主数字卡（本期词数）+ 吉祥物探头 ----
    art.soft_shadow(cv, (40, 216, 710, 544), radius=46, blur=12, alpha=58)
    art.bubble(cv, (40, 216, 710, 544), radius=46, fill=art.PAPER, outline=pal["accent"], width=6)
    art.glow(cv, 375, 372, 230, "#FFFFFF", 88)
    art.sticker_text(cv, (375, 272), "本期有效阅读词数", art.font_cn(28), art.INK, alpha=165)
    art.sticker_pair(
        cv,
        (375, 372),
        f"{data['words']:,}",
        art.font_round(118),
        "词",
        art.font_cn(52),
        pal["deep"],
        stroke="#FFFFFF",
        stroke_w=9,
        dy_unit=20,
    )
    art.sticker_text(
        cv,
        (375, 478),
        f"累计 {data['total_words']:,} 词 · {data['level']} 级 · {data['points_total']} 积分",
        art.font_cn(27),
        art.INK,
    )
    kind_name = _mascot_kind(child)
    base = art.KIND_BASE[kind_name]
    art_mascot(
        cv, 642, 306, 60, kind=kind_name, fur=base["fur"], ear=base["ear"], blush=base["blush"]
    )

    # ---- 2×2 统计卡（数字用圆体，量词用中文字体，作为整词居中） ----
    stats: list[tuple[str, str, str]] = [
        ("读完本书", f"{data['books']}", "本"),
        ("打卡天数", f"{data['checkin_days']}", "天"),
        ("测验次数", f"{data['quiz_count']}", "次"),
        (
            "平均正确率",
            f"{data['quiz_avg_percent']}" if data["quiz_avg_percent"] is not None else "—",
            "%" if data["quiz_avg_percent"] is not None else "",
        ),
    ]
    for i, (lbl, val, unit) in enumerate(stats):
        x0 = 40 if i % 2 == 0 else 388
        y0 = 560 if i < 2 else 716
        cx = x0 + 161
        art.soft_shadow(cv, (x0, y0, x0 + 322, y0 + 140), radius=36, blur=9, alpha=46)
        art.bubble(
            cv,
            (x0, y0, x0 + 322, y0 + 140),
            radius=36,
            fill=art.PAPER,
            outline=pal["accent"],
            width=5,
        )
        art.sticker_text(cv, (cx, y0 + 44), lbl, art.font_cn(26), art.INK, alpha=165)
        if unit:
            art.sticker_pair(
                cv,
                (cx, y0 + 100),
                val,
                art.font_round(46),
                unit,
                art.font_cn(30),
                pal["deep"],
                dy_unit=10,
            )
        else:
            art.sticker_text(cv, (cx, y0 + 100), val, art.font_round(46), pal["deep"])

    # ---- 鼓励语 + 日期条 + 馆标 ----
    # 零阅读周期不摆冷冰冰的空卡：换一句"邀请开始"，家长转发出去也不难看
    art.bubble(cv, (40, 876, 710, 952), radius=30, fill=art.PAPER, outline=pal["accent"], width=5)
    art.sticker_text(
        cv,
        (375, 914),
        (
            "每一分钟的聆听，都在悄悄变成孩子的翅膀。"
            if data["words"] or data["books"] or data["checkin_days"]
            else "这个周期还没有阅读记录，今晚挑一本开始吧～"
        ),
        art.font_cn(28),
        art.INK,
    )
    art.bubble(cv, (60, 976, 690, 1028), radius=26, fill=pal["accent"], outline=None)
    art.sticker_text(
        cv,
        (375, 1002),
        f"{datetime.now():%Y-%m-%d} · 保存分享这份成长",
        art.font_cn(26),
        "#FFFFFF",
    )
    art.sticker_text(cv, (375, 1062), "DMK Reading 少儿英语分级阅读", art.font_cn(23), art.INK)
    art.paper_grain(cv)
    return cv


def _uploads_root() -> str:
    import os

    from backend.config import get_settings

    return os.path.abspath(get_settings().UPLOADS_DIR)


class ReportAdminService:
    """管理端报告生成入口（查档 + 生成 + 审计留痕，Router 零 ORM）。"""

    def __init__(self, db: Session):
        self.db = db

    def generate_for_admin(self, admin, child_id: int, kind: str) -> dict:
        from backend.common.exceptions import NotFoundError

        child = self.db.query(Child).filter(Child.id == child_id, Child.is_deleted == 0).first()
        if not child:
            raise NotFoundError("孩子不存在")
        svc = ReportService(self.db)
        rel = svc.generate_image(child, kind)
        data = svc.report_data(child, kind)
        from backend.domain.catalog.audit_events import publish_audit

        publish_audit(
            self.db,
            admin=admin,
            action="growth.report_generate",
            target_type="child",
            target_id=str(child_id),
            detail={"kind": kind, "path": rel},
            reason="报告图片生成",
        )
        # WM11：周报/月报生成通知家长
        from backend.common.notification_models import Notification
        from backend.common.notifications import SCENE_REPORT_GENERATED, NotificationService

        period_label = svc.period_range(kind)[2]  # period_range 在 ReportService 上（本类不继承）
        # 第八轮审查 P2-10：openid 原先漏传 → 微信通道恒 skipped；跨域取用延迟 import
        from backend.domain.identity.wm_notify import parent_openid

        period_word = {
            "weekly": "上周",
            "monthly": "上月",
            "weekly_current": "本周",
            "monthly_current": "本月",
        }.get(kind, "")
        report_name = "周报" if kind.startswith("weekly") else "月报"
        NotificationService(self.db).send(
            parent_id=child.parent_id,
            scene=SCENE_REPORT_GENERATED,
            title="阅读报告已生成",
            content=f"{report_name}已生成，可查看孩子{period_word}阅读成果。",
            category=Notification.CATEGORY_REPORT,
            child_id=child.id,
            ref_type="child",
            ref_id=str(child.id),
            # P2 #21（2026-10-16，第三轮大审查）：去重键原先只有 kind → **同一孩子终身只收到一条**
            # 周报/月报通知（第二周起静默吞掉）。键里带上**报告覆盖期**（period_range 的 label，
            # 周报=上个自然周 / 月报=上个自然月），一个周期一条。
            dedup_key=f"{kind}-{period_label}",
            openid=parent_openid(self.db, child.parent_id),
        )
        self.db.commit()
        return {"path": rel, "url": f"/api/admin/uploads/{rel}", "data": data}
