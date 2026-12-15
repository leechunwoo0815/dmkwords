# backend/domain/circulation/reminders.py — 借阅到期提醒（定时任务体）
"""为什么单开（与 `reading/reservation_ops.py` 同一处置）：`circulation/service.py` 触及架构关
god-file 上限（>800 行），把"定时任务体"这类**与请求链无关**的自洽逻辑分出来。

调用方：`tasks/registry`（每日任务）→ `CirculationService.book_due_remind()` → 本函数。

已知挂账（**未修，下一批**）：`docs/审查报告-全量-2026-10-15.md` P2 #18——补发窗口重叠会让
**当天到期**的记录同时命中"0 天"与"1 天"两个节点，从而发两条站内信（两节点 dedup_key 不同）。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from backend.common.batch import commit_every, fetch_by_ids
from backend.common.config_service import ConfigService
from backend.common.exceptions import NotFoundError, ValidationError
from backend.common.notification_models import Notification
from backend.common.notifications import SCENE_BORROW_DUE_REMIND, NotificationService
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.catalog.models import Book
from backend.domain.circulation.models import BorrowRecord
from backend.domain.identity.models import Child, Parent


def book_due_remind(db: Session) -> int:
    """借阅即将到期提醒（due_remind_days 节点；每节点一次）。

    补发窗口（P2-5，2026-10-09 审查）：每个节点向前放宽 1 天，停机一整天也能补发；
    文案按**实际剩余天数**算。

    幂等键（P1-2，2026-10-18）：`f"{节点}:{到期日}"`——**必须带周期**。原先只放节点值
    `str(days)`，而 `ref_id` 是借阅行 id（终身不变）→ 续借后第二周期走到同一节点时判重命中，
    提醒被**静默**吞掉（家长以为提醒过）。

    P2-41（2026-10-20 第八轮）：**消 N+1 + 分块提交**。原先每条记录各查
    `Child`/`Book`/`Parent`（3N 条 SELECT）+ 每条一次通知存在性 SELECT（第 4N 条），
    6000 条 = 2.4 万条 SQL；现在三张表各一次 `IN`、已发键一次 `IN` 预取，
    查询数与记录数解耦，且每 `BATCH_COMMIT_CHUNK` 条提交一次（不再整批单事务持锁数十秒）。
    """
    remind_days = [
        int(x)
        for x in ConfigService(db).get_value("due_remind_days", "5,3,1,0").split(",")
        if x.strip() != ""
    ]
    if not remind_days:
        return 0
    today = datetime.now().date()
    sent = 0
    done = 0
    catchup = timedelta(days=1)
    nodes = sorted(set(remind_days))
    for idx, days in enumerate(nodes):
        target = today + timedelta(days=days)
        # P2 #18（2026-10-16，第三轮大审查）：**节点窗口必须互不重叠**。原实现每个节点都向前放宽
        # 1 天（补发窗口），于是相邻整数节点（1 与 0）的窗口都盖住"今天到期"这一档 → 同一条记录
        # 命中两个节点、发**两条**站内信（两节点 dedup_key 不同，唯一索引拦不住）。
        # 修法：低边界取 `max(节点-1天, 上一个更小节点的 target+1天)`——补发能力保留（最低节点与
        # 间隔 ≥2 天的节点窗口不变），只是不再与更紧迫的节点抢同一天。
        lower = target - catchup
        if idx > 0:
            prev_target = today + timedelta(days=nodes[idx - 1])
            lower = max(lower, prev_target + timedelta(days=1))
        records = (
            db.query(BorrowRecord)
            .filter(
                BorrowRecord.is_deleted == 0,
                BorrowRecord.status == BorrowRecord.STATUS_ACTIVE,
                BorrowRecord.due_at >= lower,
                BorrowRecord.due_at < target + timedelta(days=1),
            )
            .all()
        )
        if not records:
            continue
        # 批量上下文（P2-41）：三张表各一次 IN + 已发键一次 IN（原先是 4N 条 SELECT）
        kids = {c.id: c for c in fetch_by_ids(db, Child, [r.child_id for r in records])}
        books = {b.id: b for b in fetch_by_ids(db, Book, [r.book_id for r in records])}
        parents = {p.id: p for p in fetch_by_ids(db, Parent, [c.parent_id for c in kids.values()])}
        already = NotificationService.existing_keys(
            db,
            scene=SCENE_BORROW_DUE_REMIND,
            ref_type="borrow_record",
            ref_ids=[r.id for r in records],
        )
        for rec in records:
            done += 1
            child = kids.get(rec.child_id)
            if not child:
                continue
            if (str(rec.id), f"{days}:{rec.due_at:%Y%m%d}", child.parent_id) in already:
                continue  # 该节点该周期已发过（本任务每小时跑一次，存量记录占绝大多数）
            book = books.get(rec.book_id)
            title = book.title if book else f"书目#{rec.book_id}"
            parent = parents.get(child.parent_id)
            actual_days = (rec.due_at.date() - today).days
            label = (
                "今天"
                if actual_days == 0
                else (f"{actual_days} 天后" if actual_days > 0 else f"已逾期 {abs(actual_days)} 天")
            )
            if NotificationService(db).send(
                parent_id=child.parent_id,
                scene=SCENE_BORROW_DUE_REMIND,
                title="借阅到期提醒",
                content=f"《{title}》将于{label}（{rec.due_at:%Y-%m-%d}）到期，请及时归还或续借。",
                category=Notification.CATEGORY_BORROW,
                child_id=child.id,
                ref_type="borrow_record",
                ref_id=str(rec.id),
                dedup_key=f"{days}:{rec.due_at:%Y%m%d}",
                openid=parent.wechat_openid if parent else None,
            ):
                sent += 1
            commit_every(db, done)
    if sent:
        db.commit()
    return sent


def remind_overdue(db: Session, admin, record_id: int, reason: str = "") -> dict:
    """馆员手动催还（F-02/B-19，2026-12-05 外部审查 P1）。

    为什么需要它：逾期名单只有"看"，通知全靠 `overdue_mark` 定时任务（每 300 秒一轮、
    按**到期日**去重）——馆员在借阅台看到某本特别急的书想立刻提醒家长，没有任何入口，
    只能等下一轮任务、或者打电话。

    口径（三条，缺一条都会被滥用或被静默吞掉）：
    1. **只对真逾期**（`due_at < now` 且状态 ACTIVE/OVERDUE）生效，未逾期 422——催还一条
       还没到期的书会让家长困惑，也会把"催"这个动作贬值；
    2. **每天每行最多一次**：`dedup_key = f"manual:{YYYYMMDD}"`，靠通知唯一索引去重
       （与定时任务 `overdue:{到期日}` 是不同键，互不吞并：任务发过的当天仍可人工再催一次）；
    3. **必留审计**（`borrow.remind`）：谁在什么时候催了哪条，家长若反馈"没收到"可回溯。
    """
    from datetime import datetime

    from backend.common.notification_models import Notification
    from backend.common.notifications import SCENE_BORROW_OVERDUE, NotificationService
    from backend.domain.circulation.models import BorrowRecord
    from backend.domain.identity.models import Child, Parent

    record = db.get(BorrowRecord, record_id)
    if not record or record.is_deleted:
        raise NotFoundError("借阅记录不存在")
    if record.status not in (BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE):
        raise ValidationError("该借阅已归还/已处理，无需催还")
    now = datetime.now()
    if record.due_at >= now:
        raise ValidationError("该书尚未逾期，无需催还")

    child = db.get(Child, record.child_id)
    parent = db.get(Parent, child.parent_id) if child else None
    if not child or not parent:
        raise NotFoundError("孩子或家长档案不存在，无法发送提醒")
    book = db.get(Book, record.book_id)
    title = book.title if book else f"书目#{record.book_id}"
    from backend.common.time_utils import overdue_days as calc_overdue_days

    overdue_days = calc_overdue_days(now, record.due_at)

    sent = NotificationService(db).send(
        parent_id=child.parent_id,
        scene=SCENE_BORROW_OVERDUE,
        title="图书逾期提醒（馆员催还）",
        content=(
            f"《{title}》已逾期 {overdue_days} 天未还（到期日 {record.due_at:%Y-%m-%d}），"
            f"请尽快带孩子到馆归还。"
        ),
        category=Notification.CATEGORY_BORROW,
        child_id=child.id,
        ref_type="borrow_record",
        ref_id=str(record.id),
        dedup_key=f"manual:{now:%Y%m%d}",
        openid=parent.wechat_openid if parent else None,
    )

    publish_audit(
        db,
        admin=admin,
        action="borrow.remind",
        target_type="borrow_record",
        target_id=str(record.id),
        detail={
            "child_id": child.id,
            "book_title": title,
            "overdue_days": overdue_days,
            "sent": sent,
        },
        reason=(reason or "").strip() or "馆员催还",
    )
    db.commit()
    return {
        "record_id": record.id,
        "sent": sent,
        "overdue_days": overdue_days,
        "detail": "已发送催还提醒" if sent else "今天已催过这本书，未重复发送",
    }
