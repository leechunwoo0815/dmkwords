# backend/domain/reading/reservation_service.py — 预约（家长端 + 管理端/核销/善后）
"""从 service.py 拆出（god file 800 行限制，2026-10-22 第一百一十六批：打卡日历补区间后触线）。

引用路径保持：`router` / `miniapp_router` / `tasks.registry` / 测试均经 service.py
re-export，既有 import 写法不变。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend.common.config_service import ConfigService
from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.common.file_utils import book_cover_url
from backend.common.gateways.payment.types import yuan_to_cents
from backend.common.notification_models import Notification
from backend.common.notifications import (
    SCENE_RESERVATION_CANCELLED,
    SCENE_RESERVATION_EXPIRING,
    NotificationService,
)
from backend.common.sql_utils import escape_like
from backend.domain.catalog.models import Book, BookCopy
from backend.domain.circulation.borrow_gate import deposit_block_reason
from backend.domain.circulation.models import BorrowRecord
from backend.domain.identity.guards import ensure_member_archive_access
from backend.domain.identity.models import Child, Parent
from backend.domain.reading.models import CheckIn, ReadingProgress, Reservation


class ReservationService:
    def __init__(self, db: Session):
        self.db = db

    #: 「我的预约」含历史时的条数上限（P2-44 同款：上限经响应头如实告知）
    HISTORY_LIMIT = 50

    def create(self, child: Child, book_id: int) -> Reservation:
        # 锁主体行：同一孩子的并发预约串行化（E-7 提前 20260903，与 borrow/checkout
        # 同款锁序 Child 最先；Reservation 无唯一索引兜底，RC 不能替代行锁）
        child = (
            self.db.query(Child)
            .filter(Child.id == child.id, Child.is_deleted == 0)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not child:
            raise NotFoundError("孩子不存在")
        # 校验：有效会员 + 押金 + 无逾期 + 额度（在借+预约 ≤ 上限）
        if child.operation_locked:
            raise ValidationError("孩子正在转让/退会审核流程中，预约已冻结")
        if not child.is_active_member:
            raise ValidationError("仅有效会员可预约")
        # 2026-10-12 拍板（P6）：**下架/已删除的书禁预约**（PRD §4.4 既有口径，代码此前没做）
        # P1-02（2026-12-09 专家审计）：先锁 Book（锁序 Child → Book → Reservation → Copy），
        # 与删书/下架共享同一把锁，避免"检查通过后书被删"的窗口。
        from backend.domain.catalog.book_locks import lock_book
        from backend.domain.catalog.models import Book

        book = lock_book(self.db, book_id)
        if book is None or book.is_deleted:
            raise NotFoundError("书目不存在")
        if book.status != Book.STATUS_ON:
            raise ValidationError(f"《{book.title}》已下架，不能预约")
        from backend.domain.billing.models import Deposit

        dep = (
            self.db.query(Deposit)
            .filter(Deposit.child_id == child.id, Deposit.is_deleted == 0)
            .first()
        )
        # B-12（第二批 T12）：押金扣光/有未结清赔偿款与未缴纳同险；预约为线上自助操作，
        # 硬拦截无人工放行（宪法三类硬拦截例外）。
        # **第十轮 W1-1（P2，2026-10-25）**：判据改为调用借书闸的**同一份**
        # `borrow_gate.deposit_block_reason`（白名单：`paid`/`partially_deducted` 且无欠款才放行）。
        # 原实现在这里**又写了一遍**黑名单，漏掉 `refunding`/`refunded`：
        # 押金退款在途或已退未复位的孩子仍能自助预约并锁住副本 72h，到店核销时才被
        # `deposit_gate` 拦下（家长白约、别的孩子借不到）。同一判定写两遍必然漂移。
        block_reason = deposit_block_reason(
            deposit_status=dep.status if dep else None,
            deposit_unpaid_balance=(
                yuan_to_cents(dep.unpaid_balance or Decimal("0")) if dep else 0
            ),
            unpaid_status=Deposit.STATUS_UNPAID,
            fully_deducted_status=Deposit.STATUS_FULLY_DEDUCTED,
        )
        if block_reason:
            raise ValidationError(f"{block_reason}，不能预约")
        now = datetime.now()
        # 第十轮 FE-3（P3，2026-10-25）：**懒过期兜底**。超时释放原先只有调度器一条路
        # （`expire_due` 由 tasks registry 定期跑）；调度器停摆时，到期单会一直占着副本
        # （`reserved`）与孩子的借阅额度——家长约不到别的书、别的孩子也借不到那本，
        # 而本方法下面的"同书进行中"判据与额度计数都只看 `status`，于是**建单被无理由拒绝**。
        # 故在计数与锁副本之前就地释放到期单：与调度器**同一个函数**（单一来源），重复调用幂等。
        # ⚠️ 必须 `commit=False`：本行处在 Child 行锁**之内**，让 expire_due 自己 commit 会把锁提前放掉
        # （第十一轮复核抓到的回归——锁一放，下面的 dup/额度判据就退化成无锁读，双击可落两条预约）。
        # B8（2026-10-28）：只过期**本孩子**的到期单——原先是全表扫（调度停摆积压时
        # 单个建单请求会在 Child 行锁内扫全表）。调度器路径仍走全表。
        self.expire_due(commit=False, child_id=child.id)
        # 2026-09-21 甲方口径：逾期不拦截（全端统一）——原先此处对"有逾期未还"硬拦
        # （raise "有逾期未还图书，请先归还"）已按裁定移除；逾期只占借阅额度里的一个名额
        # （见 PRD §5.4 现行口径与 CLAUDE.md §二 借阅并发红线）。
        # R11-05（第十一轮，2026-10-26）：**同书在借即拒**——原先只查"同书进行中预约"，
        # 家长可给一本手上还没还的书建预约；到店核销时 `borrow()` 以"该书尚未归还"顶回，
        # 事务回滚而预约仍挂着：锁一册副本 72h + 占 1 格借阅额度 + 家长白跑一趟。
        # 判据与 `CirculationService.borrow` 同源（ACTIVE/OVERDUE）。
        borrowed = (
            self.db.query(func.count(BorrowRecord.id))
            .filter(
                BorrowRecord.child_id == child.id,
                BorrowRecord.book_id == book_id,
                BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
                BorrowRecord.is_deleted == 0,
            )
            .scalar()
        )
        if borrowed:
            raise ConflictError("该书尚未归还，不能重复借阅")
        # 同书进行中预约唯一
        dup = (
            self.db.query(func.count(Reservation.id))
            .filter(
                Reservation.child_id == child.id,
                Reservation.book_id == book_id,
                Reservation.status == Reservation.STATUS_ACTIVE,
                Reservation.is_deleted == 0,
            )
            .scalar()
        )
        if dup:
            raise ConflictError("该书已有进行中的预约")
        # 预约额度（2026-11-03 甲方改口径）：预约**不占可借额度**，改为独立上限。
        # 旧口径 `在借 + 预约 <= borrow_limit` 会让"新用户有 1 条预约就只显示可借 29"，
        # 感官上像额度算错（生产报障）。现在：借阅上限只管在借（borrow() 侧校验）；
        # 预约另有 `reservation_limit`（默认 3）防囤积；核销转借阅时再校验借阅上限。
        reservation_limit = int(ConfigService(self.db).get_value("reservation_limit", "3"))
        active_reservations = (
            self.db.query(func.count(Reservation.id))
            .filter(
                Reservation.child_id == child.id,
                Reservation.status == Reservation.STATUS_ACTIVE,
                Reservation.is_deleted == 0,
            )
            .scalar()
        )
        if active_reservations >= reservation_limit:
            raise ValidationError(
                f"预约已达上限（在约 {active_reservations} / 上限 {reservation_limit}），"
                "请先取消或等待到期"
            )

        # 锁副本
        copy = (
            self.db.query(BookCopy)
            .filter(
                BookCopy.book_id == book_id,
                BookCopy.status == BookCopy.STATUS_AVAILABLE,
                BookCopy.is_deleted == 0,
            )
            .order_by(BookCopy.id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not copy:
            raise ConflictError("该书当前无在馆副本可预约")
        hours = int(ConfigService(self.db).get_value("reservation_hours"))
        res = Reservation(
            child_id=child.id,
            book_id=book_id,
            copy_id=copy.id,
            expires_at=now + timedelta(hours=hours),
            status=Reservation.STATUS_ACTIVE,
        )
        copy.status = BookCopy.STATUS_RESERVED
        self.db.add(res)
        self.db.flush()
        # 第九轮 P1-1（2026-10-22）：**预约成功事件此前全仓没有发布方**——订阅器
        # （`tasks/notify_handlers._on_reservation_created`）与微信模板映射三件都在，
        # 唯独缺这一行：家长预约成功后永远收不到「预约成功」站内信，而接口照常 200、
        # 无审计、无死信（最典型的静默数据缺失）。同事务发布，订阅器抛错即整体回滚。
        from backend.common.events import ReservationCreatedEvent, event_bus

        event_bus.publish(
            ReservationCreatedEvent(child_id=child.id, book_id=book_id, reservation_id=res.id),
            db=self.db,
        )
        self.db.commit()
        return res

    def cancel(self, child: Child, reservation_id: int) -> Reservation:
        # P1-02（2026-12-09）：取消也会释放副本，必须与删书/借书共享 Book 锁。
        # 先用无锁定位读拿 book_id，再按 Child → Book → Reservation → Copy 加锁。
        _pre = (
            self.db.query(Reservation)
            .filter(
                Reservation.id == reservation_id,
                Reservation.child_id == child.id,
                Reservation.is_deleted == 0,
            )
            .first()
        )
        if _pre:
            from backend.domain.catalog.book_locks import lock_book
            from backend.domain.identity.lock_order import lock_child

            lock_child(self.db, child.id)
            lock_book(self.db, _pre.book_id)
        res = (
            self.db.query(Reservation)
            .filter(
                Reservation.id == reservation_id,
                Reservation.child_id == child.id,
                Reservation.is_deleted == 0,
            )
            .with_for_update()
            .populate_existing()  # P1-F4：锁定读（锁序 Child → Book → Reservation → copy）
            .first()
        )
        if not res or res.status != Reservation.STATUS_ACTIVE:
            raise ValidationError("预约不存在或状态不可取消")
        res.assert_transition(Reservation.STATUS_CANCELLED)
        res.status = Reservation.STATUS_CANCELLED
        copy = (
            self.db.query(BookCopy)
            .filter(BookCopy.id == res.copy_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if copy and copy.status == BookCopy.STATUS_RESERVED:  # 锁后当前读
            copy.status = BookCopy.STATUS_AVAILABLE
        self.db.commit()
        return res

    def expire_due(self, *, commit: bool = True, child_id: int | None = None) -> int:
        """预约超时释放（FEAT-019/PRD §4）：expired + 副本回 available + 通知家长。幂等。

        `commit=False`（第十一轮复核发现，2026-10-25）：**把提交权交回调用方**。
        为什么必须给这个开关：`create()` 先 `with_for_update()` 锁 Child 行做并发串行化，
        随后调本函数做懒过期；若本函数在这里 `commit()`，**Child 行锁会被提前释放**，
        后面的"同书进行中预约"判据与额度计数就退化成无锁读 → 并发双击可落下两条 active 预约
        （各锁一册副本、额度双扣）。调度器路径保持默认 `commit=True`（既有行为不变）。
        """
        from backend.common.events import ReservationExpiredEvent, event_bus

        now = datetime.now()
        q = self.db.query(Reservation).filter(
            Reservation.is_deleted == 0,
            Reservation.status == Reservation.STATUS_ACTIVE,
            Reservation.expires_at < now,
        )
        if child_id is not None:
            q = q.filter(Reservation.child_id == child_id)
        due = q.all()
        expired = 0
        for item in due:
            # P1-F4：逐条锁定读（锁序 Reservation → copy，与核销/取消一致）+
            # 状态守卫——已被并发核销（checked_out）的预约跳过，防把已借出副本改回 available
            res = (
                self.db.query(Reservation)
                .filter(Reservation.id == item.id)
                .with_for_update()
                .populate_existing()  # 强制用行数据刷新 identity map——due 扫描已按
                # 旧快照加载过同一行，不刷新则状态守卫读到旧值失效（并发核销漏拦）
                .first()
            )
            if not res or res.status != Reservation.STATUS_ACTIVE:
                continue
            res.assert_transition(Reservation.STATUS_EXPIRED)
            res.status = Reservation.STATUS_EXPIRED
            expired += 1
            # 批 285（七维 P2）：超时释放系统流转留审计（预约/副本/到期时刻）
            from backend.common.system_actor import system_actor
            from backend.domain.catalog.audit_events import publish_audit

            publish_audit(
                self.db,
                admin=system_actor(),
                action="reservation.expire",
                target_type="reservation",
                target_id=str(res.id),
                detail={
                    "old": Reservation.STATUS_ACTIVE,
                    "new": Reservation.STATUS_EXPIRED,
                    "task": "预约超时释放",
                    "child_id": res.child_id,
                    "book_id": res.book_id,
                    "copy_id": res.copy_id,
                    "expires_at": str(res.expires_at),
                },
                reason="预约超时自动释放",
            )
            copy = (
                self.db.query(BookCopy)
                .filter(BookCopy.id == res.copy_id)
                .with_for_update()
                .populate_existing()
                .first()
            )
            if copy and copy.status == BookCopy.STATUS_RESERVED:  # 锁后当前读
                copy.status = BookCopy.STATUS_AVAILABLE
            event_bus.publish(
                ReservationExpiredEvent(
                    child_id=res.child_id,
                    book_id=res.book_id,
                    reservation_id=res.id,
                ),
                db=self.db,
            )
        if due:
            if commit:
                self.db.commit()
            else:
                # **必须 flush**（`SessionLocal(autoflush=False)`，教训 41 同族）：不提交也要让
                # **同一事务内的后续查询**看得到本次释放，否则下面按 `status == active` 的判据
                # 仍读到旧值——`commit=False` 会退化成"释放了但没人看得见"，建单照旧被顶回。
                self.db.flush()
        # R11-c/B6：返回**真正释放**的数量——原返回扫描数，与 docstring "跳过的不在内"相反，
        # 扫描后恰有并发核销/取消时看板数字虚高。
        return expired

    def expire_remind(self) -> int:
        """预约即将到期提醒（距 expires_at ≤ remind_hours 且未过；每次预约一条）。"""
        from backend.common.config_service import ConfigService

        hours = int(ConfigService(self.db).get_value("reservation_remind_hours", "24"))
        now = datetime.now()
        window_end = now + timedelta(hours=hours)
        upcoming = (
            self.db.query(Reservation)
            .filter(
                Reservation.is_deleted == 0,
                Reservation.status == Reservation.STATUS_ACTIVE,
                Reservation.expires_at > now,
                Reservation.expires_at <= window_end,
            )
            .all()
        )
        sent = 0
        for res in upcoming:
            child = self.db.query(Child).filter(Child.id == res.child_id).first()
            if not child:
                continue
            book = self.db.query(Book).filter(Book.id == res.book_id).first()
            title = book.title if book else f"书目#{res.book_id}"
            parent = self.db.query(Parent).filter(Parent.id == child.parent_id).first()
            if NotificationService(self.db).send(
                parent_id=child.parent_id,
                scene=SCENE_RESERVATION_EXPIRING,
                title="预约即将到期",
                content=(
                    f"《{title}》的预约将于 {res.expires_at:%Y-%m-%d %H:%M} 到期，"
                    f"请尽快到馆取书，超时自动释放。"
                ),
                category=Notification.CATEGORY_RESERVATION,
                child_id=child.id,
                ref_type="reservation",
                ref_id=str(res.id),
                openid=parent.wechat_openid if parent else None,
            ):
                sent += 1
        if sent:
            self.db.commit()
        return sent

    def list_mine(self, child: Child, include_closed: bool = False) -> list[dict]:
        """家长视角预约列表。

        `include_closed=False`（默认，书架/首页/详情页用的口径）：**只回有效锁定态**——
        核销(checked_out)/取消(cancelled)/超时(expired)/异常(exception) 不进「预约中」计数。

        `include_closed=True`（「我的预约」页专用）：连**已结束**的单子一起回，按 id 倒序取
        `HISTORY_LIMIT` 条。为什么必须有（第八轮 P3 / docs/04 S35）：`docs/04` 的验收点写的是
        「家长端我的预约**显示已核销**」，而原实现只有 active 一支 → 页面里
        `checked_out/expired/cancelled` 三个徽标是**永远不会出现的死代码**，家长核销后
        预约**直接从列表消失**（"记录丢了"的观感）。默认值不变 ⇒ 既有三个消费端行为零变化。
        """
        q = (
            self.db.query(Reservation, Book)
            .join(Book, Reservation.book_id == Book.id)
            .filter(
                Reservation.child_id == child.id,
                Reservation.is_deleted == 0,
            )
        )
        if include_closed:
            q = q.order_by(Reservation.id.desc()).limit(self.HISTORY_LIMIT)
        else:
            # 书架"预约中"只显示有效锁定态（见 docstring）
            # 第十轮 FE-3（P3）：**已过期但还没被释放**的单子不算"预约中"——原先只看 status，
            # 调度器停摆时家长会看到"预约中"却到店取不到书（读路径不许装活）。这里按时间判，
            # 不必写库（写库交给 `create` 与调度器）。
            q = (
                q.filter(Reservation.status == Reservation.STATUS_ACTIVE)
                .filter(Reservation.expires_at > datetime.now())
                .order_by(Reservation.id.desc())
            )
        out = []
        for res, book in q.all():
            out.append(
                {
                    "id": res.id,
                    "book_id": book.id,
                    "title": book.title,
                    "author": book.author,
                    "cover_url": book_cover_url(book.id, book.cover_path),
                    "has_audio": bool(book.audio_path),
                    "status": res.status,
                    "expires_at": str(res.expires_at),
                }
            )
        return out


class ReservationAdminService:
    """管理端预约管理/核销 + 孩子阅读档案（WM6 手册步骤 12-14）。"""

    def __init__(self, db: Session):
        self.db = db

    #: 管理端预约列表**单页**上限（B-14：改为服务端分页后它只夹 page_size，不再截断历史单）
    ADMIN_LIST_LIMIT = 200

    def list_reservations(
        self,
        status: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = ADMIN_LIST_LIMIT,
    ) -> tuple[list[dict], int]:
        """预约管理列表（**服务端分页**，B-14）：返回 `(rows, total)`。

        默认全部；status=active 看锁定中；keyword 模糊匹配孩子名/家长名/家长手机号
        （B7，订单 keyword A5 先例同款）。`total` 是**筛选后**的总行数（与 `count()` 同口径），
        前端据此算页数——第 201 条起的历史单不再被静默挤掉。
        """
        q = (
            self.db.query(Reservation, Child, Parent)
            .join(Child, Reservation.child_id == Child.id)
            .join(Parent, Child.parent_id == Parent.id)
            .filter(Reservation.is_deleted == 0)
        )
        if status:
            q = q.filter(Reservation.status == status)
        if keyword and keyword.strip():
            kw = f"%{escape_like(keyword.strip())}%"
            q = q.filter(
                or_(
                    Child.name.ilike(kw, escape="\\"),
                    Parent.name.ilike(kw, escape="\\"),
                    Parent.phone.ilike(kw, escape="\\"),
                )
            )
        total = q.count()
        size = max(1, min(int(page_size), self.ADMIN_LIST_LIMIT))
        offset = max(0, (max(1, int(page)) - 1) * size)
        rows = q.order_by(Reservation.id.desc()).offset(offset).limit(size).all()
        book_ids = {r[0].book_id for r in rows}
        books = (
            {b.id: b for b in self.db.query(Book).filter(Book.id.in_(book_ids)).all()}
            if book_ids
            else {}
        )
        now = datetime.now()
        items = [
            {
                "id": res.id,
                "child_id": child.id,
                "child_name": child.name,
                "parent_name": parent.name,
                "parent_phone": parent.phone,
                "book_id": res.book_id,
                "book_title": books[res.book_id].title
                if res.book_id in books
                else f"#{res.book_id}",
                "copy_id": res.copy_id,
                "status": res.status,
                "created_at": res.create_time,
                "expires_at": res.expires_at,
                "expired": res.status == Reservation.STATUS_ACTIVE and res.expires_at < now,
            }
            for res, child, parent in rows
        ]
        return items, total

    def child_reading_profile(self, child_id: int) -> dict:
        """孩子档案的阅读数据（完播书单/打卡/时长）。"""
        child = self.db.query(Child).filter(Child.id == child_id, Child.is_deleted == 0).first()
        if not child:
            raise NotFoundError("孩子不存在")
        ensure_member_archive_access(child)  # 第一百九十五批：未入会/已过期/已退会不开放
        progresses = (
            self.db.query(ReadingProgress, Book)
            .join(Book, ReadingProgress.book_id == Book.id)
            .filter(
                ReadingProgress.child_id == child_id,
                ReadingProgress.finished == 1,
                ReadingProgress.is_deleted == 0,
            )
            .order_by(ReadingProgress.finished_at.desc())
            .all()
        )
        checkins = (
            self.db.query(CheckIn)
            .filter(CheckIn.child_id == child_id, CheckIn.is_deleted == 0)
            .order_by(CheckIn.checkin_date.desc())
            .all()
        )
        today_row = next((r for r in checkins if r.checkin_date == date.today()), None)
        return {
            "child_id": child.id,
            "child_name": child.name,
            "member_status": child.member_status,
            "total_finished": len(progresses),
            "total_reading_minutes": sum(p.reading_minutes for p, _ in progresses),
            "total_checkin_days": len(checkins),
            "current_streak": today_row.streak if today_row else 0,
            "finished_books": [
                {
                    "book_id": book.id,
                    "title": book.title,
                    "author": book.author,
                    "word_count": book.word_count,
                    "finished_at": p.finished_at,
                    "reading_minutes": p.reading_minutes,
                }
                for p, book in progresses
            ],
        }

    def checkout(self, admin, reservation_id: int):
        """核销预约 → 标准借书链（额度/押金/同书未还全量校验后借出锁定的副本）。"""
        # P1-F8：全局锁序统一 Child 最先（与 borrow 一致），消除 checkout 持 copy 锁
        # 进 borrow 等 Child 锁的 AB-BA 死锁窗口（本函数 Child 锁后由 borrow 重入）
        from backend.domain.identity.models import Child as ChildModel
        from backend.domain.reading.models import Reservation as _Res

        _res_pre = (
            self.db.query(_Res).filter(_Res.id == reservation_id, _Res.is_deleted == 0).first()
        )
        if _res_pre:
            self.db.query(ChildModel).filter(
                ChildModel.id == _res_pre.child_id
            ).with_for_update().populate_existing().first()
            # P1-02：核销也按 Child → Book → Reservation → Copy，与自助预约/借书/删书同向
            from backend.domain.catalog.book_locks import lock_book

            lock_book(self.db, _res_pre.book_id)
        res = (
            self.db.query(Reservation)
            .filter(Reservation.id == reservation_id, Reservation.is_deleted == 0)
            .with_for_update()
            .populate_existing()  # 顺带-1：_res_pre 已载 identity map，锁定读不刷新则守卫读旧值（E-01 防复发第 2 条）
            .first()
        )
        if not res or res.status != Reservation.STATUS_ACTIVE:
            raise ValidationError("预约不存在或状态不可核销")
        if res.expires_at < datetime.now():
            raise ValidationError("预约已超时，请先走逾期释放")
        # R11-05 同源（2026-10-26）：核销前复查"该孩子是否已在借同一本书"。新建预约已在
        # `create` 拦截；这里兜住历史预约与"预约后又在别处借到同书"的窗口——否则
        # `borrow()` 会顶回并回滚，预约仍是 active（白占副本），馆员反复核销反复失败。
        borrowed = (
            self.db.query(func.count(BorrowRecord.id))
            .filter(
                BorrowRecord.child_id == res.child_id,
                BorrowRecord.book_id == res.book_id,
                BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
                BorrowRecord.is_deleted == 0,
            )
            .scalar()
        )
        if borrowed:
            raise ConflictError("该书尚未归还，不能重复借阅（预约保持有效，请归还后再核销）")
        copy = (
            self.db.query(BookCopy)
            .filter(BookCopy.id == res.copy_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not copy or copy.status != BookCopy.STATUS_RESERVED:
            raise ConflictError("预约副本状态异常（可能已被释放）")
        # 副本 reserved→available 后走标准借书（borrow 内部 commit，一并提交预约状态）
        copy.status = BookCopy.STATUS_AVAILABLE
        res.assert_transition(Reservation.STATUS_CHECKED_OUT)
        res.status = Reservation.STATUS_CHECKED_OUT
        self.db.flush()
        from backend.domain.circulation.service import CirculationService

        record, _borrow_warnings = CirculationService(self.db).borrow(
            admin, res.child_id, copy_id=res.copy_id, isbn=None
        )
        return record, res

    def cancel_by_admin(self, admin, reservation_id: int, reason: str):
        """馆员代客取消预约（2026-12-07：小程序能做的后台都要有）。

        只允许 `active`；取消后释放锁定副本、站内信通知家长（带原因）、审计 `reservation.cancel`。
        与家长自助取消的区别：必须填原因（后台操作要可追溯）。
        """
        reason = (reason or "").strip()
        if not reason:
            raise ValidationError("请填写取消原因")
        if len(reason) > 200:
            raise ValidationError("取消原因最多 200 字")
        # P1-02：与家长取消同口径——先 Child → Book，再 Reservation → Copy
        _pre_admin = (
            self.db.query(Reservation)
            .filter(Reservation.id == reservation_id, Reservation.is_deleted == 0)
            .first()
        )
        if _pre_admin:
            from backend.domain.catalog.book_locks import lock_book
            from backend.domain.identity.lock_order import lock_child

            lock_child(self.db, _pre_admin.child_id)
            lock_book(self.db, _pre_admin.book_id)
        res = (
            self.db.query(Reservation)
            .filter(Reservation.id == reservation_id, Reservation.is_deleted == 0)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not res or res.status != Reservation.STATUS_ACTIVE:
            raise ValidationError("预约不存在或状态不可取消")
        res.assert_transition(Reservation.STATUS_CANCELLED)
        res.status = Reservation.STATUS_CANCELLED
        copy = (
            self.db.query(BookCopy)
            .filter(BookCopy.id == res.copy_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if copy and copy.status == BookCopy.STATUS_RESERVED:  # 锁后当前读
            copy.status = BookCopy.STATUS_AVAILABLE

        book = self.db.query(Book).filter(Book.id == res.book_id).first()
        child = self.db.query(Child).filter(Child.id == res.child_id).first()
        title = book.title if book else f"#{res.book_id}"
        if child:
            from backend.domain.identity.wm_notify import parent_openid

            NotificationService(self.db).send(
                parent_id=child.parent_id,
                scene=SCENE_RESERVATION_CANCELLED,
                title="预约已取消",
                content=f"《{title}》的预约已被馆员取消（原因：{reason}）。如仍需要，请重新预约。",
                category=Notification.CATEGORY_RESERVATION,
                child_id=res.child_id,
                ref_type="reservation",
                ref_id=str(res.id),
                dedup_key="ops-cancel",
                openid=parent_openid(self.db, child.parent_id),
            )
        from backend.domain.catalog.audit_events import publish_audit

        publish_audit(
            self.db,
            admin=admin,
            action="reservation.cancel",
            target_type="reservation",
            target_id=str(res.id),
            detail={"book_id": res.book_id, "child_id": res.child_id, "copy_id": res.copy_id},
            reason=reason,
        )
        self.db.commit()
        return res
