# backend/domain/activity/series_service.py — 常驻活动规则与场次生成（批 308）
"""常驻活动（每周固定时间的系列课）的规则维护 + 场次自动生成/同步。

边界：
- 规则表 `activity_series` 只是模板；真正对外报名/签到/退款的仍是 `activities` 行
  （`series_id` 指向规则，生成时复制时间/地点/名额/费用/资格规则/封面）；
- 每次生成只覆盖「今天起未来 8 周」；幂等（同一规则同一开始时刻唯一索引 + 已存在跳过）；
- 修改规则时只同步「未开始且无有效报名」的场次；已有有效报名的未来场次保持原条件不追溯；
  已开始/已结束/已取消的历史场次永不自动修改；
- 99 元体验课资格（仅非会员 + 每孩子一次）的报名守卫在 `series_eligibility.py`。
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.exceptions import NotFoundError, ValidationError
from backend.domain.activity.models import (
    Activity,
    ActivityEnrollment,
    ActivitySeries,
    ActivityVisitorEnrollment,
)
from backend.domain.activity.repository import ActivitySeriesRepository
from backend.domain.activity.series_schemas import ENROLL_RULES
from backend.domain.catalog.audit_events import publish_audit

#: 生成窗口：未来 8 周（含今天起 56 天内的全部匹配日期；最多 8 场）
GENERATE_WINDOW_DAYS = 56

WEEKDAY_LABELS: dict[int, str] = {
    1: "周一",
    2: "周二",
    3: "周三",
    4: "周四",
    5: "周五",
    6: "周六",
    7: "周日",
}

ENROLL_RULE_LABELS: dict[str, str] = {
    ActivitySeries.ENROLL_RULE_STANDARD: "普通活动规则",
    ActivitySeries.ENROLL_RULE_NON_MEMBER_ONCE: "仅非会员 · 每孩子限一次",
}

#: 更新时可写的列（cover_path 走独立上传端点，不在 update 请求内）
UPDATABLE_FIELDS = (
    "title",
    "activity_type",
    "weekday",
    "start_time",
    "duration_minutes",
    "first_date",
    "end_date",
    "location",
    "max_quota",
    "fee",
    "enroll_rule",
    "member_only",
    "enroll_deadline_hours_before",
    "description",
)

#: 排期字段：任一变化 → 未来未占用场次按新排期重建/取消
SCHEDULE_FIELDS = ("weekday", "start_time", "duration_minutes", "first_date", "end_date")


def series_weekly_text(s: ActivitySeries) -> str:
    return f"每周{WEEKDAY_LABELS.get(s.weekday, '')} {s.start_time.strftime('%H:%M')}"


def _fee_display(fee) -> str:
    return "免费" if not fee else f"{fee} 元"


def _session_start(s: ActivitySeries, d: date) -> datetime:
    return datetime.combine(d, s.start_time)


def _session_deadline(s: ActivitySeries, start_at: datetime) -> datetime | None:
    hours = int(s.enroll_deadline_hours_before or 0)
    return start_at - timedelta(hours=hours) if hours > 0 else None


def _future_counts(db: Session, series_ids: list[int]) -> dict[int, int]:
    if not series_ids:
        return {}
    rows = (
        db.query(Activity.series_id, func.count(Activity.id))
        .filter(
            Activity.series_id.in_(series_ids),
            Activity.is_deleted == 0,
            Activity.status == Activity.STATUS_PUBLISHED,
            Activity.start_at > datetime.now(),
        )
        .group_by(Activity.series_id)
        .all()
    )
    return {int(sid): int(cnt) for sid, cnt in rows if sid is not None}


def series_item_view(s: ActivitySeries, future_sessions: int) -> dict:
    return {
        "id": s.id,
        "title": s.title,
        "activity_type": s.activity_type,
        "weekday": s.weekday,
        "weekday_label": WEEKDAY_LABELS.get(s.weekday, ""),
        "start_time": s.start_time.strftime("%H:%M"),
        "duration_minutes": s.duration_minutes,
        "first_date": s.first_date.isoformat(),
        "end_date": s.end_date.isoformat() if s.end_date else None,
        "location": s.location or "",
        "max_quota": s.max_quota,
        "fee": str(s.fee),
        "fee_display": _fee_display(s.fee),
        "enroll_rule": s.enroll_rule,
        "enroll_rule_label": ENROLL_RULE_LABELS.get(s.enroll_rule, s.enroll_rule),
        "member_only": bool(s.member_only),
        "enroll_deadline_hours_before": s.enroll_deadline_hours_before,
        "description": s.description,
        "cover_path": s.cover_path,
        "status": s.status,
        "weekly_text": series_weekly_text(s),
        "future_sessions": future_sessions,
        "created_at": str(s.create_time) if s.create_time else None,
    }


class ActivitySeriesService:
    def __init__(self, db: Session):
        self.db = db

    # ---------- 查询 ----------
    def _get(self, series_id: int) -> ActivitySeries:
        s = ActivitySeriesRepository(self.db).get_active(series_id)
        if not s:
            raise NotFoundError("常驻活动不存在")
        return s

    def list_series(self) -> list[dict]:
        rows = ActivitySeriesRepository(self.db).list_all()
        counts = _future_counts(self.db, [s.id for s in rows])
        return [series_item_view(s, counts.get(s.id, 0)) for s in rows]

    def get_view(self, series_id: int) -> dict:
        s = self._get(series_id)
        counts = _future_counts(self.db, [s.id])
        return series_item_view(s, counts.get(s.id, 0))

    # ---------- 校验 ----------
    def _merged_values(self, s: ActivitySeries | None, data: dict) -> dict:
        base: dict = {}
        for f in UPDATABLE_FIELDS:
            base[f] = getattr(s, f) if s is not None else None
        base.update(data)
        return base

    def _validate_values(self, v: dict, *, creating: bool) -> None:
        title = str(v.get("title") or "").strip()
        if not title:
            raise ValidationError("活动名称不能为空")
        if v.get("activity_type") not in Activity.TYPE_OPTIONS:
            raise ValidationError("活动类型不正确")
        if v.get("enroll_rule") not in ENROLL_RULES:
            raise ValidationError("报名资格规则不正确")
        weekday = int(v["weekday"])
        first_date: date = v["first_date"]
        if first_date.isoweekday() != weekday:
            raise ValidationError(
                f"首次开课日期必须是所选星期（{WEEKDAY_LABELS.get(weekday, '')}）"
            )
        if creating and first_date < date.today():
            raise ValidationError("首次开课日期不能早于今天")
        end_date: date | None = v.get("end_date")
        if end_date is not None and end_date < first_date:
            raise ValidationError("结束日期不能早于首次开课日期")

    def _normalize_values(self, v: dict) -> dict:
        out = dict(v)
        out["title"] = str(out["title"]).strip()
        out["location"] = str(out.get("location") or "").strip()
        if out["enroll_rule"] == ActivitySeries.ENROLL_RULE_NON_MEMBER_ONCE:
            # 仅非会员的体验课：member_only 无意义，强制关闭（否则会被旧校验按会员限制）
            out["member_only"] = False
        else:
            out["member_only"] = bool(out.get("member_only"))
        return out

    # ---------- 场次生成与同步 ----------
    def _occurrences(self, s: ActivitySeries, now: datetime) -> list[datetime]:
        """今天起未来 8 周内、规则匹配的全部开始时刻（严格晚于 now、不早于 first_date）。"""
        start_date = max(s.first_date, now.date())
        window_end = now.date() + timedelta(days=GENERATE_WINDOW_DAYS - 1)
        end_date = min(s.end_date, window_end) if s.end_date else window_end
        out: list[datetime] = []
        d = start_date
        while d <= end_date:
            if d.isoweekday() == s.weekday:
                start_at = _session_start(s, d)
                if start_at > now:
                    out.append(start_at)
            d += timedelta(days=1)
        return out

    def _new_session(self, s: ActivitySeries, start_at: datetime) -> Activity:
        end_at = start_at + timedelta(minutes=s.duration_minutes)
        return Activity(
            title=s.title,
            activity_type=s.activity_type,
            start_at=start_at,
            end_at=end_at,
            location=s.location or "",
            max_quota=s.max_quota,
            fee=s.fee,
            description=s.description,
            cover_path=s.cover_path,
            member_only=1 if s.member_only else 0,
            enroll_deadline=_session_deadline(s, start_at),
            status=Activity.STATUS_PUBLISHED,
            series_id=s.id,
            enroll_rule=s.enroll_rule,
            series_weekly_text=series_weekly_text(s),
        )

    def _apply_template(
        self,
        a: Activity,
        s: ActivitySeries,
        start_at: datetime,
        end_at: datetime,
        old_cover: str | None,
    ) -> None:
        a.title = s.title
        a.activity_type = s.activity_type
        a.start_at = start_at
        a.end_at = end_at
        a.location = s.location or ""
        a.max_quota = s.max_quota
        a.fee = s.fee
        a.description = s.description
        a.member_only = 1 if s.member_only else 0
        a.enroll_deadline = _session_deadline(s, start_at)
        a.enroll_rule = s.enroll_rule
        a.series_weekly_text = series_weekly_text(s)
        # 封面：单场单独换过的封面不被模板覆盖；仅当该场仍用旧模板封面（或为空）时跟随更新
        if a.cover_path is None or a.cover_path == old_cover:
            a.cover_path = s.cover_path

    def _sync_future_sessions(
        self,
        s: ActivitySeries,
        *,
        now: datetime | None = None,
        schedule_changed: bool = False,
        old_cover: str | None = None,
    ) -> dict:
        """生成/同步未来 8 周场次。只改「未开始且无有效报名」的 published 场次。

        批 317：有效报名含会员活跃报名与访客活跃登记（`registered/checked_in`），
        有访客登记的场次不得被模板同步/改期取消（否则访客已登记却场次被改或作废）。
        返回统计：generated（新建）/ updated（同步）/ cancelled（排期变更取消）/ protected（有报名保留）。
        """
        now = now or datetime.now()
        desired_starts = self._occurrences(s, now)
        desired = {st: st + timedelta(minutes=s.duration_minutes) for st in desired_starts}
        existing = (
            self.db.query(Activity)
            .filter(
                Activity.series_id == s.id,
                Activity.is_deleted == 0,
                Activity.start_at > now,
            )
            .with_for_update()
            .populate_existing()
            .order_by(Activity.start_at)
            .all()
        )
        ids = [a.id for a in existing]
        active_set: set[int] = set()
        if ids:
            rows = (
                self.db.query(ActivityEnrollment.activity_id)
                .filter(
                    ActivityEnrollment.activity_id.in_(ids),
                    ActivityEnrollment.status.in_(ActivityEnrollment.ACTIVE_STATUSES),
                    ActivityEnrollment.is_deleted == 0,
                )
                .distinct()
                .all()
            )
            active_set = {int(r[0]) for r in rows}
            visitor_rows = (
                self.db.query(ActivityVisitorEnrollment.activity_id)
                .filter(
                    ActivityVisitorEnrollment.activity_id.in_(ids),
                    ActivityVisitorEnrollment.status.in_(ActivityVisitorEnrollment.ACTIVE_STATUSES),
                    ActivityVisitorEnrollment.is_deleted == 0,
                )
                .distinct()
                .all()
            )
            active_set |= {int(r[0]) for r in visitor_rows}
        existing_starts = {a.start_at for a in existing}
        # 批 313：已软删场次仍占据同一 (series_id, start_at) 唯一槽位——不跳过会被定时任务重建
        # 或撞唯一索引 uq_activity_series_start（删除操作本身已保证无报名记录）。
        deleted_starts = {
            row[0]
            for row in self.db.query(Activity.start_at)
            .filter(
                Activity.series_id == s.id,
                Activity.is_deleted == 1,
                Activity.start_at > now,
            )
            .all()
        }
        stats = {"generated": 0, "updated": 0, "cancelled": 0, "protected": 0}
        for a in existing:
            if a.status != Activity.STATUS_PUBLISHED:
                continue  # 已取消/已结束的既有场次保持原样，不重建
            if a.id in active_set:
                stats["protected"] += 1
                continue
            if a.start_at in desired:
                self._apply_template(a, s, a.start_at, desired[a.start_at], old_cover)
                stats["updated"] += 1
            elif schedule_changed:
                a.assert_transition(Activity.STATUS_CANCELLED)
                a.status = Activity.STATUS_CANCELLED
                stats["cancelled"] += 1
        for st in desired_starts:
            if st in existing_starts or st in deleted_starts:
                continue
            self.db.add(self._new_session(s, st))
            stats["generated"] += 1
        self.db.flush()
        return stats

    def generate_for_active_series(self) -> int:
        """定时任务：为所有启用规则补齐未来 8 周场次；返回本次新建场次数。"""
        total = 0
        now = datetime.now()
        rows = (
            self.db.query(ActivitySeries)
            .filter(
                ActivitySeries.is_deleted == 0,
                ActivitySeries.status == ActivitySeries.STATUS_ACTIVE,
            )
            .all()
        )
        for s in rows:
            stats = self._sync_future_sessions(s, now=now)
            total += stats["generated"]
        if total:
            self.db.commit()
        return total

    # ---------- 管理端写操作 ----------
    def create(self, admin, req) -> dict:
        data = req.model_dump()
        self._validate_values(data, creating=True)
        values = self._normalize_values(data)
        values["member_only"] = 1 if values["member_only"] else 0
        s = ActivitySeries(
            status=ActivitySeries.STATUS_ACTIVE, **{f: values[f] for f in UPDATABLE_FIELDS}
        )
        self.db.add(s)
        self.db.flush()
        stats = self._sync_future_sessions(s, schedule_changed=False)
        publish_audit(
            self.db,
            admin=admin,
            action="activity_series.create",
            target_type="activity_series",
            target_id=str(s.id),
            detail={
                "title": s.title,
                "weekly": series_weekly_text(s),
                "fee": str(s.fee),
                "generated": stats["generated"],
            },
            reason="创建常驻活动",
        )
        self.db.commit()
        view = self._view_after_sync(s)
        return {"series": view, **stats}

    def update(self, admin, series_id: int, req) -> dict:
        s = (
            self.db.query(ActivitySeries)
            .filter(ActivitySeries.id == series_id, ActivitySeries.is_deleted == 0)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not s:
            raise NotFoundError("常驻活动不存在")
        data = req.model_dump(exclude_unset=True)
        if not data:
            return {
                "series": self.get_view(series_id),
                **{"generated": 0, "updated": 0, "cancelled": 0, "protected": 0},
            }
        old_schedule = tuple(getattr(s, f) for f in SCHEDULE_FIELDS)
        old_cover = s.cover_path
        merged = self._merged_values(s, data)
        self._validate_values(merged, creating=False)
        values = self._normalize_values(merged)
        for f in UPDATABLE_FIELDS:
            setattr(s, f, values[f])
        new_schedule = tuple(getattr(s, f) for f in SCHEDULE_FIELDS)
        schedule_changed = new_schedule != old_schedule
        stats = self._sync_future_sessions(
            s, schedule_changed=schedule_changed, old_cover=old_cover
        )
        publish_audit(
            self.db,
            admin=admin,
            action="activity_series.update",
            target_type="activity_series",
            target_id=str(s.id),
            detail={
                "fields": sorted(data.keys()),
                "weekly": series_weekly_text(s),
                **stats,
            },
            reason="编辑常驻活动",
        )
        self.db.commit()
        return {"series": self._view_after_sync(s), **stats}

    def pause(self, admin, series_id: int) -> dict:
        s = self._get(series_id)
        if s.status == ActivitySeries.STATUS_PAUSED:
            return {
                "series": self.get_view(series_id),
                "generated": 0,
                "updated": 0,
                "cancelled": 0,
                "protected": 0,
            }
        s.assert_transition(ActivitySeries.STATUS_PAUSED)
        s.status = ActivitySeries.STATUS_PAUSED
        publish_audit(
            self.db,
            admin=admin,
            action="activity_series.pause",
            target_type="activity_series",
            target_id=str(s.id),
            detail={"title": s.title},
            reason="暂停常驻活动生成",
        )
        self.db.commit()
        return {
            "series": self.get_view(series_id),
            "generated": 0,
            "updated": 0,
            "cancelled": 0,
            "protected": 0,
        }

    def resume(self, admin, series_id: int) -> dict:
        s = (
            self.db.query(ActivitySeries)
            .filter(ActivitySeries.id == series_id, ActivitySeries.is_deleted == 0)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not s:
            raise NotFoundError("常驻活动不存在")
        if s.status == ActivitySeries.STATUS_ACTIVE:
            return {
                "series": self.get_view(series_id),
                "generated": 0,
                "updated": 0,
                "cancelled": 0,
                "protected": 0,
            }
        s.assert_transition(ActivitySeries.STATUS_ACTIVE)
        s.status = ActivitySeries.STATUS_ACTIVE
        stats = self._sync_future_sessions(s, schedule_changed=False)
        publish_audit(
            self.db,
            admin=admin,
            action="activity_series.resume",
            target_type="activity_series",
            target_id=str(s.id),
            detail={"title": s.title, "generated": stats["generated"]},
            reason="恢复常驻活动生成",
        )
        self.db.commit()
        return {"series": self._view_after_sync(s), **stats}

    def upload_cover(self, admin, series_id: int, data: bytes, filename: str) -> ActivitySeries:
        from backend.common.file_storage import read_image_policy, save_activity_series_cover_jpg

        s = (
            self.db.query(ActivitySeries)
            .filter(ActivitySeries.id == series_id, ActivitySeries.is_deleted == 0)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not s:
            raise NotFoundError("常驻活动不存在")
        ext = os.path.splitext(filename or "")[1]
        if not ext:
            raise ValidationError("封面文件缺少扩展名")
        old_cover = s.cover_path
        rel = save_activity_series_cover_jpg(
            s.id, data, ext, read_image_policy(self.db, "activity_cover")
        )
        s.cover_path = rel
        # 模板封面同步到未开始且无报名的未来场次（单场单独换过的封面不被覆盖）
        self._sync_future_sessions(s, schedule_changed=False, old_cover=old_cover)
        publish_audit(
            self.db,
            admin=admin,
            action="activity_series.cover",
            target_type="activity_series",
            target_id=str(s.id),
            detail={"path": rel},
            reason="常驻活动封面上传",
        )
        self.db.commit()
        return s

    def get_cover_path(self, series_id: int) -> str | None:
        return self._get(series_id).cover_path

    def _view_after_sync(self, s: ActivitySeries) -> dict:
        counts = _future_counts(self.db, [s.id])
        return series_item_view(s, counts.get(s.id, 0))
