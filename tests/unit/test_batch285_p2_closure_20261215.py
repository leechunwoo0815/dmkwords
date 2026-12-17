# tests/unit/test_batch285_p2_closure_20261215.py — 批 285（七维 P2 收口）
"""钉住剩余 P2 收口项：

1. 时间/文案：报告当前周期包含今天打卡 / 报告通知四态文案 / 生词自然周 /
   小程序到期文案 / 逾期天数最小 1 / 活动提醒幂等键带开始时刻；
2. 查询性能：图书 Tab 计数单条聚合 SQL；purge 冲突映射每表一次查询；
3. 审计/通知/监控：三条系统流转审计；微信 pending 状态与补偿重跑；监控 null 未知态；
4. 权限：staff 看不到媒体体检/服务器监控/时间线（接口 403 / R13 检查器）；
5. 视图并发冲突返回 409。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from datetime import timedelta as _td
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

from backend.database import SessionLocal, engine


def _capture_sql():
    statements: list[str] = []

    def _before(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _before)
    return statements, _before


def _stop_capture(hook) -> None:
    event.remove(engine, "before_cursor_execute", hook)


# ---------------- 1. 时间/文案 ----------------


def test_current_report_includes_today_checkin(db):
    from backend.domain.growth.report_service import ReportService
    from backend.domain.identity.models import Child, Parent
    from backend.domain.reading.models import CheckIn

    parent = Parent(name="报告家长", phone="13910000001")
    db.add(parent)
    db.flush()
    child = Child(parent_id=parent.id, name="报告孩")
    db.add(child)
    db.flush()
    db.add(CheckIn(child_id=child.id, book_id=0, checkin_date=date.today()))
    db.commit()

    svc = ReportService(db)
    start, end, _label = svc.period_range("weekly_current")
    assert svc.range_summary(child, start, end, include_end_date=True)["checkin_days"] == 1, (
        "本周至今必须包含今天的打卡（原排他 end.date() 会把今天排除）"
    )
    assert svc.range_summary(child, start, end)["checkin_days"] == 0, (
        "历史区间默认口径仍为排他上界（不改变阅读圈回溯周语义）"
    )


def test_report_notification_period_wording(db, monkeypatch):
    from backend.common.notification_models import Notification
    from backend.domain.growth import report_service
    from backend.domain.identity.models import Child, Parent

    parent = Parent(name="报告家长2", phone="13910000002")
    db.add(parent)
    db.flush()
    child = Child(parent_id=parent.id, name="报告孩2")
    db.add(child)
    db.commit()

    monkeypatch.setattr(
        report_service.ReportService, "generate_image", lambda self, child, kind: "reports/x.jpg"
    )
    svc = report_service.ReportAdminService(db)
    admin = SimpleNamespace(id=1, display_name="admin", username="admin")
    expected = {
        "weekly": "周报已生成，可查看孩子上周阅读成果。",
        "monthly": "月报已生成，可查看孩子上月阅读成果。",
        "weekly_current": "周报已生成，可查看孩子本周阅读成果。",
        "monthly_current": "月报已生成，可查看孩子本月阅读成果。",
    }
    for kind, text in expected.items():
        svc.generate_for_admin(admin, child.id, kind)
        row = (
            db.query(Notification)
            .filter(
                Notification.parent_id == parent.id,
                Notification.scene == "report.generated",
                Notification.dedup_key.like(f"{kind}-%"),
            )
            .order_by(Notification.id.desc())
            .first()
        )
        assert row is not None and row.content == text, (kind, row and row.content)


def test_vocabulary_week_count_is_natural_week(db):
    from backend.domain.identity.models import Child, Parent
    from backend.domain.reading.models import Vocabulary
    from backend.domain.reading.vocabulary_service import VocabularyService

    parent = Parent(name="生词周家长", phone="13910000003")
    db.add(parent)
    db.flush()
    child = Child(parent_id=parent.id, name="生词周孩")
    db.add(child)
    db.flush()
    now = datetime.now()
    week_start = datetime.combine(now.date() - _td(days=now.weekday()), datetime.min.time())
    db.add(Vocabulary(child_id=child.id, word="thisweek", lookup_count=1, created_at=week_start))
    db.add(
        Vocabulary(
            child_id=child.id,
            word="lastweek",
            lookup_count=1,
            created_at=week_start - _td(seconds=1),
        )
    )
    db.commit()
    stats = VocabularyService(db).summary(child)
    assert stats["week_count"] == 1, "本周新增按自然周（周一 00:00 起），不是滚动 7×24h"


def test_overdue_days_rounds_up_to_one():
    from backend.common.time_utils import overdue_days

    now = datetime.now()
    assert overdue_days(now, now + timedelta(minutes=1)) == 0
    assert overdue_days(now, now - timedelta(hours=1)) == 1, "刚逾期 1 小时必须是 1 天（不为 0）"
    assert overdue_days(now, now - timedelta(hours=25)) == 2


def test_remind_overdue_under_24h_says_one_day(client, admin_headers):
    from tests.unit.test_borrow_remind_20261205 import _notifications, _overdue_record, _remind

    record_id, child_id = _overdue_record(client, admin_headers, "13800000199", days_ago=1)
    from backend.database import get_session
    from backend.domain.circulation.models import BorrowRecord

    with get_session() as db:
        rec = db.get(BorrowRecord, record_id)
        rec.due_at = datetime.now() - timedelta(hours=1)
        db.commit()
    body = _remind(client, admin_headers, record_id)
    assert body["overdue_days"] == 1, body
    rows = _notifications(child_id)
    assert rows and "已逾期 1 天" in rows[-1]["content"], rows


def test_activity_remind_dedup_key_includes_start_time(db):
    from backend.common.notification_models import Notification
    from backend.domain.activity.models import Activity, ActivityEnrollment
    from backend.domain.activity.service import ActivityService
    from backend.domain.identity.models import Child, Parent

    parent = Parent(name="活动家长", phone="13910000004")
    db.add(parent)
    db.flush()
    child = Child(parent_id=parent.id, name="活动孩")
    db.add(child)
    db.flush()
    # 固定「自然日后天 10:00」：避免接近午夜时 now+2天1小时 跨日落到 3 天后节点（CI 偶发）
    start = datetime.combine(
        datetime.now().date() + timedelta(days=2), datetime.min.time()
    ).replace(hour=10, minute=0)
    act = Activity(
        title="改期测试活动",
        activity_type="book_club",
        start_at=start,
        location="馆内",
        max_quota=10,
        fee=0,
        status=Activity.STATUS_PUBLISHED,
    )
    db.add(act)
    db.flush()
    db.add(
        ActivityEnrollment(
            activity_id=act.id,
            child_id=child.id,
            ticket_code="TK-BATCH285-1",
            status=ActivityEnrollment.STATUS_ENROLLED,
        )
    )
    db.commit()

    ActivityService(db).activity_remind()
    rows = (
        db.query(Notification)
        .filter(Notification.scene == "activity.remind", Notification.parent_id == parent.id)
        .all()
    )
    assert len(rows) == 1
    old_key = rows[0].dedup_key
    assert old_key.startswith("2:"), old_key

    # 活动改期到同一天稍晚（仍属 2 天后节点窗口）→ 必须能再提醒一次
    act.start_at = start + timedelta(hours=2)
    db.commit()
    ActivityService(db).activity_remind()
    rows = (
        db.query(Notification)
        .filter(Notification.scene == "activity.remind", Notification.parent_id == parent.id)
        .all()
    )
    assert len(rows) == 2, "改期后同节点应生成新 dedup_key（旧键已带开始时刻）"
    assert {r.dedup_key for r in rows} != {old_key}


# ---------------- 2. 查询性能 ----------------


def test_book_tab_counts_is_single_aggregate_query_and_same_counts(db):
    from backend.domain.catalog.models import Book
    from backend.domain.catalog.service import BookService

    db.add_all(
        [
            Book(
                title="Dog Alpha",
                author="A",
                isbn="9780000002851",
                word_count=100,
                status=1,
                cover_path="cover/a.jpg",
                audio_path="audio/a.mp3",
                lexile="530L-810L",
                lexile_min=530,
                lexile_max=810,
            ),
            Book(
                title="Cat Beta",
                author="B",
                isbn="9780000002852",
                word_count=200,
                status=0,
                lexile_status=1,
            ),
            Book(
                title="Dog Deleted",
                author="C",
                isbn="9780000002853",
                word_count=300,
                status=1,
                lexile="530L-810L",
                lexile_min=530,
                lexile_max=810,
                is_deleted=1,
                deleted_at=datetime.now(),
            ),
        ]
    )
    db.commit()
    svc = BookService(db)
    statements, hook = _capture_sql()
    try:
        counts = svc.tab_counts("Dog")
    finally:
        _stop_capture(hook)
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1, f"Tab 计数应合并为 1 条聚合 SQL，实 {len(selects)} 条"
    expected = {
        "all": svc._filtered_query("Dog", False, None).count(),
        "on": svc._filtered_query("Dog", False, 1).count(),
        "off": svc._filtered_query("Dog", False, 0).count(),
        "ar": svc._filtered_query("Dog", True, None).count(),
        "no_cover": svc._filtered_query("Dog", False, None, no_cover=True).count(),
        "no_audio": svc._filtered_query("Dog", False, None, no_audio=True).count(),
        "quiz_incomplete": svc._filtered_query("Dog", False, None, quiz_incomplete=True).count(),
        "lexile_pending": svc._filtered_query("Dog", False, None, lexile_pending=True).count(),
        "lexile_invalid": svc._filtered_query("Dog", False, None, lexile_invalid=True).count(),
        "lexile_todo": svc._filtered_query("Dog", False, None, lexile_todo=True).count(),
        "ar_irregular": svc._filtered_query("Dog", False, None, ar_irregular=True).count(),
        "deleted": svc._filtered_query("Dog", False, None, deleted=True).count(),
    }
    assert counts == expected


def test_purge_conflict_map_query_count_constant(db):
    from backend.domain.catalog.models import Book
    from backend.domain.catalog.purge import history_conflict_map
    from backend.domain.reading.models import ReadingProgress

    ids: list[int] = []
    for i in range(5):
        b = Book(
            title=f"清理批{i}",
            isbn=f"978000000286{i}",
            word_count=100,
            status=1,
            is_deleted=1,
            deleted_at=datetime.now(),
        )
        db.add(b)
        db.flush()
        ids.append(b.id)
    db.add(
        ReadingProgress(
            child_id=1,
            book_id=ids[0],
            intervals="[]",
            coverage_seconds=0,
            total_seconds=0,
            last_position=0,
        )
    )
    db.commit()

    statements, hook = _capture_sql()
    try:
        one = history_conflict_map(db, [ids[0]])
    finally:
        _stop_capture(hook)
    one_selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    statements, hook = _capture_sql()
    try:
        many = history_conflict_map(db, ids)
    finally:
        _stop_capture(hook)
    many_selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(one_selects) == len(many_selects) == 11, (len(one_selects), len(many_selects))
    assert one[ids[0]] and not many[ids[1]]

    from backend.domain.catalog.deleted_bulk import purge_preview

    preview = purge_preview(db)
    assert preview["total_deleted"] == 5
    assert preview["blocked"] == 1 and preview["deletable"] == 4


# ---------------- 3. 审计 / 微信 pending / 监控未知态 ----------------


def test_member_expire_writes_audit(db):
    from backend.domain.admin.models import AuditLog
    from backend.domain.identity.models import Child, Parent
    from backend.domain.identity.service import ChildService

    parent = Parent(name="过期家长", phone="13910000005")
    db.add(parent)
    db.flush()
    child = Child(
        parent_id=parent.id,
        name="过期孩",
        member_status=Child.MEMBER_FORMAL,
        member_expire=date.today() - timedelta(days=1),
    )
    db.add(child)
    db.commit()
    assert ChildService(db).expire_due_members() == 1
    log = (
        db.query(AuditLog)
        .filter(AuditLog.action == "child.member_expire", AuditLog.target_id == str(child.id))
        .one()
    )
    detail = json.loads(log.detail)
    assert detail["from"] == Child.MEMBER_FORMAL
    assert detail["to"] == Child.MEMBER_EXPIRED
    assert log.actor_id == 0


def test_reservation_expire_writes_audit(db):
    from backend.domain.admin.models import AuditLog
    from backend.domain.catalog.models import Book, BookCopy
    from backend.domain.identity.models import Child, Parent
    from backend.domain.reading.models import Reservation
    from backend.domain.reading.reservation_service import ReservationService

    parent = Parent(name="预约家长", phone="13910000006")
    db.add(parent)
    db.flush()
    child = Child(parent_id=parent.id, name="预约孩")
    db.add(child)
    book = Book(title="预约书", isbn="9780000002859", word_count=100, status=1)
    db.add(book)
    db.flush()
    copy = BookCopy(book_id=book.id, copy_code="CPY-B285-1", status=BookCopy.STATUS_RESERVED)
    db.add(copy)
    db.flush()
    res = Reservation(
        child_id=child.id,
        book_id=book.id,
        copy_id=copy.id,
        expires_at=datetime.now() - timedelta(hours=1),
        status=Reservation.STATUS_ACTIVE,
    )
    db.add(res)
    db.commit()
    assert ReservationService(db).expire_due() == 1
    log = (
        db.query(AuditLog)
        .filter(AuditLog.action == "reservation.expire", AuditLog.target_id == str(res.id))
        .one()
    )
    detail = json.loads(log.detail)
    assert detail["book_id"] == book.id
    # 批 290A（P0-06 / S663）：old/new + 统一系统任务 actor
    assert detail["old"] == Reservation.STATUS_ACTIVE
    assert detail["new"] == Reservation.STATUS_EXPIRED
    assert log.actor_name == "系统任务", log.actor_name


def test_overdue_mark_writes_audit(db):
    from backend.domain.admin.models import AuditLog
    from backend.domain.circulation.models import BorrowRecord
    from backend.domain.circulation.service import CirculationService

    rec = BorrowRecord(
        child_id=999001,
        copy_id=999001,
        book_id=999001,
        borrowed_at=datetime.now() - timedelta(days=2),
        due_at=datetime.now() - timedelta(hours=2),
        status=BorrowRecord.STATUS_ACTIVE,
    )
    db.add(rec)
    db.commit()
    CirculationService(db).overdue_mark()
    db.expire_all()
    log = (
        db.query(AuditLog)
        .filter(AuditLog.action == "borrow.overdue_mark", AuditLog.target_id == str(rec.id))
        .one()
    )
    detail = json.loads(log.detail)
    assert detail["child_id"] == 999001
    # 批 290A（P0-06 / S663）：old/new + 统一系统任务 actor
    assert detail["old"] == BorrowRecord.STATUS_ACTIVE
    assert detail["new"] == BorrowRecord.STATUS_OVERDUE
    assert log.actor_name == "系统任务", log.actor_name


def test_wechat_pending_status_and_retry(monkeypatch):
    from backend.common import notifications as notif
    from backend.common.notification_models import Notification
    from backend.domain.identity.models import Parent
    from backend.tasks import wechat_pending_retry as retry_mod

    db = SessionLocal()
    try:
        parent = Parent(name="微信家长", phone="13910000007", wechat_openid="openid-b285")
        db.add(parent)
        db.commit()
        parent_id = parent.id

        monkeypatch.setattr(notif, "_dispatch_pending", lambda pending: None)
        assert notif.NotificationService(db).send(
            parent_id=parent_id,
            scene="p285.pending",
            title="待派发",
            content="内容",
            category=Notification.CATEGORY_OTHER,
            openid="openid-b285",
        )
        db.commit()
        row = db.query(Notification).filter(Notification.scene == "p285.pending").one()
        assert row.wechat_status == Notification.WECHAT_PENDING, row.wechat_status

        captured: list = []
        monkeypatch.setattr(
            retry_mod, "_dispatch_pending", lambda pending: captured.extend(pending)
        )
        # 历史 none 行绝不进入补偿
        db.add(
            Notification(
                parent_id=parent_id,
                scene="p285.none",
                title="历史",
                content="x",
                category=Notification.CATEGORY_OTHER,
                wechat_status=Notification.WECHAT_NONE,
                create_time=datetime.now() - timedelta(days=1),
            )
        )
        db.commit()
        n = retry_mod.retry_pending_wechat(db, min_age_seconds=-1)
        assert n == 1 and len(captured) == 1
        assert captured[0][0] == row.id
        assert captured[0][3] == "openid-b285", "补偿重派必须带上家长 openid"
    finally:
        db.close()


def test_monitor_today_totals_unknown_on_failure_and_live_null(monkeypatch, client, admin_headers):
    from backend.domain.admin import monitor_service as ms

    class _BoomDb:
        def execute(self, *a, **k):
            raise RuntimeError("db down")

        def rollback(self):
            pass

    out = ms._today_totals(_BoomDb())
    assert out == {"requests_today": None, "errors_today": None}, (
        "取数失败必须是未知（null），不是 0"
    )

    ms.reset_caches()
    monkeypatch.setattr(
        ms, "_today_totals", lambda db: {"requests_today": None, "errors_today": None}
    )
    try:
        r = client.get("/api/admin/system/live", headers=admin_headers)
        assert r.status_code == 200, r.text
        assert r.json()["app"]["requests_today"] is None
        assert r.json()["app"]["errors_today"] is None
    finally:
        ms.reset_caches()


# ---------------- 4. 权限 / 检查器 ----------------


def test_staff_cannot_access_ops_surfaces(client, admin_headers, staff_headers):
    assert client.get("/api/admin/media/health", headers=staff_headers).status_code == 403
    assert client.get("/api/admin/system/live", headers=staff_headers).status_code == 403
    assert client.get("/api/admin/system/history", headers=staff_headers).status_code == 403
    assert client.get("/api/admin/media/health", headers=admin_headers).status_code == 200
    assert client.get("/api/admin/system/live", headers=admin_headers).status_code == 200


def test_frontend_permission_gates_present():
    from pathlib import Path

    taskboard = Path("admin-web/src/pages/TaskBoard.tsx").read_text(encoding="utf-8")
    assert 'hasPermission(permissions, "ops.view")' in taskboard
    assert "{canOps && <DeadLetterPanel />}" in taskboard
    assert "{canOps && <MediaHealthPanel />}" in taskboard
    drawer = Path("admin-web/src/pages/member/ChildProfileDrawer.tsx").read_text(encoding="utf-8")
    assert 'hasPermission(permissions, "audit.view")' in drawer
    meta = Path("admin-web/src/permissions.ts").read_text(encoding="utf-8")
    assert '{ path: "/system-monitor", perm: "ops.view" }' in meta


def test_saved_view_integrity_error_becomes_409(monkeypatch):
    from backend.common.exceptions import ConflictError
    from backend.domain.admin import saved_view_service as svc

    class _Q:
        def filter(self, *a, **k):
            return self

        def first(self):
            return None

    class _Db:
        rolled = False

        def query(self, *a, **k):
            return _Q()

        def add(self, row):
            self.row = row

        def flush(self):
            raise IntegrityError("insert", {}, Exception("dup"))

        def rollback(self):
            self.rolled = True

    db = _Db()
    with pytest.raises(ConflictError, match="同名视图已存在"):
        svc.create_view(db, SimpleNamespace(id=1), "books", "并发同名", {"tab": "on"}, False)
    assert db.rolled is True
