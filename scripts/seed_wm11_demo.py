# scripts/seed_wm11_demo.py — WM11 演示数据一键重建（UX 返工 Q5 裁决）
"""覆盖四态供验收：通知（未读/已读 × wechat skipped/failed/sent）、
运行记录（success/failed/skipped）、任务"从未运行"态（不造即天然存在）。

幂等：INSERT IGNORE（唯一索引去重），可重跑。用法：python -m scripts.seed_wm11_demo
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.orm import Session

from backend.common.notification_models import Notification, TaskRunLog
from backend.database import SessionLocal
from backend.domain.admin.models import AdminUser
from backend.domain.identity.models import Child, Order, Parent

#: 演示家长的 mock openid（仅开发/演示库；生产 openid 来自微信一键登录 code2session）
DEMO_OPENID = "mock_openid_demo_parent"


def _demo_mock_openid() -> str:
    """演示家长的 mock openid——**只在没有真实微信凭据时**预置。

    为什么加这个条件（2026-10-08）：一旦 `.env` 配了真实 `WECHAT_APP_ID`/`WECHAT_APP_SECRET`，
    演示家长就该走**真微信一键登录**（真 openid）。此时若还预置 mock openid，真号来绑会撞
    "该手机号已绑定其他微信，请联系馆员处理"——本地反而用不了真登录（实测踩到）。
    """
    from backend.config import get_settings

    s = get_settings()
    if (s.WECHAT_APP_ID or "").strip() and (s.WECHAT_APP_SECRET or "").strip():
        return ""
    return DEMO_OPENID


def _ensure_demo_parent(db: Session) -> Parent:
    row = db.query(Parent).filter(Parent.phone == "13800008888").first()
    mock_openid = _demo_mock_openid()
    if row:
        # WM12-C（审查 P0-3 口径）+ 2026-10-08：线上支付只允许**已绑微信**的家长。没有真实凭据时
        # 预置 mock openid（否则本地 mock 通道没法演练"点立即开通"）；有真实凭据时留空，
        # 让演示家长走真微信一键登录绑定。
        if mock_openid and not (row.wechat_openid or "").strip():
            row.wechat_openid = mock_openid
            db.commit()
        return row
    p = Parent(name="演示家长", phone="13800008888", wechat_openid=mock_openid or None)
    db.add(p)
    db.flush()
    return p


def _ensure_demo_child(db: Session, parent: Parent) -> None:
    """演示孩（C45 配套）：无孩子时 member 页功能网格不渲染，补一个 formal 孩让演示完整。"""
    from backend.domain.identity.models import Child

    exists = db.query(Child).filter(Child.parent_id == parent.id, Child.is_deleted == 0).first()
    if exists:
        # WM13 验收第二链配套：确保演示孩有一笔 paid 订单可供"申请退款→撤销"反例
        # （否则步骤 9 无单可退；幂等按 order_no 前缀查）
        child = exists
        has_paid = (
            db.query(Order)
            .filter(
                Order.child_id == child.id,
                Order.order_no.like("WM11-DEMO-%"),
                Order.is_deleted == 0,
            )
            .first()
        )
        if not has_paid:
            db.add(
                Order(
                    order_no=f"WM11-DEMO-{int(datetime.now().timestamp())}",
                    order_type=Order.TYPE_OBSERVATION,
                    parent_id=parent.id,
                    child_id=child.id,
                    amount=Decimal("500.00"),
                    status=Order.STATUS_PAID,
                )
            )
            db.commit()
        return
    today = datetime.now().date()
    db.add(
        Child(
            parent_id=parent.id,
            name="演示孩",
            english_name="Demo",
            member_status=Child.MEMBER_FORMAL,
            member_start=today - timedelta(days=30),
            member_expire=today + timedelta(days=335),
        )
    )
    db.flush()


def _ensure_rank_demo_child(db: Session, parent: Parent):
    """榜单演示专用孩子（2026-12-14，甲方拍板 A）。

    为什么单独建：`_ensure_demo_circle_rank` 的周榜剧本要给“有真实词账”的孩子补两本书，
    原先借的是**演示孩**——于是榜单补数会按周把演示孩词账从 109,320 抬到 18 万级，
    撞 `check_demo_baseline` 的固定口径（`error_list` §二百一十八）。改用独立孩子承载周榜，
    演示孩的 5 笔口径不再被污染。按 (parent, 姓名) 幂等，重启不会重复建。
    """
    from backend.domain.identity.models import Child

    row = (
        db.query(Child)
        .filter(Child.parent_id == parent.id, Child.name == "榜单孩", Child.is_deleted == 0)
        .first()
    )
    if row is not None:
        return row
    today = datetime.now().date()
    child = Child(
        parent_id=parent.id,
        name="榜单孩",
        english_name="Ranker",
        member_status=Child.MEMBER_FORMAL,
        member_start=today - timedelta(days=40),
        member_expire=today + timedelta(days=325),
    )
    db.add(child)
    db.flush()
    print("c 榜单演示孩已建（独立于演示孩，避免榜单补数污染基线）", flush=True)
    return child


DEMO_BOOKS = [
    # (isbn, title, author, word_count, ar, grade, topic, audio_isbn)
    (
        "9780394800165",
        "Green Eggs and Ham",
        "Dr. Seuss",
        100,
        "1.5",
        "5-6岁（幼儿园大班）",
        "韵文启蒙",
        "9782000000001",
    ),
    (
        "9780399226908",
        "The Very Hungry Caterpillar",
        "Eric Carle",
        220,
        "2.6",
        "5-6岁（幼儿园大班）",
        "自然认知",
        "9782000000002",
    ),
    (
        "9780060254926",
        "Where the Wild Things Are",
        "Maurice Sendak",
        330,
        "3.4",
        "7-8岁（小学低年级）",
        "想象力",
        "9782000000003",
    ),
    (
        "9780545582889",
        "Dog Man",
        "Dav Pilkey",
        2500,
        "2.3",
        "7-8岁（小学低年级）",
        "幽默桥梁书",
        "9780545582889",
    ),
    (
        "9780064400558",
        "Charlotte's Web",
        "E.B. White",
        4200,
        "4.4",
        "9-10岁（小学中年级）",
        "友谊成长",
        "9782000000001",
    ),
    (
        "9780590353427",
        "Harry Potter and the Sorcerer's Stone",
        "J.K. Rowling",
        78000,
        "5.5",
        "11-12岁（小学高年级）",
        "奇幻章节书",
        "9782000000002",
    ),
]


def _ensure_demo_books(db: Session) -> None:
    """6 本上架演示书目（C48 配套）：带音频（复用 uploads 现有文件）+ 各 2 副本，
    让图书馆/详情/预约/借阅/测验链路都有像样的测试数据。按 ISBN 幂等。"""
    from backend.common.file_storage import _mp3_duration
    from backend.domain.catalog.models import Book, BookCopy, QuizQuestion
    from scripts.seed_demo_library import (
        gen_cover,
        make_questions,
        store_cover,
    )

    for isbn, title, author, words, ar, grade, topic, audio_isbn in DEMO_BOOKS:
        # 查重含软删行（ISBN 唯一索引不含 is_deleted，软删行会挡 INSERT——C50 同族）：
        # 命中软删行直接复活，不重复建书
        existing = db.query(Book).filter(Book.isbn == isbn).first()
        if existing is not None:
            if existing.is_deleted:
                existing.is_deleted = 0
                existing.status = Book.STATUS_ON
            # 2026-09-15：存量行缺封面当场补。这 5 本由本函数建，而 seed 链里
            # seed_demo_library 的「缺封面补齐」跑在**本函数之前** → 它们的封面
            # 从来没人补，前端一直落 📕 emoji 兜底（图书馆首屏全是红小人书）。
            if not existing.cover_path:
                existing.cover_path = store_cover(
                    existing, gen_cover(title, author, existing.id, topic)
                )
            db.flush()
            continue
        audio_rel = f"book_audio/{audio_isbn}/audio.mp3"
        try:
            with open(f"uploads/{audio_rel}", "rb") as fh:
                duration = _mp3_duration(fh.read())
        except OSError:
            continue  # 音频文件缺失则跳过该书（保持脚本可重跑）
        if duration <= 0:
            duration = 60
        book = Book(
            isbn=isbn,
            title=title,
            author=author,
            word_count=words,
            ar_level=ar,
            grade=grade,
            topic=topic,
            status=Book.STATUS_ON,
            audio_path=audio_rel,
            audio_duration_seconds=duration,
        )
        db.add(book)
        db.flush()
        # 建书即给封面（同 seed_demo_library 口径）——否则本批书永久无封面
        book.cover_path = store_cover(book, gen_cover(title, author, book.id, topic))
        for seq in (1, 2):
            db.add(
                BookCopy(
                    book_id=book.id,
                    copy_code=f"DEMO-{isbn}-{seq}",
                    status=BookCopy.STATUS_AVAILABLE,
                )
            )
        db.flush()

    # 演示书缺题则补（测验链路可测；幂等：只给 0 题的书补）。
    # ⚠️ 必须在**建书循环之后**跑（E-20260912-07）——原实现放在循环之前，全新 seed 时
    # 这些书还不存在 → 建出来的书 0 题，只有"第二次跑 seed"才会被补上（演示环境长期缺题）。
    demo_isbns = [row[0] for row in DEMO_BOOKS]
    for b in db.query(Book).filter(Book.isbn.in_(demo_isbns), Book.is_deleted == 0).all():
        if db.query(QuizQuestion).filter(QuizQuestion.book_id == b.id).count() == 0:
            db.add_all(make_questions(b))
            db.flush()


def _ensure_demo_deposit(db: Session, child) -> None:
    """演示押金（C45 配套）：无押金时预约/借阅被守卫拦截，补 paid 押金让链路可测。"""
    from backend.domain.billing.models import Deposit, DepositLedger

    exists = db.query(Deposit).filter(Deposit.child_id == child.id, Deposit.is_deleted == 0).first()
    if exists:
        return
    dep = Deposit(
        child_id=child.id,
        amount=1200,
        available_amount=1200,
        deducted_amount=0,
        supplemented_total=0,
        status=Deposit.STATUS_PAID,
        unpaid_balance=0,
    )
    db.add(dep)
    db.flush()
    db.add(
        DepositLedger(
            deposit_id=dep.id,
            entry_type=DepositLedger.ENTRY_PAY,
            amount=1200,
            balance_after=1200,
            reason="演示押金缴纳",
        )
    )
    db.flush()


def _ensure_demo_icon_carrier_orders(db: Session, child) -> None:
    """小程序「我的订单」图标载体（G5，2026-09-23）：**押金单（wallet）+ 自定义单（receipt）**。

    为什么必须造：订单页按 `order_type` 选图标（`wallet`=押金 / `receipt`=其余），而演示库只有
    observation_fee / formal_fee / activity_fee 三类 → 两枚资产**从未被渲染过**（等于画完没验）。
    **不能删分支**：押金单（`order_service.TYPE_DEPOSIT`）与自定义单（`TYPE_CUSTOM`）在生产都能被
    真实创建，删了就是把可达路径藏起来。

    口径：押金单金额读标准配置 `deposit_amount`（与 `_ensure_demo_deposit` 造的 Deposit 同源），
    状态 paid 与"押金已缴 1200"一致；**刻意不调 confirm**——那会二次建 Deposit + Ledger。
    幂等：按 (child, order_type) 查重。
    """
    from decimal import Decimal

    from backend.common.config_service import ConfigService
    from backend.domain.admin.models import AdminUser
    from backend.domain.identity.models import Order, Parent

    parent = db.query(Parent).filter(Parent.id == child.parent_id, Parent.is_deleted == 0).first()
    if parent is None:
        return
    admin = db.query(AdminUser).filter(AdminUser.username == "admin").first()
    # 押金单金额读**标准配置**（与 billing/service.py 同一读法），不手拍数字
    deposit_amount = Decimal(ConfigService(db).get_value("deposit_amount"))
    plans = (
        (Order.TYPE_DEPOSIT, deposit_amount, "演示数据：入会押金单（订单页 wallet 图标载体）"),
        (
            Order.TYPE_CUSTOM,
            Decimal("200.00"),
            "演示数据：图书损耗赔偿（自定义单，receipt 图标载体）",
        ),
    )
    for order_type, amount, remark in plans:
        exists = (
            db.query(Order)
            .filter(
                Order.child_id == child.id,
                Order.order_type == order_type,
                Order.is_deleted == 0,
            )
            .first()
        )
        if exists:
            continue
        db.add(
            Order(
                order_no=f"DEMO-ICON-{order_type[:6].upper()}-{child.id}",
                order_type=order_type,
                parent_id=parent.id,
                child_id=child.id,
                amount=amount,
                status=Order.STATUS_PAID,
                pay_method="scan",
                paid_at=datetime.now() - timedelta(days=30),
                paid_by=admin.id if admin else None,
                remark=remark,
            )
        )
        db.flush()
    print("c 订单图标载体就位（押金单 / 自定义单）", flush=True)


def _ensure_demo_borrow(db: Session, child) -> None:
    """演示在借（书架「在借」tab 演示）：借出第一本上架书的一个副本，另留一册可约。"""
    from backend.domain.catalog.models import Book, BookCopy
    from backend.domain.circulation.models import BorrowRecord

    if (
        db.query(BorrowRecord)
        .filter(
            BorrowRecord.child_id == child.id,
            BorrowRecord.status == BorrowRecord.STATUS_ACTIVE,
            BorrowRecord.is_deleted == 0,
        )
        .first()
    ):
        return
    book = db.query(Book).filter(Book.is_deleted == 0, Book.status == Book.STATUS_ON).first()
    if not book:
        return
    copies = (
        db.query(BookCopy)
        .filter(BookCopy.book_id == book.id, BookCopy.is_deleted == 0)
        .order_by(BookCopy.id)
        .all()
    )
    while len(copies) < 2:
        copy = BookCopy(
            book_id=book.id,
            copy_code=f"DEMO-{book.id}-{len(copies) + 1}",
            status=BookCopy.STATUS_AVAILABLE,
        )
        db.add(copy)
        db.flush()
        copies.append(copy)
    borrow_copy = next((c for c in copies if c.status == BookCopy.STATUS_AVAILABLE), copies[0])
    borrow_copy.status = BookCopy.STATUS_BORROWED
    db.add(
        BorrowRecord(
            child_id=child.id,
            copy_id=borrow_copy.id,
            book_id=book.id,
            due_at=datetime.now() + timedelta(days=25),
            status=BorrowRecord.STATUS_ACTIVE,
        )
    )
    db.flush()


def _ensure_demo_growth(db: Session, child) -> None:
    """演示成长数据（小程序 v5 首页任务台配套）：打卡 3 天 + 积分流水 + 在借书 40%
    听读进度。词数入账不再单表直插（E-20260904-01：假 passed 曾致三表断链），
    统一走 _ensure_demo_quiz_journey 真链路三态。幂等：先查后插/IGNORE。"""
    from backend.domain.catalog.models import Book
    from backend.domain.circulation.models import BorrowRecord
    from backend.domain.growth.models import ChildGrowthState, WordsLedger
    from backend.domain.reading.models import CheckIn, ReadingProgress

    books = (
        db.query(Book)
        .filter(Book.is_deleted == 0, Book.status == Book.STATUS_ON, Book.word_count > 0)
        .order_by(Book.id)
        .limit(3)
        .all()
    )
    if not books:
        return

    # 2) 打卡近 3 天（先查后插）
    have = {
        c.checkin_date
        for c in db.query(CheckIn)
        .filter(CheckIn.child_id == child.id, CheckIn.is_deleted == 0)
        .all()
    }
    for i in (0, 1, 2):
        day = (datetime.now() - timedelta(days=i)).date()
        if day in have:
            continue
        db.add(
            CheckIn(
                child_id=child.id,
                checkin_date=day,
                book_id=books[0].id,
                streak=3 - i,
                created_at=datetime.combine(day, datetime.min.time()) + timedelta(hours=19),
            )
        )

    # 3) 在借书 40% 听读进度（先查后插）
    borrow = (
        db.query(BorrowRecord)
        .filter(
            BorrowRecord.child_id == child.id,
            BorrowRecord.status == BorrowRecord.STATUS_ACTIVE,
            BorrowRecord.is_deleted == 0,
        )
        .first()
    )
    if (
        borrow
        and not db.query(ReadingProgress)
        .filter(ReadingProgress.child_id == child.id, ReadingProgress.book_id == borrow.book_id)
        .first()
    ):
        pbook = db.query(Book).filter(Book.id == borrow.book_id).first()
        total = int(pbook.audio_duration_seconds or 6) if pbook else 6
        cov = max(1, int(total * 0.4))
        intervals_json = f"[[0,{cov}]]"
        db.add(
            ReadingProgress(
                child_id=child.id,
                book_id=borrow.book_id,
                # total 用书真实音频时长（20260830：硬编码 20s 与 4-6s 真音频不符，
                # 完播判定 coverage/total 永远不可达 → "永远读不完"）
                intervals=intervals_json,
                coverage_seconds=cov,
                total_seconds=total,
                finished=0,
                last_position=cov,
                last_report_at=datetime.now(),
            )
        )

    # 4) ChildGrowthState 同步（等级由词数决定，演示量级保持 A）——
    #    words_total 用真实入账口径（E-20260904-01：不再按书单求和）
    words_total = (
        db.query(func.sum(WordsLedger.word_count))
        .filter(WordsLedger.child_id == child.id, WordsLedger.is_deleted == 0)
        .scalar()
        or 0
    )
    state = db.query(ChildGrowthState).filter(ChildGrowthState.child_id == child.id).first()
    if not state:
        state = ChildGrowthState(child_id=child.id, level="A")
        db.add(state)
    state.words_total = words_total
    state.books_total = len(books)
    state.points_total = 10
    db.flush()


def _ensure_demo_quiz_journey(db: Session, child) -> None:
    """插修9-R7（E-20260904-01）：演示测验旅程真链路三态——演示/测试数据禁止
    只插单表造业务终态（假 passed 无 QuizAttempt/无进度曾致金卡 0 分、首进无卡、
    弹窗被拦，用户实测三项全撞）。三表一致（ReadingProgress/QuizAttempt/
    WordsLedger）且时间戳错开禁同秒（同秒批量即假数据特征）；按 title 稳定定位
    防 id 漂移；只动演示孩的演示书目，其余数据（如 book 6 用户真实通过全链）
    严禁触碰。幂等：progress 按 (child,book) upsert 对齐目标态，attempt 先查后插，
    words 唯一索引 IGNORE。

    2026-09-17 扩两本（用户「没达到的就是没达到」）：10 万词里程碑原先由
    `_ensure_demo_circle` **手插** MilestoneAward 造出来，而演示孩只有 78,220 词
    → 等级与勋章页「10万词」显示已解锁、同页却写「有效词数 78220」自相矛盾
    （docs/项目交接 问题清单第 7 条早记过）。现改为让演示孩**真的**读过 10 万词：
    加 Matilda(12,100) + Diary of a Wimpy Kid(12,000) → 102,320 词，
    勋章由真实判定链补发（见 _ensure_demo_circle），页面口径才自洽。
    顺带修掉既有数据合理性问题：3 本书 78,220 词（单靠 Harry Potter 78,000 拉动）
    此前被记为「显得荒谬」，5 本 102,320 词才像真读出来的。"""
    from backend.domain.catalog.models import Book
    from backend.domain.growth.models import QuizAttempt, WordsLedger
    from backend.domain.reading.models import ReadingProgress

    # (title 前缀, 是否读完, 答对数, 总题数, 是否通过)
    targets = (
        ("Brown Bear", True, 5, 5, 1),  # 金卡：best_score=100 → 五星
        ("Chicka Chicka", True, 3, 5, 0),  # 蓝卡：测过未过，attempts_left=2
        ("Corduroy", False, 0, 0, 0),  # 灰态：读到 60%
        ("Matilda", True, 5, 5, 1),  # 真实词数 12,100：抬过 10 万里程碑节点
        ("Diary of a Wimpy", True, 5, 5, 1),  # 真实词数 12,000：同上
    )
    # 19 号 T-C：同表循环同秒也是假数据特征（book1/2 submitted_at 曾同秒）——
    # 逐书递增 3 小时，跨表+同表全错开
    for idx, (prefix, finished, score, total_q, passed) in enumerate(targets):
        book = db.query(Book).filter(Book.is_deleted == 0, Book.title.like(f"{prefix}%")).first()
        if not book:
            continue
        total = int(book.audio_duration_seconds or 6)
        cov = total if finished else max(1, int(total * 0.6))
        now = datetime.now() - timedelta(hours=idx * 3)

        # 1) ReadingProgress：读完/读到一半（upsert 对齐目标态——旧演示行可能是
        #    任意态，强制收敛到演示语义）
        progress = (
            db.query(ReadingProgress)
            .filter(ReadingProgress.child_id == child.id, ReadingProgress.book_id == book.id)
            .first()
        )
        finished_at = now - timedelta(days=3, hours=2) if finished else None
        if progress:
            progress.intervals = f"[[0,{cov}]]"
            progress.coverage_seconds = cov
            progress.total_seconds = total
            progress.finished = 1 if finished else 0
            progress.finished_at = finished_at
            progress.last_position = cov
            progress.last_report_at = now - timedelta(hours=1)
        else:
            db.add(
                ReadingProgress(
                    child_id=child.id,
                    book_id=book.id,
                    intervals=f"[[0,{cov}]]",
                    coverage_seconds=cov,
                    total_seconds=total,
                    finished=1 if finished else 0,
                    finished_at=finished_at,
                    last_position=cov,
                    last_report_at=now - timedelta(hours=1),
                )
            )
        db.flush()
        if not finished:
            continue  # 未读完：不测验不入账（locked 灰态）

        # 2) QuizAttempt（先查后插；submitted_at 与 words created_at 错开）
        attempt = (
            db.query(QuizAttempt)
            .filter(QuizAttempt.child_id == child.id, QuizAttempt.book_id == book.id)
            .first()
        )
        if not attempt:
            db.add(
                QuizAttempt(
                    child_id=child.id,
                    book_id=book.id,
                    score=score,
                    total_questions=total_q,
                    passed=passed,
                    snapshot="[]",
                    submitted_at=now - timedelta(days=2, hours=5),
                )
            )
            db.flush()

        # 3) WordsLedger：仅通过书入账（get_quiz 的 passed_before 判定源）
        if passed:
            db.execute(
                mysql_insert(WordsLedger)
                .values(
                    child_id=child.id,
                    book_id=book.id,
                    word_count=book.word_count,
                    source="quiz",
                    created_at=now - timedelta(days=2, hours=3),
                )
                .prefix_with("IGNORE")
            )
    db.flush()


def _ensure_demo_fav_reservation(db: Session, child) -> None:
    """演示收藏 2 本 + 预约历史 1 条（书架页三 tab 有真实数据可验）。先查后插幂等。

    **2026-09-21 修数据自相矛盾**（用户目视发现"可借 27 而不是 28"）：原实现在
    "词数最大的书"上给演示孩锁了一册，而 `_ensure_demo_t41_data` 又把"id 最大的书"
    改成逾期借出——两处独立取书，撞到同一本时会产生**同一孩子既在借又预约**、
    **预约锁着的副本却是 borrowed** 的鬼状态（核销必然报"副本状态异常"），
    且那条预约永远占着 1 个额度（30−2−1=27）。
    现在：演示孩只留一条 **已借出（checked_out）** 的预约历史（不占额度、可演示"借到即释放"），
    在用的 active 预约挂到观察期孩（预约管理仍有活单可核销）。"""
    from backend.domain.catalog.models import Book
    from backend.domain.reading.models import Favorite, Reservation

    if (
        not db.query(Favorite)
        .filter(Favorite.child_id == child.id, Favorite.is_deleted == 0)
        .first()
    ):
        fav_books = (
            db.query(Book)
            .filter(Book.is_deleted == 0, Book.status == Book.STATUS_ON, Book.word_count > 500)
            .order_by(Book.word_count.desc())
            .limit(2)
            .all()
        )
        for b in fav_books:
            db.add(Favorite(child_id=child.id, book_id=b.id))
        db.flush()
    from backend.domain.catalog.models import BookCopy

    # 演示孩：**已借出**的预约历史（不占额度；正好演示"预约成功借阅 → 预约转已借出"）
    if (
        not db.query(Reservation)
        .filter(Reservation.child_id == child.id, Reservation.is_deleted == 0)
        .first()
    ):
        book_done = (
            db.query(Book)
            .filter(Book.is_deleted == 0, Book.status == Book.STATUS_ON, Book.word_count > 1000)
            .order_by(Book.word_count.desc())
            .first()
        )
        if book_done is not None:
            # copy_id 是 NOT NULL（表结构如此）——历史行也得指一册；随便指该书当前一册即可，
            # 它已借出/已还都不影响：这条只是"预约成功借阅过"的历史留痕。
            any_copy = (
                db.query(BookCopy)
                .filter(BookCopy.book_id == book_done.id, BookCopy.is_deleted == 0)
                .order_by(BookCopy.id)
                .first()
            )
            if any_copy is not None:
                db.add(
                    Reservation(
                        child_id=child.id,
                        book_id=book_done.id,
                        copy_id=any_copy.id,
                        status=Reservation.STATUS_CHECKED_OUT,
                        expires_at=datetime.now() - timedelta(days=1),
                    )
                )
                db.flush()


def _pick_idle_book_for(db, owner, Book, BookCopy):
    """给指定孩子挑一本"在馆可约"且他自己没在借、也没被别人约定的书（预约演示数据用）。"""
    from backend.domain.circulation.models import BorrowRecord
    from backend.domain.reading.models import Reservation

    held = {
        row[0]
        for row in db.query(BorrowRecord.book_id)
        .filter(
            BorrowRecord.child_id == owner.id,
            BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
            BorrowRecord.is_deleted == 0,
        )
        .all()
    }
    reserved_books = {
        row[0]
        for row in db.query(Reservation.book_id)
        .filter(Reservation.status == Reservation.STATUS_ACTIVE, Reservation.is_deleted == 0)
        .all()
    }
    candidates = (
        db.query(Book)
        .filter(Book.is_deleted == 0, Book.status == Book.STATUS_ON, Book.word_count > 1000)
        .order_by(Book.word_count.asc())
        .limit(30)
        .all()
    )
    for b in candidates:
        if b.id in held or b.id in reserved_books:
            continue
        copy = (
            db.query(BookCopy)
            .filter(
                BookCopy.book_id == b.id,
                BookCopy.status == BookCopy.STATUS_AVAILABLE,
                BookCopy.is_deleted == 0,
            )
            .first()
        )
        if copy is not None:
            return b, copy
    return None, None


def _render_demo_observation_images(child, issue: int, courses: list[str]) -> list[bytes]:
    """演示评估报告图字节：统一由 render_report 按当前品牌渲染（seed 新建与刷新共用）。"""
    from scripts.gen_demo_progress_report import render_report

    label = child.english_name or child.name
    return [
        render_report(
            student=label,
            teacher="Demo Teacher",
            course=course,
            year=str(datetime.now().year),
            issue=issue,
            comment=(
                f"{label} has been very engaged and shows "
                "great effort in reading. Phonics and listening are progressing well, "
                "and attention in class is steady. Speaking more during activities will "
                "help pronunciation and overall fluency."
            ),
        )
        for course in courses
    ]


def _refresh_demo_observation_images(
    db: Session, child, report, issue: int, courses: list[str]
) -> bool:
    """批 316：已有演示报告按当前品牌重渲图片（仅对种子 remark 精确命中的报告）。

    图片走内容寻址：品牌/版式未变 → 路径相同、零 DB 变更；品牌变更 → 新路径写库，
    旧文件仅在没有任何报告再引用时由 `_cleanup_unreferenced` 清理。
    """
    import json

    from backend.common.file_storage import read_image_policy, save_observation_image
    from backend.domain.identity.observation_service import ObservationReportService

    policy = read_image_policy(db, "doc")
    new_paths = [
        save_observation_image(child.id, data, ".jpg", policy)
        for data in _render_demo_observation_images(child, issue, courses)
    ]
    old_paths = json.loads(report.images or "[]")
    if new_paths == old_paths:
        return False
    report.images = json.dumps(new_paths, ensure_ascii=False)
    db.commit()
    stale = [p for p in old_paths if p not in set(new_paths)]
    if stale:
        ObservationReportService(db)._cleanup_unreferenced(stale)
    return True


def _ensure_demo_observation_reports(db: Session) -> None:
    """WM10/FEAT-066：给演示孩子造**评估报告图**（2026-09-21 补）。

    **为什么必须 seed 造**：PRD §3.3 承诺"报告会展示在小程序的孩子档案页"，
    而报告页唯一的验收点是"家长看得清吗"——此前库中**一张报告图都没有**，
    现场只能靠管理端手传才看得到页面（T47-2 同族缺口：验收路径没有载体）。

    载体（与 docs/04 §10.3 增补表 5 对齐）：
      观察期孩 = 2 期（第 1 期 1 张；第 2 期 2 张 + 评语）→ 验"最新展开 / 往期折叠 / 多页页码"
      待评估孩 = 1 期（1 张 + 评语）→ 验"单期不出现往期区"
      押金孩   = 0 期 → 空态载体

    真实链路造数（E-20260904-01 铁律）：走 `ObservationReportService.upload`（存档 + 审计 + 通知），
    图片由 `scripts/gen_demo_progress_report.render_report` 按外教报告真实形态（竖版 1:1.40）生成。
    幂等：该孩子已有报告即整段跳过——**不覆盖用户手传的报告**。
    批 316（2026-12-25）：已有**演示报告**（`remark` 与种子计划精确匹配）按最新品牌重渲图片
    （内容寻址同名幂等；旧图仅在本报告更新后不再被任何报告引用时清理），用户手传报告不动。
    """
    import io

    from backend.domain.admin.models import AdminUser
    from backend.domain.identity.models import Child, ObservationReport
    from backend.domain.identity.observation_service import ObservationReportService

    wm3_parent = (
        db.query(Parent).filter(Parent.phone == "13800007777", Parent.is_deleted == 0).first()
    )
    admin = db.query(AdminUser).filter(AdminUser.username == "admin").first()
    if not (wm3_parent and admin):
        return

    plans = (
        (
            "观察期孩",
            [
                (
                    1,
                    "第一阶段：字母与拼读启蒙。听音辨音准确，每次到馆都能安静坐下来读完整本小书。",
                    ["Butterfly A"],
                ),
                (
                    2,
                    "第二阶段：能读完整本分级读物，朗读流畅度明显提升，开始主动用英文回答问题。",
                    ["Butterfly B", "Butterfly B"],
                ),
            ],
        ),
        (
            "待评估孩",
            [(1, "观察期小结：进步稳定，建议进入正式会员阶段继续保持每日听读。", ["Ladybird A"])],
        ),
    )

    class _DemoFile:
        """满足 `ObservationReportService.upload` 的鸭子类型（filename + file.read()）。"""

        def __init__(self, filename: str, data: bytes):
            self.filename = filename
            self.file = io.BytesIO(data)

    svc = ObservationReportService(db)
    created = refreshed = 0
    for child_name, issues in plans:
        child = (
            db.query(Child)
            .filter(
                Child.parent_id == wm3_parent.id, Child.name == child_name, Child.is_deleted == 0
            )
            .first()
        )
        if child is None:
            continue
        existing_rows = (
            db.query(ObservationReport)
            .filter(ObservationReport.child_id == child.id, ObservationReport.is_deleted == 0)
            .all()
        )
        by_remark = {r.remark: r for r in existing_rows if r.remark}
        for issue, remark, courses in issues:
            existing = by_remark.get(remark)
            if existing is not None:
                if _refresh_demo_observation_images(db, child, existing, issue, courses):
                    refreshed += 1
                continue
            files = [
                _DemoFile(f"progress_report_{issue}_{i}.jpg", data)
                for i, data in enumerate(
                    _render_demo_observation_images(child, issue, courses), start=1
                )
            ]
            res = svc.upload(admin, child, files, remark)
            # 期次要有"时间跨度"才看得懂：第 1 期回拨 28 天（与 seed 的"相对日期每次新鲜"同惯例，
            # 例：临期孩 = today+3）。不这么做两期同日期，家长看不出"一期一期攒起来"的意思。
            if issue < len(issues):
                row = db.query(ObservationReport).filter(ObservationReport.id == res["id"]).first()
                if row is not None:
                    row.created_at = datetime.now() - timedelta(days=28 * (len(issues) - issue))
                    db.commit()
            created += 1
    if created or refreshed:
        print(
            f"c WM10 评估报告演示数据：新建 {created} 期 / 刷新图片 {refreshed} 期"
            "（观察期孩 2 期 / 待评估孩 1 期）",
            flush=True,
        )


def _ensure_watcher_active_reservation(db: Session) -> None:
    """给**观察期孩**造一条在用的预约（预约管理页有活单可核销）。

    **为什么单独一个函数、且必须在 WM3 家族建完之后调用**：本段原先是塞在
    `_ensure_demo_fav_reservation` 里的，而它在 `_ensure_demo_wm3_states` **之前**跑——
    那时观察期孩还不存在，整段被静默跳过（演示现场"预约管理只有一条已借出历史"就是这么来的）。
    seed 的顺序就是契约：跨段依赖必须按建序排（教训 65 的同族）。
    """
    from backend.domain.catalog.models import Book, BookCopy
    from backend.domain.identity.models import Child
    from backend.domain.reading.models import Reservation

    wm3_parent = (
        db.query(Parent).filter(Parent.phone == "13800007777", Parent.is_deleted == 0).first()
    )
    if not wm3_parent:
        return
    watcher = (
        db.query(Child)
        .filter(Child.parent_id == wm3_parent.id, Child.name == "观察期孩", Child.is_deleted == 0)
        .first()
    )
    if not watcher:
        return
    already = (
        db.query(Reservation)
        .filter(
            Reservation.child_id == watcher.id,
            Reservation.status == Reservation.STATUS_ACTIVE,
            Reservation.is_deleted == 0,
        )
        .first()
    )
    if already:
        return
    pick, copy = _pick_idle_book_for(db, watcher, Book, BookCopy)
    if pick is None or copy is None:
        return
    copy.status = BookCopy.STATUS_RESERVED
    db.add(
        Reservation(
            child_id=watcher.id,
            book_id=pick.id,
            copy_id=copy.id,
            status=Reservation.STATUS_ACTIVE,
            expires_at=datetime.now() + timedelta(hours=72),
        )
    )
    db.flush()


def _ensure_locked_book_carrier(db: Session) -> None:
    """S21 载体（2026-09-23 走表实测后补）：造一本**没有任何在馆副本**的书。

    为什么必须造：`scan` 的判定顺序是「在馆副本 → 借出」**优先于**「别人预约锁定 → 拦截」，
    所以只要那本书还剩一册 available，扫它就**永远看不到**拦截文案——2026-09-23 走过表时
    全库 **0 本**"零在馆副本"的书，只能用临时把闲置副本改「维护」的办法才把这条分支走通。
    这里把它做成常态载体：在既有「观察期孩的在用预约」之上，把该书剩余的 available 副本
    预约给**另一个** WM3 演示孩子 → 该书全部副本 reserved ⇒ 扫它必命中「已被 X 预约锁定」。

    幂等：该书已有 ≥2 条 ACTIVE 预约即跳过；候选副本必须 `available` 且未被别的预约占
    （C6：跨段取数互相排除，别造"预约锁着已借出副本"这类鬼状态）。
    """
    from backend.domain.catalog.models import Book, BookCopy
    from backend.domain.identity.models import Child as ChildModel
    from backend.domain.reading.models import Reservation

    base = (
        db.query(Reservation)
        .filter(
            Reservation.status == Reservation.STATUS_ACTIVE,
            Reservation.is_deleted == 0,
            Reservation.expires_at >= datetime.now(),
        )
        .order_by(Reservation.id)
        .first()
    )
    if base is None:
        return
    book = db.query(Book).filter(Book.id == base.book_id, Book.is_deleted == 0).first()
    if book is None:
        return
    actives = (
        db.query(Reservation)
        .filter(
            Reservation.book_id == book.id,
            Reservation.status == Reservation.STATUS_ACTIVE,
            Reservation.is_deleted == 0,
            Reservation.expires_at >= datetime.now(),
        )
        .all()
    )
    if len(actives) >= 2:
        return  # 已是"全锁"态（幂等）
    taken = {r.copy_id for r in actives}
    free_copies = [
        c
        for c in (
            db.query(BookCopy)
            .filter(
                BookCopy.book_id == book.id,
                BookCopy.is_deleted == 0,
                BookCopy.status == BookCopy.STATUS_AVAILABLE,
            )
            .order_by(BookCopy.id)
            .all()
        )
        if c.id not in taken
    ]
    if not free_copies:
        return
    wm3_parent = (
        db.query(Parent).filter(Parent.phone == "13800007777", Parent.is_deleted == 0).first()
    )
    if wm3_parent is None:
        return
    taker = (
        db.query(ChildModel)
        .filter(
            ChildModel.parent_id == wm3_parent.id,
            ChildModel.name == "待评估孩",
            ChildModel.is_deleted == 0,
            ChildModel.id != base.child_id,
        )
        .first()
    )
    if taker is None:
        return
    copy = free_copies[0]
    copy.status = BookCopy.STATUS_RESERVED
    db.add(
        Reservation(
            child_id=taker.id,
            book_id=book.id,
            copy_id=copy.id,
            status=Reservation.STATUS_ACTIVE,
            expires_at=datetime.now() + timedelta(hours=72),
        )
    )
    db.flush()
    print(f"c S21 载体就位：《{book.title}》已无在馆副本（第 2 条预约：{taker.name}）", flush=True)


def _upsert_notification(db: Session, parent: Parent, **kw) -> None:
    stmt = mysql_insert(Notification).values(
        parent_id=parent.id,
        child_id=kw.get("child_id"),
        scene=kw["scene"],
        category=kw["category"],
        title=kw["title"],
        content=kw["content"],
        ref_type=kw.get("ref_type", ""),
        ref_id=kw.get("ref_id", ""),
        dedup_key=kw.get("dedup_key", "1"),
        read_at=kw.get("read_at"),
        wechat_status=kw.get("wechat_status", Notification.WECHAT_SKIPPED),
        wechat_error=kw.get("wechat_error", "通道未启用（演示）"),
        create_time=kw.get("create_time", datetime.now()),
    )
    db.execute(stmt.prefix_with("IGNORE"))
    # 已存在则回写展示态（演示可刷新）
    if kw.get("wechat_status") == Notification.WECHAT_FAILED:
        db.execute(
            update(Notification)
            .where(
                Notification.parent_id == parent.id,
                Notification.scene == kw["scene"],
                Notification.ref_id == kw.get("ref_id", ""),
                Notification.is_deleted == 0,
            )
            .values(
                wechat_status=kw["wechat_status"], wechat_error=kw.get("wechat_error", "演示失败")
            )
        )


def _upsert_run(
    db: Session, task_name: str, status: str, processed: int, error: str | None, when: datetime
) -> None:
    stmt = mysql_insert(TaskRunLog).values(
        task_name=task_name,
        started_at=when,
        finished_at=when + timedelta(seconds=3),
        status=status,
        processed=processed,
        error=error,
        create_time=when,
    )
    db.execute(stmt.prefix_with("IGNORE"))


def _ensure_demo_wm3_states(db: Session) -> None:
    """W10：WM3 异常态演示覆盖（幂等）——observation/pending_evaluation/expired 孩 + 1 笔待人工确认订单。

    expired 孩 = member_status formal + member_expire 昨天（D1 读时即时判定，不写 expired 状态）。
    """
    import time
    from decimal import Decimal

    from backend.domain.identity.models import Child

    parent = db.query(Parent).filter(Parent.phone == "13800007777", Parent.is_deleted == 0).first()
    if not parent:
        parent = Parent(name="WM3异常态演示", phone="13800007777")
        db.add(parent)
        db.flush()
    today = datetime.now().date()

    def ensure_child(name: str, status: str, expire, clock_days_ago: int = 0) -> Child:
        c = (
            db.query(Child)
            .filter(Child.parent_id == parent.id, Child.name == name, Child.is_deleted == 0)
            .first()
        )
        if not c:
            c = Child(parent_id=parent.id, name=name, member_expire=expire)
            db.add(c)
            db.flush()
        # 第十轮 W3-05（P2）：会员状态必须走**唯一写口** `set_member_status`——原先直构
        # `Child(member_status=...)` 会留下 `pending_evaluation_at=NULL` 的"时钟为空"行，
        # 而周名单/待办判据含 `pending_evaluation_at IS NOT NULL`
        # （`identity/service.py::pending_evaluation_weekly`）→ 演示孩**永远**不出现在
        # 「待评估超过 N 天」名单与馆员待办里，且不会自愈（状态不变则时钟不写）。
        c.set_member_status(status)
        c.member_expire = expire
        if clock_days_ago and c.pending_evaluation_at:
            # 演示可见性：阈值 `pending_evaluation_remind_days` 默认 7 天，时钟取"当下"的话
            # 这条能力要等一周才看得见 → 回拨到阈值之外（内容会写"待评估已 N 天"）。
            c.pending_evaluation_at = datetime.now() - timedelta(days=clock_days_ago)
        return c

    obs = ensure_child("观察期孩", Child.MEMBER_OBSERVATION, today + timedelta(days=30))
    pend = ensure_child("待评估孩", Child.MEMBER_PENDING_EVALUATION, None, clock_days_ago=8)
    expired = ensure_child("过期孩", Child.MEMBER_FORMAL, today - timedelta(days=1))
    # WM3-D2：临期孩（formal + today+3，相对日期每次 seed 都新鲜）——验收第 19 步橙字「剩 3 天」
    expiring = ensure_child("临期孩", Child.MEMBER_FORMAL, today + timedelta(days=3))

    # 插修2 用户拍板 A：演示孩补配套订单（真实化——会员状态由订单收款驱动，
    # 真实链路 formal/observation 必有订单；否则 B1 守卫按"无订单"放行编辑删除，
    # 出现「正式会员可删」的假象）。幂等：按 child_id+type+status 查存在即跳过。

    # 插修4-X5：paid_at 按孩错开天数——比例退「剩余天数」在预估/可退卡片上可见
    # （全今天则永远接近全额，验收看不出按天折算）；exists 分支同步归一，重 seed 生效。
    def ensure_paid_order(child: Child, order_type: str, amount: str, days_ago: int = 0) -> None:
        paid_at = datetime.now() - timedelta(days=days_ago)
        exists = (
            db.query(Order)
            .filter(
                Order.child_id == child.id,
                Order.order_type == order_type,
                Order.status == Order.STATUS_PAID,
                Order.is_deleted == 0,
            )
            .first()
        )
        if exists:
            exists.paid_at = paid_at
            return
        admin_id = db.query(AdminUser).filter(AdminUser.username == "admin").first()
        db.add(
            Order(
                order_no=f"WM3-DEMO-P-{int(time.time() * 1000) % 10**10}-{child.id}",
                order_type=order_type,
                parent_id=parent.id,
                child_id=child.id,
                amount=Decimal(amount),
                status=Order.STATUS_PAID,
                pay_method="scan",
                paid_at=paid_at,
                paid_by=admin_id.id if admin_id else None,
                remark="演示数据：配套已支付订单（状态真实化）",
            )
        )
        db.flush()

    ensure_paid_order(obs, Order.TYPE_OBSERVATION, "500.00", days_ago=10)
    ensure_paid_order(pend, Order.TYPE_OBSERVATION, "500.00", days_ago=5)
    ensure_paid_order(expiring, Order.TYPE_FORMAL, "6000.00", days_ago=100)
    pending_order = (
        db.query(Order)
        .filter(
            Order.child_id == expired.id,
            Order.status == Order.STATUS_PENDING_MANUAL,
            Order.is_deleted == 0,
        )
        .first()
    )
    if not pending_order:
        db.add(
            Order(
                order_no=f"WM3-DEMO-{int(time.time())}",
                order_type=Order.TYPE_FORMAL,
                parent_id=parent.id,
                child_id=expired.id,
                amount=Decimal("6000.00"),
                status=Order.STATUS_PENDING_MANUAL,
            )
        )
    db.commit()
    print("c WM3 异常态演示：观察/待评估/过期孩 + 待确认订单", flush=True)


def _ensure_demo_t41_data(db: Session, child) -> None:
    """R3（插修 15）：T41 六项复核/押金动线演示数据——此前 seed 无逾期书与
    独立押金孩，目视无法复验复核拦截。真实链路造数（E-20260904-01 铁律）：
    ① 演示孩 1 本逾期借阅（BorrowRecord OVERDUE + due_at 过去 3 天 + copy borrowed）
    ② 独立押金孩（WM3 异常态家长名下 formal + _ensure_demo_deposit 复用）。"""
    from backend.domain.catalog.models import Book, BookCopy
    from backend.domain.circulation.models import BorrowRecord
    from backend.domain.identity.models import Child

    # ① 逾期书（title 定位演示书——19 号 T-B 教训：不占 id 前位）
    overdue_exists = (
        db.query(BorrowRecord)
        .filter(
            BorrowRecord.child_id == child.id,
            BorrowRecord.status == BorrowRecord.STATUS_OVERDUE,
            BorrowRecord.is_deleted == 0,
        )
        .first()
    )
    if not overdue_exists:
        from backend.domain.reading.models import Reservation

        # 挑"逾期演示书"的两条硬约束（2026-09-21 修：原实现只按 id 取最大的书，会与
        # 预约块/其他孩子的在借撞车，造出"同一孩子既借又约"或"锁着的副本已借出"的鬼状态）：
        #  ① 该孩子名下不能已有这本书的进行中借阅（同书重复借本身就违反借书守卫）
        #  ② 这本书不能有任何在用预约（否则逾期借出会占掉别人锁定中的副本）
        held = {
            row[0]
            for row in db.query(BorrowRecord.book_id)
            .filter(
                BorrowRecord.child_id == child.id,
                BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
                BorrowRecord.is_deleted == 0,
            )
            .all()
        }
        reserved_books = {
            row[0]
            for row in db.query(Reservation.book_id)
            .filter(Reservation.status == Reservation.STATUS_ACTIVE, Reservation.is_deleted == 0)
            .all()
        }
        book = None
        copy = None
        for cand in (
            db.query(Book)
            .filter(Book.is_deleted == 0, Book.status == Book.STATUS_ON)
            .order_by(Book.id.desc())
            .limit(30)
            .all()
        ):
            if cand.id in held or cand.id in reserved_books:
                continue
            c = (
                db.query(BookCopy)
                .filter(
                    BookCopy.book_id == cand.id,
                    BookCopy.status == BookCopy.STATUS_AVAILABLE,
                    BookCopy.is_deleted == 0,
                )
                .first()
            )
            if c is not None:
                book, copy = cand, c
                break
        if book and copy:
            copy.status = BookCopy.STATUS_BORROWED
            db.add(
                BorrowRecord(
                    child_id=child.id,
                    copy_id=copy.id,
                    book_id=book.id,
                    status=BorrowRecord.STATUS_OVERDUE,
                    borrowed_at=datetime.now() - timedelta(days=17),
                    due_at=datetime.now() - timedelta(days=3),
                )
            )
            db.flush()

    # ② 押金孩（formal + 演示押金——T41 待结清/押金退款动线可目视）
    wm3_parent = (
        db.query(Parent).filter(Parent.phone == "13800007777", Parent.is_deleted == 0).first()
    )
    if wm3_parent:
        dep_kid = (
            db.query(Child)
            .filter(Child.parent_id == wm3_parent.id, Child.name == "押金孩", Child.is_deleted == 0)
            .first()
        )
        if not dep_kid:
            dep_kid = Child(
                parent_id=wm3_parent.id,
                name="押金孩",
                member_status=Child.MEMBER_FORMAL,
                member_expire=datetime.now().date() + timedelta(days=365),
            )
            db.add(dep_kid)
            db.flush()
        _ensure_demo_deposit(db, dep_kid)


def _ensure_demo_vocabulary(db: Session, child) -> None:
    """生词本演示造数（2026-09-15，用户点名样板）。

    原状：演示孩只有 'ham'（词典里没有该词条 → 闪卡空白）+ 'adventure' 两条、
    查词次数全是 1，页面看不到统计。这里补一组**词典内已有的词**，来自不同来源书、
    查词次数成梯度（5/4/3/2/1），让「我查过 5 次」这类积累感在演示里真实可见。

    幂等：已存在的词只补词典缺失项，不动 lookup_count（否则每次 seed 都会洗掉真实使用）。
    """
    from backend.domain.reading.models import DictionaryWord, Vocabulary

    wanted = [
        ("animal", 1, 5),
        ("bird", 2, 4),
        ("beautiful", 3, 3),
        ("brave", 4, 2),
        ("bread", 5, 1),
        ("birthday", 6, 1),
    ]
    # 'ham' 是历史遗留生词但词典无词条（查得到词却弹不出释义）——补上
    if not db.query(DictionaryWord).filter(DictionaryWord.word == "ham").first():
        db.add(
            DictionaryWord(
                word="ham",
                phonetic="/hæm/",
                definition="meat from a pig's leg",
                translation="n. 火腿",
            )
        )
        db.flush()
    for word, book_id, count in wanted:
        has_dict = (
            db.query(DictionaryWord)
            .filter(DictionaryWord.word == word, DictionaryWord.is_deleted == 0)
            .first()
        )
        if not has_dict:
            continue  # 词典没有就不造生词，避免出现「点了没释义」的空卡
        row = (
            db.query(Vocabulary)
            .filter(Vocabulary.child_id == child.id, Vocabulary.word == word)
            .first()
        )
        if row:
            if row.is_deleted:
                row.is_deleted = 0
            continue
        db.add(Vocabulary(child_id=child.id, word=word, book_id=book_id, lookup_count=count))
    db.flush()


def _ensure_activity_covers(db: Session) -> None:
    """R4（插修 15）：双演示活动补绘本风封面（gen_cover 同款；幂等——
    cover_path 非空跳过）。轮播 cover_path.isnot(None) 命中→首页有真数据。"""
    import secrets

    from backend.common.file_storage import _uploads_root
    from backend.domain.activity.models import Activity
    from scripts.seed_demo_library import gen_activity_banner

    acts = db.query(Activity).filter(Activity.is_deleted == 0, Activity.cover_path.is_(None)).all()
    os.makedirs(os.path.join(_uploads_root(), "cover", "activity"), exist_ok=True)
    for i, a in enumerate(acts):
        # 2026-09-15：改用**横版专用图**（900x320，无字）。原先拿竖版封面裁进 2.81:1 横条，
        # 实测 devtools 的 aspectFill **不是居中裁切** → 热气球/云被切在横条顶缘（用户截图）。
        data = gen_activity_banner(i)
        rel = f"cover/activity/{a.id}_{secrets.token_hex(6)}.jpg"
        with open(os.path.join(_uploads_root(), rel), "wb") as f:
            f.write(data)
        a.cover_path = rel
        db.flush()


def _ensure_demo_activity(db: Session) -> None:
    """T47-2（gate p0batch4 核验首战命中）：活动演示造数——此前 seed 从不含活动，
    基线 1 系 WM13 验收时手动创建，T40 BDD 清库后永久丢失。补幂等造数：
    付费活动（PUBLISHED 未开始，演示家长孩子可报名动线）+ 免费（轮播无封面占位）。"""
    from backend.domain.activity.models import Activity

    now = datetime.now()
    start = now + timedelta(days=3)
    a1 = (
        db.query(Activity)
        .filter(Activity.title == "周末英文绘本读书会（演示）", Activity.is_deleted == 0)
        .first()
    )
    if not a1:
        db.add(
            Activity(
                title="周末英文绘本读书会（演示）",
                activity_type="book_club",
                start_at=start,
                end_at=start + timedelta(hours=2),
                location="馆内一层阅读区",
                max_quota=20,
                fee=Decimal("50"),
                description="WM13 演示动线：报名→收款确认→签到→退款全链可复验。",
                member_only=False,
                status=Activity.STATUS_PUBLISHED,
            )
        )
    a2 = (
        db.query(Activity)
        .filter(Activity.title == "亲子共读体验课（演示）", Activity.is_deleted == 0)
        .first()
    )
    if not a2:
        db.add(
            Activity(
                title="亲子共读体验课（演示）",
                activity_type="parent_child",
                start_at=start + timedelta(days=1),
                end_at=start + timedelta(days=1, hours=2),
                location="馆内二层活动室",
                max_quota=15,
                fee=Decimal("0"),
                description="免费活动演示（家长端直接报名，无收款单）。",
                member_only=False,
                status=Activity.STATUS_PUBLISHED,
            )
        )
    db.flush()


# ---------- 活动图文详情 + 往期活动回顾（2026-09-20 B/C 批演示素材）----------
#
# 配图一律**用项目自己的绘本引擎现画**，不引外部图片：① 版权干净；② 天然不含任何孩子形象
# （客户合规口径：往期照片只放不含可辨识孩子的图）；③ 与全站视觉同源，不会"配图与产品割裂"。


def _draw_activity_scene(kind: str) -> bytes:
    """画一张活动配图（1200×800，PNG 字节）——供 seed 写入 activity_detail/。"""

    from backend.domain.reading_circle import art

    pal_key = {
        "reading_room": "weekly_report",
        "open_book": "books_count",
        "book_stack": "finish_book",
        "balloons": "perfect_quiz",
        "snack": "milestone",
        "craft": "streak",
        "moon": "rank_top",
    }[kind]
    cv = art.Canvas(1200, 800, art.PALETTES[pal_key])
    ink = "#5B4636"

    def rect(x0, y0, x1, y1, fill, r=18, w=7):
        cv.d.rounded_rectangle(
            cv.box(x0, y0, x1, y1), radius=r * art.SS, fill=fill, outline=ink, width=int(w * art.SS)
        )

    def ellipse(x0, y0, x1, y1, fill, w=7):
        cv.d.ellipse(cv.box(x0, y0, x1, y1), fill=fill, outline=ink, width=int(w * art.SS))

    if kind == "reading_room":
        art.glow(cv, 980, 150, 200, "#FFF6D8", 120)
        art.cloud(cv, 200, 130, 150, "#FFFFFF", 200)
        rect(90, 300, 700, 700, "#FFE9C9", r=26)
        for i, col in enumerate(["#FF9A66", "#6C9BF0", "#4FB98A", "#F2789F"]):
            rect(140 + i * 140, 360, 240 + i * 140, 660, col, r=14, w=6)
            rect(160 + i * 140, 400, 220 + i * 140, 470, "#FFFFFF", r=10, w=5)
        ellipse(760, 560, 1120, 720, "#FFD9E8")
    elif kind == "open_book":
        ellipse(120, 520, 1080, 720, "#CDEFE0")
        rect(300, 250, 900, 560, "#FFFDF7", r=20, w=8)
        cv.d.line([cv.p(600, 260), cv.p(600, 550)], fill=ink, width=int(7 * art.SS))
        for i in range(4):
            for x0, x1 in ((350, 560), (640, 850)):
                cv.d.line(
                    [cv.p(x0, 320 + i * 50), cv.p(x1, 320 + i * 50)],
                    fill="#D4C5B5",
                    width=int(6 * art.SS),
                )
        art.star(cv, 940, 160, 20, "#FCD34D", outline=ink, width=4)
    elif kind == "book_stack":
        for i, c in enumerate(["#F2935B", "#6C9BF0", "#4FB98A", "#F2789F"]):
            rect(340 - i * 12, 620 - i * 90, 880 + i * 12, 700 - i * 90, c, r=16)
        ellipse(520, 130, 700, 310, "#FFF9DC")
        art.star(cv, 610, 220, 46, "#FCD34D", outline=ink, width=5)
    elif kind == "balloons":
        for i, (x, c) in enumerate(
            [
                (260, "#F2789F"),
                (400, "#6C9BF0"),
                (540, "#4FB98A"),
                (680, "#FCD34D"),
                (820, "#FF9A66"),
                (960, "#A78BFA"),
            ]
        ):
            y = 240 + (i % 2) * 60
            ellipse(x - 60, y - 78, x + 60, y + 78, c, w=6)
            cv.d.line([cv.p(x, y + 78), cv.p(x + 20, 700)], fill=ink, width=int(4 * art.SS))
        art.cloud(cv, 180, 150, 130, "#FFFFFF", 180)
    elif kind == "snack":
        rect(120, 520, 1080, 620, "#FFE9C9")
        for i, c in enumerate(["#FF9A66", "#6C9BF0", "#4FB98A"]):
            rect(300 + i * 220, 430, 400 + i * 220, 530, c, r=12, w=6)
        ellipse(880, 400, 1060, 520, "#FFFDF7")
    elif kind == "craft":
        rect(160, 260, 620, 640, "#FFFDF7", r=22, w=8)
        rect(620, 340, 1040, 660, "#E8FBEF", r=22, w=8)
        for i in range(2):
            cv.d.line(
                [cv.p(240, 360 + i * 70), cv.p(540, 360 + i * 70)],
                fill="#D4C5B5",
                width=int(7 * art.SS),
            )
        art.star(cv, 830, 470, 60, "#FCD34D", outline=ink, width=5)
    else:  # moon：中秋主题（月亮 + 云 + 灯笼）
        art.glow(cv, 880, 220, 260, "#FFF6D8", 150)
        ellipse(760, 100, 1000, 340, "#FFF9DC")
        art.cloud(cv, 240, 190, 170, "#FFFFFF", 210)
        art.cloud(cv, 520, 620, 150, "#FFFFFF", 180)
        for x in (300, 520):
            cv.d.line([cv.p(x, 120), cv.p(x, 300)], fill=ink, width=int(5 * art.SS))
            rect(x - 70, 300, x + 70, 460, "#F2789F", r=26, w=7)
            ellipse(x - 70, 420, x + 70, 500, "#FCD34D", w=6)

    art.sparkle(cv, 200, 300, 16, "#FFFFFF", 220)
    art.paper_grain(cv, alpha=14)
    # 出 PNG 字节交给 file_storage 统一转码（save_activity_detail_image 内部走 normalize_image）
    return _png_of(cv)


def _png_of(cv) -> bytes:
    """把 Canvas 降采样为 PNG 字节（写临时文件再读——art.Canvas 只提供 finish(path)）。"""
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as fh:
        path = fh.name
    cv.finish(path, quality=None)
    with open(path, "rb") as r:
        data = r.read()
    os.remove(path)
    return data


def _ensure_activity_detail_blocks(db: Session) -> None:
    """给演示活动写图文详情（2026-09-20 B 批）。

    **每次重写**而不是"有就跳过"：图文是这次演示的门面，内容必须与代码里的文案一致；
    "有就跳过"会让被手工改过的库永远停在旧版本（清库重建与增量库状态不一致——红线 27 同族）。
    重写时先记旧图、写完删旧图（regen_covers 的"写新名 + 删旧文件"同款，不留孤儿）。
    """
    import json

    from backend.common.file_storage import (
        read_image_policy,
        remove_activity_detail_images,
        save_activity_detail_image,
    )
    from backend.domain.activity.models import Activity

    P1 = [
        "这周我们读的是《Brown Bear, Brown Bear, What Do You See?》——它用一句话反复出现带着孩子"
        "认识颜色和动物，是英文启蒙里最好上手的绘本之一，第一次来的孩子也不会跟不上。",
        ("reading_room", "活动场地 · 馆内阅读区"),
        "活动怎么玩（约 60 分钟）：\n① 前 15 分钟：老师把整本绘本讲一遍，孩子跟着重复句子；\n"
        "② 中间 25 分钟：每个孩子挑一页最喜欢的画面，用英文说出那只动物的名字，说错了也没关系；\n"
        "③ 最后 20 分钟：读完做一张自己的小卡片带回家。",
        ("open_book", "一起读一本，比一个人读更久"),
        ("book_stack", "每次活动读一本，读完盖一枚小印章"),
        "适合谁：3–7 岁、能坐下来听 15 分钟故事的孩子，**不需要任何英文基础**。"
        "家长可以旁听，也可以到隔壁书区自己看书；我们建议第一次来的家长留在旁边，孩子会更放松。",
        ("balloons", "开场十分钟是热身游戏"),
        "为什么要来线下读：在家读绘本，孩子读两页就去玩别的了；在馆里有别的孩子一起读、"
        "有老师接话，一本书能真正读完，读完之后那本书才记得住。",
        ("snack", "活动后有简单的茶点"),
        ("craft", "读完做一张属于自己的小卡片"),
        "名额与报名：每场限 8 个孩子（1 位家长陪同）。点页面下方「立即报名」即可，"
        "报名后到「我的报名」里出示签到码签到。临时来不了请提前取消，把名额留给别的孩子。",
    ]
    P2 = [
        "免费体验课，家长和孩子一起读一本英文纸板书，读完做一个小手工。",
        ("craft", "现场手作环节"),
        "适合 3–6 岁，第一次接触英文绘本的家庭尤其合适。每场 10 组家庭，报满为止。",
    ]
    for title, plan in (("周末英文绘本读书会（演示）", P1), ("亲子共读体验课（演示）", P2)):
        a = db.query(Activity).filter(Activity.title == title, Activity.is_deleted == 0).first()
        if not a:
            continue
        old_paths = {
            str(b.get("path")) for b in _raw_blocks(a) if b.get("type") == "image" and b.get("path")
        }
        policy = read_image_policy(db, "activity_detail")
        blocks: list[dict] = []
        for item in plan:
            if isinstance(item, str):
                blocks.append({"type": "paragraph", "text": item})
            else:
                kind, caption = item
                rel = save_activity_detail_image(a.id, _draw_activity_scene(kind), ".png", policy)
                blocks.append({"type": "image", "path": rel, "caption": caption})
        a.detail_blocks = json.dumps(blocks, ensure_ascii=False)
        db.flush()
        keep = {b["path"] for b in blocks if b["type"] == "image"}
        remove_activity_detail_images(sorted(old_paths - keep))
        print(f"c 图文详情演示数据：{title}（{len(blocks)} 块 / {len(keep)} 图）")


def _raw_blocks(a) -> list[dict]:
    """活动 detail_blocks 原始块（委托后端单一来源，避免 seed 里再抄一份解析）。"""
    from backend.domain.activity.detail_blocks import raw_blocks

    return raw_blocks(a)


def _ensure_past_activities(db: Session) -> None:
    """往期活动回顾演示数据（2026-09-20 C 批）：造两场"已办过"的活动。

    状态直接给 finished（不依赖定时任务），并造少量签到/取消报名，
    让家长端的「往期回顾」既有内容也有"参与人数"可看。
    """
    import json

    from backend.common.file_storage import (
        read_image_policy,
        save_activity_detail_image,
    )
    from backend.domain.activity.models import Activity, ActivityEnrollment

    now = datetime.now()
    spec = [
        (
            "中秋主题共读会（演示）",
            12,
            "parent_child",
            "馆内一层阅读区",
            [
                "上个月的中秋主题共读会，20 个家庭一起读了《Thanking the Moon》，"
                "读完在院子里看了月亮、吃了月饼。",
                ("moon", "院子里的月亮 · 当天的实景布置"),
                ("reading_room", "活动场地（不含孩子形象的照片）"),
                "孩子们最喜欢的环节是「用英文说出一样你感谢的东西」——"
                "大部分孩子说的是爸爸、妈妈和月饼。",
                ("snack", "茶点：月饼切成小块，家长和孩子分着吃"),
            ],
        ),
        (
            "英文绘本亲子手作（演示）",
            40,
            "book_club",
            "馆内二层活动室",
            [
                "暑期的手作场次：读完《The Very Hungry Caterpillar》，每个孩子做了一条自己的毛毛虫。",
                ("craft", "手作台 · 彩纸与贴纸"),
                ("book_stack", "当期读完的绘本"),
            ],
        ),
    ]
    for title, days_ago, atype, location, plan in spec:
        a = db.query(Activity).filter(Activity.title == title, Activity.is_deleted == 0).first()
        if not a:
            a = Activity(
                title=title,
                activity_type=atype,
                start_at=now - timedelta(days=days_ago),
                end_at=now - timedelta(days=days_ago) + timedelta(hours=2),
                location=location,
                max_quota=20,
                fee=Decimal("0"),
                description="往期活动回顾（演示数据）。",
                member_only=False,
                status=Activity.STATUS_FINISHED,
            )
            db.add(a)
            db.flush()
        if not _raw_blocks(a):
            policy = read_image_policy(db, "activity_detail")
            blocks: list[dict] = []
            for item in plan:
                if isinstance(item, str):
                    blocks.append({"type": "paragraph", "text": item})
                else:
                    kind, caption = item
                    rel = save_activity_detail_image(
                        a.id, _draw_activity_scene(kind), ".png", policy
                    )
                    blocks.append({"type": "image", "path": rel, "caption": caption})
            a.detail_blocks = json.dumps(blocks, ensure_ascii=False)
            db.flush()
            print(f"c 往期活动回顾演示数据：{title}（{len(blocks)} 块）")

        # 参与记录：观察期孩/押金孩 = 已签到；演示孩 = 曾取消（让"我的报名"里也有历史行）
        kids = db.query(Child).filter(Child.is_deleted == 0).order_by(Child.id).all()
        want = [
            (kids[i].id, st)
            for i, st in ((2, "checked_in"), (3, "checked_in"), (0, "cancelled"))
            if i < len(kids)
        ]
        for child_id, status in want:
            exist = (
                db.query(ActivityEnrollment)
                .filter(
                    ActivityEnrollment.activity_id == a.id,
                    ActivityEnrollment.child_id == child_id,
                )
                .first()
            )
            if exist:
                exist.status = status
                exist.checked_in_at = a.start_at if status == "checked_in" else None
                continue
            db.add(
                ActivityEnrollment(
                    activity_id=a.id,
                    child_id=child_id,
                    ticket_code=f"TK9{str(a.id).zfill(4)}{str(child_id).zfill(4)}",
                    status=status,
                    checked_in_at=a.start_at if status == "checked_in" else None,
                )
            )
        db.flush()


def _ensure_demo_wm13_states(db: Session) -> None:
    """WM13 演示数据（幂等）：1 待审退款 + 1 待审转让——走真实 service 链路（禁直改 DB）。

    RefundService.apply / TransferService.apply 内部同事务触发 AdminNotifyService.send，
    管理待办通知自然落库；幂等由业务 dup 检查 + dedup_key 唯一索引双保险。
    """
    import time
    from decimal import Decimal

    from backend.domain.identity.models import (
        Child,
        RefundRequest,
        TransferRequest,
    )
    from backend.domain.identity.transfer_service import TransferService
    from backend.domain.identity.wm10_service import RefundService

    parent = db.query(Parent).filter(Parent.phone == "13800006666", Parent.is_deleted == 0).first()
    if not parent:
        parent = Parent(name="WM13演示家长", phone="13800006666")
        db.add(parent)
        db.flush()

    def ensure_child(name: str, status: str, expire) -> Child:
        c = (
            db.query(Child)
            .filter(Child.parent_id == parent.id, Child.name == name, Child.is_deleted == 0)
            .first()
        )
        if not c:
            c = Child(parent_id=parent.id, name=name, member_status=status, member_expire=expire)
            db.add(c)
            db.flush()
        return c

    today = datetime.now().date()
    src = ensure_child("退款演示孩", Child.MEMBER_FORMAL, today + timedelta(days=180))
    transfer_src = ensure_child("转让源孩", Child.MEMBER_FORMAL, today + timedelta(days=180))
    transfer_tgt = ensure_child("转让受让孩", Child.MEMBER_NONE, None)
    # 已支付订单（observation_fee 500，演示用小额）——供退款申请挂靠
    paid = (
        db.query(Order)
        .filter(
            Order.child_id == src.id,
            Order.status == Order.STATUS_PAID,
            Order.is_deleted == 0,
        )
        .first()
    )
    if not paid:
        paid = Order(
            order_no=f"WM13-DEMO-{int(time.time())}",
            order_type=Order.TYPE_OBSERVATION,
            parent_id=parent.id,
            child_id=src.id,
            amount=Decimal("500.00"),
            status=Order.STATUS_PAID,
        )
        db.add(paid)
        db.commit()
    # 待审退款（真实链路：apply 同事务发 admin.refund_apply；重复申请会被 dup 检查拦截）
    existing = (
        db.query(RefundRequest)
        .filter(RefundRequest.child_id == src.id, RefundRequest.is_deleted == 0)
        .first()
    )
    if not existing:
        try:
            RefundService(db).apply(src, paid.id, "演示：孩子转学去外地")
        except Exception as exc:  # 演示数据容错：不因状态冲突中断 seed
            db.rollback()
            print(f"c WM13 退款演示跳过（{exc}）", flush=True)
    # 待审转让（真实链路：apply 同事务发 admin.transfer_apply）
    existing_transfer = (
        db.query(TransferRequest)
        .filter(TransferRequest.source_child_id == transfer_src.id, TransferRequest.is_deleted == 0)
        .first()
    )
    if not existing_transfer:
        try:
            TransferService(db).apply(parent, transfer_src.id, transfer_tgt.id)
        except Exception as exc:
            db.rollback()
            print(f"c WM13 转让演示跳过（{exc}）", flush=True)
    db.commit()
    print("c WM13 演示：待审退款 + 待审转让（管理待办通知已落库）", flush=True)


def _seed_passed_book(db: Session, child, book, words_at: datetime) -> None:
    """一本书完整通过旅程（三表一致铁律 E-20260904-01）：ReadingProgress 读完
    → QuizAttempt passed → WordsLedger 入账 + PointLedger 首过加分。时间戳错开
    禁同秒（E-20260904-01 假数据特征）。幂等：WordsLedger 唯一索引 IGNORE，
    其余先查后插/upsert。"""
    from backend.domain.growth.models import PointLedger, QuizAttempt, WordsLedger
    from backend.domain.reading.models import ReadingProgress

    total = int(book.audio_duration_seconds or 6)
    finished_at = words_at - timedelta(hours=5)
    progress = (
        db.query(ReadingProgress)
        .filter(ReadingProgress.child_id == child.id, ReadingProgress.book_id == book.id)
        .first()
    )
    if progress:
        progress.intervals = f"[[0,{total}]]"
        progress.coverage_seconds = total
        progress.total_seconds = total
        progress.finished = 1
        progress.finished_at = finished_at
        progress.last_position = total
        progress.last_report_at = finished_at
    else:
        db.add(
            ReadingProgress(
                child_id=child.id,
                book_id=book.id,
                intervals=f"[[0,{total}]]",
                coverage_seconds=total,
                total_seconds=total,
                finished=1,
                finished_at=finished_at,
                last_position=total,
                last_report_at=finished_at,
            )
        )
    db.flush()
    attempt = (
        db.query(QuizAttempt)
        .filter(QuizAttempt.child_id == child.id, QuizAttempt.book_id == book.id)
        .first()
    )
    if not attempt:
        db.add(
            QuizAttempt(
                child_id=child.id,
                book_id=book.id,
                score=4,
                total_questions=5,
                passed=1,
                snapshot="[]",
                submitted_at=words_at - timedelta(hours=2),
            )
        )
        db.flush()
    db.execute(
        mysql_insert(WordsLedger)
        .values(
            child_id=child.id,
            book_id=book.id,
            word_count=book.word_count,
            source="quiz",
            created_at=words_at,
        )
        .prefix_with("IGNORE")
    )
    if (
        not db.query(PointLedger)
        .filter(
            PointLedger.child_id == child.id,
            PointLedger.related_id == book.id,
            PointLedger.reason_type == "quiz_first_pass",
            PointLedger.is_deleted == 0,
        )
        .first()
    ):
        db.add(
            PointLedger(
                child_id=child.id,
                points=5,
                reason_type="quiz_first_pass",
                related_id=book.id,
                detail="演示：首次通过测验",
                created_at=words_at - timedelta(hours=2),
            )
        )
    db.flush()


def _ensure_ledger_attempts(db: Session) -> int:
    """不变式自愈：**每条词账行都要有一条已通过的测验记录**。

    为什么需要（2026-09-15，用户实测「测验通过但最佳成绩 0 分」）：
    `get_quiz` 判 passed 看的是 `WordsLedger`（词数已入账＝通过），而 `best_percent`
    看的是 `QuizAttempt` —— 只要有人只插词账不插 attempt，详情页就会渲染出
    「PASSED + 最佳成绩 0 分 + 1 星」这种自相矛盾的画面。榜单演示段（`_ensure_demo_circle_rank`）
    曾经就是这样的插入点。与其在各插入点各补一次，不如收尾统一对账自愈。
    幂等：已有 attempt（含软删，避免复活语义打架）则跳过。
    返回补造条数。
    """
    from backend.domain.growth.models import QuizAttempt, WordsLedger

    created = 0
    rows = db.query(WordsLedger).filter(WordsLedger.is_deleted == 0).all()
    for w in rows:
        exists = (
            db.query(QuizAttempt)
            .filter(QuizAttempt.child_id == w.child_id, QuizAttempt.book_id == w.book_id)
            .first()
        )
        if exists:
            continue
        db.add(
            QuizAttempt(
                child_id=w.child_id,
                book_id=w.book_id,
                score=4,
                total_questions=5,
                passed=1,
                snapshot="[]",
                submitted_at=(w.created_at or datetime.now()) - timedelta(hours=2),
            )
        )
        created += 1
    if created:
        db.flush()
    return created


def _resync_all_growth_states(db: Session) -> None:
    """收尾全量重算成长汇总（防漂移，WM4-10 验收盘点发现）。

    seed 各阶段（测验旅程 / 榜单对比 / 阅读圈里程碑演示）会**直插** `WordsLedger`，
    而 `ChildGrowthState` 只在早期 `_ensure_demo_growth` 同步过一次，
    于是 words_total 落后于流水（演示孩 0 vs 流水 78220、观察期孩 660 vs 78760），
    使读 state 的判定失效——「里程碑核对补发」（growth/service 按 state.words_total 比节点）
    在演示孩身上空转。口径同 `_sync_growth_state`：以词账流水为唯一事实源。"""
    from backend.domain.growth.models import WordsLedger
    from backend.domain.identity.models import Child

    child_ids = [
        r[0]
        for r in db.query(WordsLedger.child_id).filter(WordsLedger.is_deleted == 0).distinct().all()
    ]
    for cid in child_ids:
        child = db.query(Child).filter(Child.id == cid).first()
        if child is not None:
            _sync_growth_state(db, child)
    print(f"c 成长汇总收尾重算：{len(child_ids)} 个孩子（以词账流水为准）", flush=True)


def _sync_growth_state(db: Session, child) -> None:
    """成长汇总与流水对齐（words/books/points 均按真实入账求和——禁手拍数字）。"""
    from backend.domain.growth.models import ChildGrowthState, PointLedger, WordsLedger

    words_total = (
        db.query(func.sum(WordsLedger.word_count))
        .filter(WordsLedger.child_id == child.id, WordsLedger.is_deleted == 0)
        .scalar()
        or 0
    )
    books_total = (
        db.query(func.count(WordsLedger.id))
        .filter(WordsLedger.child_id == child.id, WordsLedger.is_deleted == 0)
        .scalar()
        or 0
    )
    points_total = (
        db.query(func.sum(PointLedger.points))
        .filter(PointLedger.child_id == child.id, PointLedger.is_deleted == 0)
        .scalar()
        or 0
    )
    state = db.query(ChildGrowthState).filter(ChildGrowthState.child_id == child.id).first()
    if not state:
        state = ChildGrowthState(child_id=child.id, level="A")
        db.add(state)
    state.words_total = int(words_total)
    state.books_total = int(books_total)
    state.points_total = int(points_total)
    db.flush()


def _ensure_wm4_10_acceptance_data(db: Session) -> None:
    """WM4-10 批量验收补数（2026-09-09 验收前盘点缺口落地，全部真实链路/三表一致）：

    ① 小红（演示家长名下 none 孩）——WM6-3/5 切换+音频拦截、WM9-2 双孩报名
    ② Activity 1 报名三态——演示孩/押金孩 enrolled+paid（WM9-5 签到、7 退款、16 造单 422），
       观察期孩 checked_in（WM9-6 已签到退款被拒）；enroll→confirm_payment→signin 真链
    ③ 过期孩在借一本书——WM9-22 担保语义（过期仅在借书可听；非在借书 403 同孩可测）
    ④ 榜单对比数据——观察期孩 本周480+上周180、押金孩 上周260（周榜缺席对照）、
       退会孩 历史1200（总榜"历史学员"标签）→ 周/月/总/进步四榜排序两两不同
    ⑤ 演示孩生词本 2 词（ham/adventure）——WM8-3/4 查词收录动线
    ⑥ 退款演示孩押金 1200——WM10-4 退会通过后押金退款单自动生成链
    时效性数据（90 分钟边界活动/refunded 报名/pending 报名）不预造——验收时
    用户自建更真实（清单注明步骤）。"""
    from types import SimpleNamespace

    from backend.domain.activity.models import Activity, ActivityEnrollment
    from backend.domain.activity.service import ActivityService
    from backend.domain.catalog.models import Book, BookCopy
    from backend.domain.circulation.models import BorrowRecord
    from backend.domain.identity.models import Child
    from backend.domain.identity.order_service import OrderService
    from backend.domain.reading.models import Vocabulary

    admin = db.query(AdminUser).filter(AdminUser.username == "admin").first()
    demo_parent = (
        db.query(Parent).filter(Parent.phone == "13800008888", Parent.is_deleted == 0).first()
    )
    wm3_parent = (
        db.query(Parent).filter(Parent.phone == "13800007777", Parent.is_deleted == 0).first()
    )
    wm13_parent = (
        db.query(Parent).filter(Parent.phone == "13800006666", Parent.is_deleted == 0).first()
    )
    if not (admin and demo_parent and wm3_parent and wm13_parent):
        print("c WM4-10 验收补数跳过：依赖家长/admin 未就位（先跑完整 seed）", flush=True)
        return

    def _kid(parent_id: int, name: str, status: str, expire=None, english: str | None = None):
        c = (
            db.query(Child)
            .filter(Child.parent_id == parent_id, Child.name == name, Child.is_deleted == 0)
            .first()
        )
        if not c:
            c = Child(
                parent_id=parent_id,
                name=name,
                english_name=english,
                member_status=status,
                member_expire=expire,
            )
            db.add(c)
            db.flush()
        return c

    # ① 小红
    _kid(demo_parent.id, "小红", Child.MEMBER_NONE)

    # ② 活动报名三态（真实链路：enroll→confirm_payment→[signin]）
    act = (
        db.query(Activity)
        .filter(Activity.title == "周末英文绘本读书会（演示）", Activity.is_deleted == 0)
        .first()
    )
    tickets: dict[str, str] = {}
    if act and act.start_at > datetime.now():
        obs_kid = _kid(wm3_parent.id, "观察期孩", Child.MEMBER_OBSERVATION)
        dep_kid = _kid(wm3_parent.id, "押金孩", Child.MEMBER_FORMAL)
        demo_child = (
            db.query(Child)
            .filter(
                Child.parent_id == demo_parent.id, Child.name == "演示孩", Child.is_deleted == 0
            )
            .first()
        )

        def _ensure_enrollment(kid, checked_in: bool) -> None:
            e = (
                db.query(ActivityEnrollment)
                .filter(
                    ActivityEnrollment.activity_id == act.id,
                    ActivityEnrollment.child_id == kid.id,
                    ActivityEnrollment.status.in_(ActivityEnrollment.ACTIVE_STATUSES),
                    ActivityEnrollment.is_deleted == 0,
                )
                .first()
            )
            if e:
                tickets[kid.name] = e.ticket_code
                return
            result = ActivityService(db).enroll(kid, act.id)
            if result["order_id"]:
                OrderService(db).confirm_payment(
                    admin,
                    result["order_id"],
                    SimpleNamespace(pay_method="scan", remark="验收演示：活动费收款确认"),
                )
            e = (
                db.query(ActivityEnrollment)
                .filter(
                    ActivityEnrollment.order_id == result["order_id"],
                    ActivityEnrollment.is_deleted == 0,
                )
                .first()
            )
            if checked_in and e:
                # 签到窗（docs/23 §二）：演示活动建在未来 3 天，直接签到会被
                # 「通道未开启」拒绝。临时把活动挪进窗口，签完恢复原时间（演示动线不变）。
                orig_start, orig_end = act.start_at, act.end_at
                now = datetime.now()
                act.start_at = now - timedelta(minutes=10)
                act.end_at = now + timedelta(hours=2)
                db.commit()
                try:
                    ActivityService(db).signin(admin, e.ticket_code)
                finally:
                    act.start_at, act.end_at = orig_start, orig_end
                    db.commit()
            if e:
                tickets[kid.name] = e.ticket_code

        if demo_child is not None:
            _ensure_enrollment(demo_child, checked_in=False)  # WM9-7 退款矩阵载体
        _ensure_enrollment(dep_kid, checked_in=False)  # WM9-5 签到载体（enrolled 待签）
        _ensure_enrollment(obs_kid, checked_in=True)  # WM9-6 已签到退款被拒
    elif act:
        print("c 活动报名三态跳过：演示活动已开始（重跑 seed 可重建）", flush=True)

    # ②b 门店连扫验收补数（2026-09-15，PRD §9.2.1 / docs/04 S8"连扫 5 张"）
    #     免费活动（无订单，enroll 即 enrolled）预置 5 个已报名孩子，店主验收时不必现场造数。
    #     只补"没有报名"的，**不回滚已签到状态**——把 checked_in 改回 enrolled 会让门店
    #     连扫看起来"永远能签"，掩盖真实行为，不做。
    act_free = (
        db.query(Activity)
        .filter(Activity.title == "亲子共读体验课（演示）", Activity.is_deleted == 0)
        .first()
    )
    if act_free and act_free.start_at > datetime.now():
        for kid_name in ("演示孩", "押金孩", "观察期孩", "临期孩", "过期孩"):
            kid = db.query(Child).filter(Child.name == kid_name, Child.is_deleted == 0).first()
            if kid is None:
                continue
            exists = (
                db.query(ActivityEnrollment)
                .filter(
                    ActivityEnrollment.activity_id == act_free.id,
                    ActivityEnrollment.child_id == kid.id,
                    ActivityEnrollment.is_deleted == 0,
                )
                .first()
            )
            if exists:
                continue
            try:
                ActivityService(db).enroll(kid, act_free.id)
            except Exception as exc:  # 免费活动理论上不拒；拒了就跳过并留痕，不阻断 seed
                print(f"c 连扫验收补数跳过 {kid_name}: {exc}", flush=True)
    elif act_free:
        print("c 连扫验收补数跳过：免费活动已开始（重跑 seed 可重建）", flush=True)

    # ③ 过期孩在借（担保语义：过期仅在借书可听）
    expired_kid = _kid(wm3_parent.id, "过期孩", Child.MEMBER_EXPIRED)
    has_active_borrow = (
        db.query(BorrowRecord)
        .filter(
            BorrowRecord.child_id == expired_kid.id,
            BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
            BorrowRecord.is_deleted == 0,
        )
        .first()
    )
    if not has_active_borrow:
        book = (
            db.query(Book)
            .filter(
                Book.is_deleted == 0,
                Book.status == Book.STATUS_ON,
                Book.audio_path.isnot(None),
                Book.title.like("The Magic School Bus%"),
            )
            .first()
        )
        if book is None:
            book = (
                db.query(Book)
                .filter(
                    Book.is_deleted == 0,
                    Book.status == Book.STATUS_ON,
                    Book.audio_path.isnot(None),
                )
                .first()
            )
        if book:
            copy = (
                db.query(BookCopy)
                .filter(
                    BookCopy.book_id == book.id,
                    BookCopy.status == BookCopy.STATUS_AVAILABLE,
                    BookCopy.is_deleted == 0,
                )
                .first()
            )
            if copy is None:
                copy = BookCopy(
                    book_id=book.id,
                    copy_code=f"DEMO-EXPIRED-{book.id}",
                    status=BookCopy.STATUS_AVAILABLE,
                )
                db.add(copy)
                db.flush()
            copy.status = BookCopy.STATUS_BORROWED
            db.add(
                BorrowRecord(
                    child_id=expired_kid.id,
                    copy_id=copy.id,
                    book_id=book.id,
                    borrowed_at=datetime.now() - timedelta(days=5),
                    due_at=datetime.now() + timedelta(days=25),
                    status=BorrowRecord.STATUS_ACTIVE,
                )
            )
            db.flush()

    # ④ 榜单对比数据（周一边界锚定，重跑不过期错位）
    #    演示孩 journey 词账时间戳冻结在首次 seed 时（IGNORE 不刷新），不可依赖其入周榜
    #    ——故待评估孩补一笔本周词数，保证周榜/进步榜也有 2 人可对比排序
    today = datetime.now().date()
    this_monday = today - timedelta(days=today.weekday())
    last_monday = this_monday - timedelta(days=7)
    obs_kid = _kid(wm3_parent.id, "观察期孩", Child.MEMBER_OBSERVATION)
    pend_kid = _kid(wm3_parent.id, "待评估孩", Child.MEMBER_PENDING_EVALUATION)
    dep_kid = _kid(wm3_parent.id, "押金孩", Child.MEMBER_FORMAL)
    alumni_kid = _kid(wm3_parent.id, "退会孩", Child.MEMBER_WITHDRAWN, None, english="Alumni")
    board_plan = (
        # (孩, 书 title 前缀, 词数入账时间)
        (
            obs_kid,
            "Frog and Toad%",
            datetime.combine(this_monday, datetime.min.time()) + timedelta(hours=10),
        ),
        (
            obs_kid,
            "The Snowy Day%",
            datetime.combine(last_monday, datetime.min.time())
            + timedelta(days=2, hours=10),  # 上周三（锚周一可能落在上月——月榜对照需要九月内）
        ),
        (
            pend_kid,
            "Chicka Chicka%",
            datetime.combine(this_monday, datetime.min.time()) + timedelta(hours=16),
        ),
        (
            dep_kid,
            "If You Give a Mouse%",
            datetime.combine(last_monday, datetime.min.time()) + timedelta(days=3, hours=15),
        ),
        (
            alumni_kid,
            "Nate the Great%",
            datetime.combine(today - timedelta(days=40), datetime.min.time()) + timedelta(hours=16),
        ),
    )
    for kid, prefix, when in board_plan:
        book = db.query(Book).filter(Book.is_deleted == 0, Book.title.like(prefix)).first()
        if book:
            _seed_passed_book(db, kid, book, when)
    for kid in (obs_kid, pend_kid, dep_kid, alumni_kid):
        _sync_growth_state(db, kid)

    # ⑤ 生词本（查词收录演示——WM8-3 播放页查 adventure、WM6-F 查 ham）
    demo_child = (
        db.query(Child)
        .filter(Child.parent_id == demo_parent.id, Child.name == "演示孩", Child.is_deleted == 0)
        .first()
    )
    if demo_child is not None:
        source_book = (
            db.query(Book).filter(Book.is_deleted == 0, Book.title.like("Brown Bear%")).first()
        )
        for word in ("ham", "adventure"):
            exists = (
                db.query(Vocabulary)
                .filter(
                    Vocabulary.child_id == demo_child.id,
                    Vocabulary.word == word,
                    Vocabulary.is_deleted == 0,
                )
                .first()
            )
            if not exists and source_book:
                db.add(Vocabulary(child_id=demo_child.id, word=word, book_id=source_book.id))
        db.flush()

    # ⑥ 退款演示孩押金（WM10-4 退会通过 → 押金退款单自动生成 + WM10-5 审核退余额）
    refund_kid = (
        db.query(Child)
        .filter(
            Child.parent_id == wm13_parent.id, Child.name == "退款演示孩", Child.is_deleted == 0
        )
        .first()
    )
    if refund_kid is not None:
        _ensure_demo_deposit(db, refund_kid)

    db.commit()
    ticket_note = "；券码 " + " / ".join(f"{k}={v}" for k, v in tickets.items()) if tickets else ""
    print(f"c WM4-10 验收补数完成{ticket_note}", flush=True)


def _ensure_demo_circle_rank(db: Session) -> None:
    """WM14-B 周榜演示：造两周真实链路数据，供上榜卡/上升卡/周报卡/突破卡验收。

    真链路纪律（E-20260904-01）：词数只从 WordsLedger 入账、快照由
    CircleSnapshotService **真跑**（不直插快照表）——历史周靠 today 注入结算，
    与线上定时任务同一段代码。书目复用既有 35 本（不新增，保核验基线不变）。
    幂等：上一完整周快照已存在即整体跳过。
    """
    from datetime import datetime as _dt
    from datetime import time as _time
    from datetime import timedelta as _td

    from backend.domain.catalog.models import Book
    from backend.domain.growth.models import QuizAttempt, WordsLedger
    from backend.domain.identity.models import Child, Parent
    from backend.domain.reading_circle.models import CircleRankSnapshot
    from backend.domain.reading_circle.snapshot_service import CircleSnapshotService

    today = _dt.now().date()
    this_monday = today - _td(days=today.weekday())
    last_monday = this_monday - _td(days=7)
    prev_monday = last_monday - _td(days=7)

    # 榜单数据只挂在专用“榜单孩”上（2026-12-14 拍板 A）——即使本周快照已存在、
    # 下面提前 return，也必须先把孩子建出来，基线（children 数）才稳定。
    demo_parent = db.query(Parent).filter(Parent.phone == "13800008888").first()
    if demo_parent is None:
        print("c 阅读圈周榜：演示家长未就位，跳过", flush=True)
        return
    _ensure_rank_demo_child(db, demo_parent)

    done = (
        db.query(CircleRankSnapshot.id).filter(CircleRankSnapshot.week_start == prev_monday).first()
    )
    if done:
        print("c 阅读圈周榜快照已存在，跳过", flush=True)
        return

    def _avail_books(child_id: int):
        """该孩子尚未入账的在架书目，按词数倒序（复用既有 35 本，不新建）。"""
        used = {
            r[0]
            for r in db.query(WordsLedger.book_id).filter(WordsLedger.child_id == child_id).all()
        }
        rows = (
            db.query(Book)
            .filter(Book.is_deleted == 0, Book.status == Book.STATUS_ON, Book.word_count > 0)
            .order_by(Book.word_count.desc())
            .all()
        )
        return [b for b in rows if b.id not in used]

    # 剧本：上上周 观察期孩读大书(#1)、榜单孩读小书(#2)；上周反过来 → 榜单孩 2→1（上升 1 位）。
    # 榜单孩是专用演示孩子（不动演示孩的 5 笔口径）；词数一律取书目真实 word_count
    # （真链路：ledger.word_count ≡ 该书总词数，禁自定值）。
    plan = [
        ("榜单孩", "big", last_monday + _td(days=2)),
        ("榜单孩", "small", prev_monday + _td(days=2)),
        ("观察期孩", "small", last_monday + _td(days=3)),
        ("观察期孩", "big", prev_monday + _td(days=3)),
        # 押金孩只补上周一本小书：docs/04 的“周榜上榜第 3 名”载体（1. 榜单孩 2. 观察期孩）
        ("押金孩", "small", last_monday + _td(days=4)),
    ]
    for child_name, size, day in plan:
        child = db.query(Child).filter(Child.name == child_name, Child.is_deleted == 0).first()
        if not child:
            continue
        avail = _avail_books(child.id)
        if not avail:
            continue
        book = avail[0] if size == "big" else avail[-1]
        words_at = _dt.combine(day, _time(10, 0))
        # 2026-09-15：词账行必须配一条**已通过**的测验记录，否则不变式被打破——
        # get_quiz 的 status 判「passed」看的是 WordsLedger（词数已入账＝通过），
        # 而 best_percent 看的是 QuizAttempt。只插词账不插 attempt → 详情页显示
        # 「PASSED / 最佳成绩 0 分 / 1 星」自相矛盾（用户实测截图）。
        if not (
            db.query(QuizAttempt)
            .filter(
                QuizAttempt.child_id == child.id,
                QuizAttempt.book_id == book.id,
                QuizAttempt.is_deleted == 0,
            )
            .first()
        ):
            db.add(
                QuizAttempt(
                    child_id=child.id,
                    book_id=book.id,
                    score=4,
                    total_questions=5,
                    passed=1,
                    snapshot="[]",
                    submitted_at=words_at - _td(hours=2),
                )
            )
            db.flush()
        db.execute(
            mysql_insert(WordsLedger)
            .values(
                child_id=child.id,
                book_id=book.id,
                word_count=book.word_count,
                source="quiz",
                created_at=words_at,
            )
            .prefix_with("IGNORE")
        )
        db.flush()  # autoflush=False：不 flush 则下轮选书仍看不到本行（教训 41 同族）

    svc = CircleSnapshotService(db)
    # 结算上上周：today 需落在 [上周一, 本周一) 才会把「上上周」判为上一完整周
    n_prev = svc.run_weekly_snapshot(today=last_monday + _td(days=3))
    n_last = svc.run_weekly_snapshot(today=today)  # 结算上周
    print(f"c 阅读圈周榜快照：上上周 {n_prev} 条 / 上周 {n_last} 条", flush=True)


def _ensure_demo_circle_visuals(db: Session) -> None:
    """WM15 演示：① 演示孩子内置头像（avatar_id）② 存量帖缩略图对齐当前规格（B3/fix33 R1）。

    真链路纪律：头像只写白名单 id；缩略图由 card_engine 用**冻结的 card_data 快照**
    重渲（**大图 image_path 一律不动**）。幂等：头像已设即跳、缩略图已是当前规格即跳。
    """
    from backend.domain.identity.models import Child
    from backend.domain.reading_circle import card_engine
    from backend.domain.reading_circle.models import CirclePost

    # ① 头像（让演示账号进页面就能看到新头像库；按名字稳定定位）
    avatar_plan = {
        "演示孩": "cat_sun",
        "观察期孩": "panda_sun",
        "押金孩": "dino_mint",
        "小红": "bunny_sun",
        "退会孩": "owl_sun",
        "退款演示孩": "fox_mint",
    }
    n_avatar = 0
    for name, aid in avatar_plan.items():
        child = db.query(Child).filter(Child.name == name, Child.is_deleted == 0).first()
        if child and not child.avatar:
            child.avatar = aid
            n_avatar += 1

    # ①b fix34 R6 生日彩蛋：把演示孩生日对齐"今天"（月日）→ 进 TA 的名片页即可看见 🎂；
    # 演示账号带订单 → 管理端生日字段被锁（已创建订单的孩子锁定姓名/性别/生日），
    # 故由 seed 造这个演示条件；已是今天的月日则跳过（幂等）
    n_bday = 0
    demo_kid = db.query(Child).filter(Child.name == "演示孩", Child.is_deleted == 0).first()
    if demo_kid:
        today = datetime.now().date()
        if not demo_kid.birthday or (demo_kid.birthday.month, demo_kid.birthday.day) != (
            today.month,
            today.day,
        ):
            try:
                demo_kid.birthday = today.replace(year=2019)  # 演示用固定出生年
            except ValueError:  # 2/29 落在非闰年 → 换闰年
                demo_kid.birthday = today.replace(year=2020)
            n_bday = 1

    # ② 缩略图对齐当前规格（fix33 R1：缺图补渲 / 旧规格重渲并删旧文件；幂等）
    thumbs = card_engine.ensure_circle_thumbs(db)
    # ②b fix34d：馆长赞与计数对齐——`admin_liked=1` 必须计入 like_count（真链路
    # `admin_like()` 就是这么 +1 的），否则点赞墙出现「馆长头像 + 计数 0」的自相矛盾
    n_admin = (
        db.query(CirclePost)
        .filter(CirclePost.is_deleted == 0, CirclePost.admin_liked == 1, CirclePost.like_count == 0)
        .update({CirclePost.like_count: 1}, synchronize_session=False)
    )

    # ②c fix34e：馆长赞的「金光播报」演示——演示帖带 admin_liked 但库里没有对应通知
    # （seed 直接写标志位，不走 admin_like 真链路）→ 按真链路口径补一条馆长赞通知，
    # 进阅读圈即会弹一次金光播报（幂等：唯一键 parent+scene+ref_type+ref_id+dedup_key）
    n_admin_note = 0
    admin_posts = (
        db.query(CirclePost).filter(CirclePost.is_deleted == 0, CirclePost.admin_liked == 1).all()
    )
    # 演示卫生：清掉指向"帖子已不存在 / 馆长赞已取消"的陈旧馆长赞通知
    # （历史 seed 与测试留下的 ref_id 指向早已删除的帖子，会永远挂在未读里 → 播报基数脏）
    valid_ids = {str(p.id) for p in admin_posts}
    stale = db.query(Notification).filter(
        Notification.scene == "circle.liked", Notification.ref_type == "circle_admin"
    )
    stale = (
        stale.filter(Notification.ref_id.notin_(valid_ids))
        if valid_ids
        else stale.filter(Notification.id.isnot(None))
    )
    n_stale = stale.delete(synchronize_session=False)
    for post in admin_posts:
        owner = db.query(Parent).filter(Parent.id == post.parent_id).first()
        if not owner:
            continue
        child = db.query(Child).filter(Child.id == post.child_id).first()
        before = (
            db.query(Notification)
            .filter(
                Notification.parent_id == owner.id,
                Notification.scene == "circle.liked",
                Notification.ref_type == "circle_admin",
                Notification.ref_id == str(post.id),
                Notification.is_deleted == 0,
            )
            .count()
        )
        _upsert_notification(
            db,
            owner,
            scene="circle.liked",
            category="其他",
            title="馆长为你点赞",
            content=f"馆长赞了 {child.english_name or f'小朋友{child.id:03d}'} 的成就"
            if child
            else "馆长赞了孩子的成就",
            child_id=post.child_id,
            ref_type="circle_admin",
            ref_id=str(post.id),
            dedup_key="admin",
        )
        if not before:
            n_admin_note += 1
        # 演示幂等：每次 seed 把**演示帖**的馆长赞通知重置为未读——否则被"看过一次"之后
        # 重跑 seed 也再看不到金光播报（演示可复现性 > 状态保真；生产不受影响）
        db.execute(
            update(Notification)
            .where(
                Notification.parent_id == owner.id,
                Notification.scene == "circle.liked",
                Notification.ref_type == "circle_admin",
                Notification.ref_id == str(post.id),
                Notification.is_deleted == 0,
            )
            .values(read_at=None)
        )
    db.commit()

    # ③ fix34 R5：演示里程碑帖补齐「全馆第 N 位」快照（老 card_data 无此字段 →
    # 副标题/卡面都缺播报）。演示数据专享的一次性补齐：重算 + 重渲双规格 + 删旧图；
    # 补齐后字段已在快照里 → 重跑即跳（幂等）。**生产历史帖按"无字段不显示"容错，不动。**
    n_hall = _backfill_demo_hall_rank(db)
    print(
        f"c 阅读圈视觉：头像设置 {n_avatar} 个 / 缩略图重渲 {thumbs['rendered']} 张"
        f"（跳过 {thumbs['skipped']}）/ 里程碑播报补齐 {n_hall} 帖 / 生日彩蛋对齐 {n_bday} 人"
        f" / 馆长赞计数对齐 {n_admin} 帖 / 馆长赞通知补 {n_admin_note} 条（清陈旧 {n_stale}）",
        flush=True,
    )


def _backfill_demo_hall_rank(db: Session) -> int:
    """给缺 hall_rank 的**演示**里程碑帖补「全馆第 N 位达成」并重渲双规格（幂等）。"""
    import json
    import os

    from backend.domain.reading_circle import card_engine
    from backend.domain.reading_circle.models import CirclePost

    posts = (
        db.query(CirclePost)
        .filter(
            CirclePost.is_deleted == 0,
            CirclePost.card_type == CirclePost.CARD_MILESTONE,
        )
        .all()
    )
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "uploads"))
    n = 0
    for post in posts:
        data = json.loads(post.card_data or "{}")
        if data.get("hall_rank"):
            continue  # 已补齐（幂等）
        award = (
            db.query(card_engine.MilestoneAward)
            .filter(
                card_engine.MilestoneAward.child_id == post.child_id,
                card_engine.MilestoneAward.is_deleted == 0,
            )
            .order_by(card_engine.MilestoneAward.id.desc())
            .first()
        )
        if not award:
            continue
        rank = card_engine.milestone_hall_rank(db, award)
        data["hall_rank"] = rank
        data["value_label"] = f"累计有效阅读词数 · 全馆第 {rank} 位达成"
        post.card_data = json.dumps(data, ensure_ascii=False)
        rendered = card_engine.render_card(data)  # 版式更新 → 大图与缩略图一起重出
        old = [post.image_path, post.thumb_path]
        post.image_path = rendered["image_path"]
        post.thumb_path = rendered["thumb_path"]
        for rel in old:
            full = os.path.abspath(os.path.join(root, rel or ""))
            if rel and full.startswith(root) and os.path.isfile(full):
                try:
                    os.remove(full)
                except OSError:
                    pass  # 删不掉只留孤儿文件，不影响正确性
        n += 1
    db.commit()
    return n


def _ensure_demo_circle(db: Session) -> None:
    """WM14-A 阅读圈演示帖：3 帖覆盖三类卡 + 金色态/置顶样例（验收步骤 13/18 用）。

    - 演示孩 milestone 卡（admin_liked=1 馆长赞金色态样例；勋章走真实判定链补发，见下）
    - 观察期孩 perfect_quiz 满分卡
    - 押金孩 streak 连击卡（is_pinned=1 置顶样例）
    幂等：成就/帖子均先查后插；不预造点赞（用户验收自己点）。
    卡片图走 card_engine 真实渲染管线（零 UGC——后端生成）。"""
    from backend.domain.catalog.models import Book
    from backend.domain.growth.models import CheckinStreakRecord, QuizAttempt
    from backend.domain.reading_circle import card_engine
    from backend.domain.reading_circle.models import CirclePost

    def _kid_by_name(parent_id: int, name: str):
        return (
            db.query(Child)
            .filter(Child.parent_id == parent_id, Child.name == name, Child.is_deleted == 0)
            .first()
        )

    demo_parent = db.query(Parent).filter(Parent.phone == "13800008888").first()
    wm3_parent = db.query(Parent).filter(Parent.phone == "13800007777").first()
    if not (demo_parent and wm3_parent):
        print("c 阅读圈演示帖跳过：依赖家长未就位（先跑完整 seed）", flush=True)
        return
    demo_child = (
        db.query(Child)
        .filter(Child.parent_id == demo_parent.id, Child.name == "演示孩", Child.is_deleted == 0)
        .first()
    )
    obs_kid = _kid_by_name(wm3_parent.id, "观察期孩")
    dep_kid = _kid_by_name(wm3_parent.id, "押金孩")
    if not (demo_child and obs_kid and dep_kid):
        print("c 阅读圈演示帖跳过：依赖孩子未就位（先跑完整 seed）", flush=True)
        return

    def _ensure_post(child, parent_id, card_type, ref_id, *, admin_liked=0, is_pinned=0):
        exists = (
            db.query(CirclePost)
            .filter(
                CirclePost.child_id == child.id,
                CirclePost.card_type == card_type,
                CirclePost.ref_id == ref_id,
            )
            .first()
        )
        if exists:
            return False
        card_data = card_engine.assemble_card_data(db, child, card_type, ref_id)
        # WM15-R2：render_card 返回**双规格 dict**（含字大图 + 无字缩略图）——两列都落
        rendered = card_engine.render_card(card_data)
        db.add(
            CirclePost(
                parent_id=parent_id,
                child_id=child.id,
                card_type=card_type,
                ref_id=ref_id,
                card_data=card_engine.card_data_json(card_data),
                image_path=rendered["image_path"],
                thumb_path=rendered["thumb_path"],
                admin_liked=admin_liked,
                is_pinned=is_pinned,
            )
        )
        db.flush()
        return True

    created = 0

    # ② 观察期孩满分卡（造 5/5 满分测验——真实满分卡口径）
    perfect = (
        db.query(QuizAttempt)
        .filter(
            QuizAttempt.child_id == obs_kid.id, QuizAttempt.score == QuizAttempt.total_questions
        )
        .first()
    )
    if not perfect:
        book = (
            db.query(Book).filter(Book.is_deleted == 0, Book.title.like("Chicka Chicka%")).first()
        )
        if book:
            perfect = QuizAttempt(
                child_id=obs_kid.id,
                book_id=book.id,
                score=5,
                total_questions=5,
                passed=1,
                snapshot="[]",
                submitted_at=datetime.now() - timedelta(days=1, hours=3),
            )
            db.add(perfect)
            db.flush()
    if perfect:
        created += _ensure_post(obs_kid, wm3_parent.id, "perfect_quiz", perfect.id)

    # ③ 押金孩连击卡（造 7 天连击记录）——is_pinned=1 置顶样例
    streak = (
        db.query(CheckinStreakRecord).filter(CheckinStreakRecord.child_id == dep_kid.id).first()
    )
    if not streak:
        streak = CheckinStreakRecord(
            child_id=dep_kid.id,
            cycle_type="days7",
            cycle_no=1,
            streak_at=7,
            awarded_at=datetime.now() - timedelta(days=1),
        )
        db.add(streak)
        db.flush()
    created += _ensure_post(dep_kid, wm3_parent.id, "streak", streak.id, is_pinned=1)

    db.commit()
    print(
        f"c 阅读圈基础演示帖完成（新建 {created} 帖）——其余帖/点赞/积分/勋章见收尾段",
        flush=True,
    )


def _ensure_demo_circle_extra(db: Session) -> None:
    """阅读圈演示「收尾补数」——**必须跑在词账与榜单快照全部就位之后**。

    2026-09-17 清库重建实证的坑：这些动作原先塞在 `_ensure_demo_circle`（流程靠前）里，
    而它依赖的三样东西都还没建好——
      · 积分要读词账（78,000 词那笔来自**榜单演示段**）
      · 里程碑要 state.words_total ≥ 100,000（同上）
      · 上榜卡要 `CircleRankSnapshot`（由 `_ensure_demo_circle_rank` 建）
    增量脏库能过、**清库从零跑则积分 0 行 / 无勋章 / 少 4 帖**。现统一挪到
    `_ensure_demo_circle_visuals` 之后调用（见 seed() 主流程），顺序即契约。

    顺次：①积分按规则重建 ②里程碑走真实判定链补发 ③里程碑卡帖（馆长赞金色态）
    ④其余演示帖补到 10 帖 ⑤真实点赞行 + like_count 对齐。
    """
    from backend.domain.growth.models import MilestoneAward
    from backend.domain.growth.service import GrowthService
    from backend.domain.identity.models import Child, Parent
    from backend.domain.reading_circle.models import CirclePost

    demo_parent = db.query(Parent).filter(Parent.phone == "13800008888").first()
    wm3_parent = db.query(Parent).filter(Parent.phone == "13800007777").first()
    demo_child = (
        db.query(Child)
        .filter(Child.parent_id == demo_parent.id, Child.name == "演示孩", Child.is_deleted == 0)
        .first()
        if demo_parent
        else None
    )
    if not (demo_parent and wm3_parent and demo_child):
        print("c 阅读圈收尾跳过：演示家长/孩子未就位（先跑完整 seed）", flush=True)
        return

    def _kid(name: str):
        return (
            db.query(Child)
            .filter(Child.parent_id == wm3_parent.id, Child.name == name, Child.is_deleted == 0)
            .first()
        )

    # ① 积分按规则重建（此刻该孩子的词账/测验记录已全部就位）
    _rebuild_demo_points(db, demo_child)

    # ② 里程碑：先把成长态对齐词账，再走**真实判定链**补发（同管理端「里程碑核对补发」
    _sync_growth_state(db, demo_child)
    admin = db.query(AdminUser).filter(AdminUser.username == "admin").first()
    if admin:
        GrowthService(db).check_milestones_now(admin, demo_child.id)
    else:
        print("c 阅读圈收尾：admin 未就位，跳过里程碑补发（会缺里程碑卡）", flush=True)

    # ③ 里程碑卡帖（馆长赞金色态 = 金光播报的引子）
    def _ensure_post(child, parent_id, card_type, ref_id, *, admin_liked=0, is_pinned=0):
        exists = (
            db.query(CirclePost)
            .filter(
                CirclePost.child_id == child.id,
                CirclePost.card_type == card_type,
                CirclePost.ref_id == ref_id,
            )
            .first()
        )
        if exists:
            return 0
        from backend.domain.reading_circle import card_engine

        card_data = card_engine.assemble_card_data(db, child, card_type, ref_id)
        rendered = card_engine.render_card(card_data)
        db.add(
            CirclePost(
                parent_id=parent_id,
                child_id=child.id,
                card_type=card_type,
                ref_id=ref_id,
                card_data=card_engine.card_data_json(card_data),
                image_path=rendered["image_path"],
                thumb_path=rendered["thumb_path"],
                admin_liked=admin_liked,
                is_pinned=is_pinned,
            )
        )
        db.flush()
        return 1

    ms = (
        db.query(MilestoneAward)
        .filter(MilestoneAward.child_id == demo_child.id, MilestoneAward.node_words == 100000)
        .first()
    )
    if ms is not None:
        # G4（2026-09-23）：awarded_at 每次重建＝当天 → 护照「达成日期」永远显示演示当天，
        # 与"历史"语义不符。补发仍走真实判定链（GrowthService.check_milestones_now），
        # 只把演示时间戳归一到 45 天前（同"时间戳错开"口径，seed 每次跑结果一致）。
        ms.awarded_at = datetime.now() - timedelta(days=45)
        db.flush()
    if not ms:
        print("c 阅读圈收尾：演示孩未达 10 万词（词账口径），跳过里程碑卡", flush=True)
    else:
        created = _ensure_post(demo_child, demo_parent.id, "milestone", ms.id, admin_liked=1)
        if created:
            print("c   里程碑卡（馆长赞金色态）新建", flush=True)

    # ④ 其余演示帖补到 10 帖（ref 全部从真实数据反查）
    obs_kid, dep_kid = _kid("观察期孩"), _kid("押金孩")
    rank_kid = (
        db.query(Child)
        .filter(Child.parent_id == demo_parent.id, Child.name == "榜单孩", Child.is_deleted == 0)
        .first()
    )
    parent_of = {
        c.id: db.query(Parent).filter(Parent.id == c.parent_id).first()
        for c in (demo_child, rank_kid, obs_kid, dep_kid)
        if c is not None
    }
    extra_created, skipped = _ensure_extra_circle_posts(
        db,
        demo_child,
        rank_kid,
        obs_kid,
        dep_kid,
        _kid("退会孩"),
        demo_parent,
        wm3_parent,
        parent_of,
        _ensure_post,
    )

    # ⑤ 真实点赞（点赞墙读的就是 circle_likes；须在全部帖子齐了之后再补）
    n_likes = _ensure_circle_likes(db)

    db.commit()
    total = db.query(CirclePost).filter(CirclePost.is_deleted == 0).count()
    print(
        f"c 阅读圈收尾完成（新增 {extra_created + (1 if ms else 0)} 帖 / 共 {total} 帖；"
        f"真实点赞补齐 {n_likes} 行；跳过 {skipped} 帖）",
        flush=True,
    )


def _rebuild_demo_points(db: Session, child) -> int:
    """按 `GrowthService.on_quiz_passed` 的规则重建某孩子的积分流水（返回写入行数）。

    **调用时机是硬约束**（2026-09-17 清库重建实证）：必须在**该孩子的词账与测验记录全部
    就位之后**再跑——最初把它塞在 `_ensure_demo_growth`（流程很早）里，增量脏库能过、
    清库从零跑则积分 0 行（那时词账还没建）。现由 `_ensure_demo_circle_extra` 在收尾调用。

    2026-09-17 用户实测「成绩单的积分都是横线」：旧版是手拍 5/3/2 共 10 分全挂 Brown Bear，
    其余已通过的书（Harry Potter / Green Eggs / Matilda / Diary…）一笔积分都没有——
    而成绩单按 related_id=book_id 求和，求和为 0 就显示「—」（页面 2026-09-15 起刻意
    不显示「+0」）。规则源 = ConfigService 的 words_per_point / quiz_pass_bonus /
    quiz_full_marks_bonus（脚本里不写死数字，配置改了这里跟着改）：
      ① 词数折算：每 words_per_point 词 1 分，零头池跨书滚动（按词账时间顺序）
      ② 测验奖励：满分 quiz_full_marks_bonus / 首过 quiz_pass_bonus，互斥取高、每书一次
    幂等：先清历史手插的演示积分行（签名 = detail 前缀「演示：」）再重建。
    """
    from backend.common.config_service import ConfigService
    from backend.domain.catalog.models import Book
    from backend.domain.growth.models import ChildGrowthState, PointLedger, QuizAttempt, WordsLedger

    per_point = int(ConfigService(db).get_value("words_per_point") or 0)
    pass_bonus = int(ConfigService(db).get_value("quiz_pass_bonus") or 0)
    full_bonus = int(ConfigService(db).get_value("quiz_full_marks_bonus") or 0)
    db.execute(
        delete(PointLedger).where(
            PointLedger.child_id == child.id, PointLedger.detail.like("演示：%")
        )
    )
    attempts = {
        a.book_id: a for a in db.query(QuizAttempt).filter(QuizAttempt.child_id == child.id).all()
    }
    remainder = 0
    n_points = 0
    word_rows = (
        db.query(WordsLedger)
        .filter(WordsLedger.child_id == child.id, WordsLedger.is_deleted == 0)
        .order_by(WordsLedger.created_at, WordsLedger.id)
        .all()
    )
    for w in word_rows:
        book = db.query(Book).filter(Book.id == w.book_id).first()
        if book is None:
            continue
        at = w.created_at or datetime.now()
        if per_point > 0:
            pool = remainder + w.word_count
            earn = pool // per_point
            remainder = pool % per_point
            if earn > 0:
                db.add(
                    PointLedger(
                        child_id=child.id,
                        points=earn,
                        reason_type="words_convert",
                        related_id=book.id,
                        detail=f"演示：《{book.title}》词数折算",
                        created_at=at,
                    )
                )
                n_points += 1
        attempt = attempts.get(w.book_id)
        if not (attempt and attempt.passed):
            continue
        if attempt.total_questions and attempt.score >= attempt.total_questions and full_bonus > 0:
            db.add(
                PointLedger(
                    child_id=child.id,
                    points=full_bonus,
                    reason_type="quiz_full_marks",
                    related_id=book.id,
                    detail=f"演示：《{book.title}》测验满分",
                    created_at=at,
                )
            )
            n_points += 1
        elif pass_bonus > 0:
            db.add(
                PointLedger(
                    child_id=child.id,
                    points=pass_bonus,
                    reason_type="quiz_first_pass",
                    related_id=book.id,
                    detail=f"演示：《{book.title}》测验首次通过",
                    created_at=at,
                )
            )
            n_points += 1
    # 零头池与规则一致（规则每次折算后写 state.words_remainder）
    growth_state = db.query(ChildGrowthState).filter(ChildGrowthState.child_id == child.id).first()
    if growth_state:
        growth_state.words_remainder = remainder
    db.flush()
    print(
        f"c 积分流水按规则重建：{n_points} 笔（词数折算 + 测验奖励），零头池 {remainder} 词",
        flush=True,
    )

    return n_points


def _ensure_extra_circle_posts(
    db: Session,
    demo_child,
    rank_kid,
    obs_kid,
    dep_kid,
    withdrawn_kid,
    demo_parent,
    wm3_parent,
    parent_of,
    ensure_post,
) -> tuple[int, int]:
    """补足演示帖到 10 帖（真实链路版）。返回 (新建数, 跳过数)。

    设计原则：**先找得到真实支撑才发帖**。ref 一律反查：
      - perfect_quiz  → 该孩子真实满分（score==total_questions 且 passed）的 QuizAttempt.id
      - breakthrough  → 该孩子单日词数新高的那一天（YMD）——门槛由配置决定
      - rank_top      → 该孩子在 CircleRankSnapshot 里 rank≤10 的那一周（YMD）
      - weekly_report → 该孩子有词账/打卡的某个**已结束完整周**的周一（YMD）
      - finish_book   → 该孩子词账里真实存在的 book_id
    """
    from backend.domain.catalog.models import Book
    from backend.domain.growth.models import QuizAttempt, WordsLedger
    from backend.domain.reading_circle import card_engine
    from backend.domain.reading_circle.models import CirclePost, CircleRankSnapshot
    from backend.domain.reading_circle.snapshot_service import CircleSnapshotService

    def _author(child):
        """帖子的署名家长（与 _ensure_post 的 parent_id 一致）。"""
        if child is demo_child:
            return demo_parent.id
        if child in (obs_kid, dep_kid, withdrawn_kid):
            return wm3_parent.id
        return parent_of.get(child.id).id if parent_of.get(child.id) else None

    def _emit(child, card_type, ref_id, **kw) -> tuple[int, int]:
        if child is None or ref_id is None:
            return 0, 1
        try:
            card_engine.assemble_card_data(db, child, card_type, ref_id)  # 归属+门槛预检
        except Exception as exc:  # 校验不过就跳过（不硬塞）
            print(f"c   跳过 {card_type} (child={child.id}, ref={ref_id})：{exc}", flush=True)
            return 0, 1
        return ensure_post(child, _author(child), card_type, ref_id, **kw), 0

    created = skipped = 0

    # 演示孩：满分卡（Matilda 满分）/ 单日突破卡；周榜上榜卡归“榜单孩”（2026-12-14 起，
    # 榜单补数不再污染演示孩词账口径）
    best = (
        db.query(QuizAttempt)
        .filter(
            QuizAttempt.child_id == demo_child.id,
            QuizAttempt.passed == 1,
            QuizAttempt.score == QuizAttempt.total_questions,
        )
        .order_by(QuizAttempt.submitted_at)
        .first()
    )
    c, s = _emit(demo_child, CirclePost.CARD_PERFECT_QUIZ, best.id if best else None)
    created, skipped = created + c, skipped + s

    rows = (
        db.query(WordsLedger)
        .filter(WordsLedger.child_id == demo_child.id, WordsLedger.is_deleted == 0)
        .all()
    )
    per_day: dict[str, int] = {}
    for r in rows:
        if r.created_at:
            key = r.created_at.strftime("%Y%m%d")
            per_day[key] = per_day.get(key, 0) + r.word_count
    peak_day = max(per_day, key=per_day.get) if per_day else None
    c, s = _emit(demo_child, CirclePost.CARD_BREAKTHROUGH, int(peak_day) if peak_day else None)
    created, skipped = created + c, skipped + s

    def _top_week(child, max_rank: int = 10):
        snap = (
            db.query(CircleRankSnapshot)
            .filter(
                CircleRankSnapshot.child_id == child.id,
                CircleRankSnapshot.is_deleted == 0,
                CircleRankSnapshot.rank <= max_rank,
            )
            .order_by(CircleRankSnapshot.week_start.desc())
            .first()
        )
        return int(snap.week_start.strftime("%Y%m%d")) if snap else None

    def _sync_week_card(child, card_type, current_ref):
        """同一孩子同一卡型只保留**当前周**的帖子：rank_top / weekly_report 的 ref 是周，
        每周重跑都会换 ref，不清旧帖会越积越多（2026-12-14 实测老库 14 帖 vs 文档 10 帖）。
        当前 ref 的旧行要**复活**而不是删了重建——`_ensure_post` 的幂等键是
        (child, card_type, ref)，墓碑行会让它误判“已存在”而拒绝新建。"""
        if child is None:
            return 0
        rows = (
            db.query(CirclePost)
            .filter(
                CirclePost.child_id == child.id,
                CirclePost.card_type == card_type,
            )
            .all()
        )
        retired = 0
        for post in rows:
            if current_ref is not None and post.ref_id == current_ref:
                post.is_deleted = 0
            elif not post.is_deleted:
                post.is_deleted = 1
                retired += 1
        if rows:
            db.flush()
        return retired

    # 2026-12-14（拍板 A）：rank_top 归属改到“榜单孩”。旧演示孩的同类帖必须下线，
    # 否则老库升级后会多出一帖（10 → 11），与 docs/04 的帖数口径不符。
    retired = _sync_week_card(demo_child, CirclePost.CARD_RANK_TOP, None)
    if retired:
        print(f"c   下线演示孩旧上榜卡 {retired} 帖（改挂榜单孩）", flush=True)

    rank_ref = _top_week(rank_kid) if rank_kid else None
    _sync_week_card(rank_kid, CirclePost.CARD_RANK_TOP, rank_ref)
    c, s = _emit(rank_kid, CirclePost.CARD_RANK_TOP, rank_ref)
    created, skipped = created + c, skipped + s

    # 观察期孩：周报卡（有词账的那个完整周）+ 上榜卡
    obs_days = sorted(
        {
            int(r.created_at.strftime("%Y%m%d"))
            for r in db.query(WordsLedger)
            .filter(WordsLedger.child_id == obs_kid.id, WordsLedger.is_deleted == 0)
            .all()
            if r.created_at
        }
    )
    report_week = None
    for ymd in reversed(obs_days):
        day = datetime.strptime(str(ymd), "%Y%m%d").date()
        monday = day - timedelta(days=day.weekday())
        if monday <= CircleSnapshotService.last_complete_week()[0]:
            report_week = int(monday.strftime("%Y%m%d"))
            break
    _sync_week_card(obs_kid, CirclePost.CARD_WEEKLY_REPORT, report_week)
    c, s = _emit(obs_kid, CirclePost.CARD_WEEKLY_REPORT, report_week)
    created, skipped = created + c, skipped + s
    obs_ref = _top_week(obs_kid)
    _sync_week_card(obs_kid, CirclePost.CARD_RANK_TOP, obs_ref)
    c, s = _emit(obs_kid, CirclePost.CARD_RANK_TOP, obs_ref)
    created, skipped = created + c, skipped + s

    # 押金孩：上榜卡
    dep_ref = _top_week(dep_kid)
    _sync_week_card(dep_kid, CirclePost.CARD_RANK_TOP, dep_ref)
    c, s = _emit(dep_kid, CirclePost.CARD_RANK_TOP, dep_ref)
    created, skipped = created + c, skipped + s

    # 退会孩：完读卡（历史小读者语义——退会后帖子仍在，正是产品要展示的"成就永不回收"）
    first_book = (
        db.query(WordsLedger)
        .filter(WordsLedger.child_id == withdrawn_kid.id, WordsLedger.is_deleted == 0)
        .first()
        if withdrawn_kid
        else None
    )
    if first_book:
        title = db.query(Book).filter(Book.id == first_book.book_id).first()
        c, s = _emit(withdrawn_kid, CirclePost.CARD_FINISH_BOOK, first_book.book_id)
        created, skipped = created + c, skipped + s
        if c:
            print(
                f"c   退会孩完读卡：《{title.title if title else first_book.book_id}》", flush=True
            )
    return created, skipped


def _ensure_circle_likes(db: Session) -> int:
    """给演示帖补**真实点赞行**（circle_likes）+ 对齐 like_count。

    - 点赞人池 = **全部在册会员孩子**（正式/观察期）。点赞不需要阅读数据（真人在 APP 里
      也是刷到就能赞），所以不设"有词账"门槛——2026-09-17 首版限成"有词账的会员"，
      结果池子只剩 3 人、每帖都只有 2 个赞，梯度做不出来（观感反而更假）。
      排除作者自己（点赞墙上出现自己的头像会穿帮）；未入会 / 待评估 / 已退会不参与
      （这几种状态进不去阅读圈，是各自的异常态演示载体）。
    - like_count = 真实赞数 + 馆长赞（真链路 admin_like() 就是这么 +1 的，
      见 _ensure_demo_circle_visuals 的同口径注释）
    - 幂等：先清库里"作者自赞"的历史行（早期 seed 造的），再按目标数补；已够则不动
    """
    from backend.domain.identity.models import Child
    from backend.domain.reading_circle.models import CircleLike, CirclePost

    # 各卡型的点赞目标数（梯度：越"高光"的卡赞越多，看着像真有人在看）
    TARGET = {
        CirclePost.CARD_MILESTONE: 7,
        CirclePost.CARD_PERFECT_QUIZ: 5,
        CirclePost.CARD_RANK_TOP: 4,
        CirclePost.CARD_BREAKTHROUGH: 3,
        CirclePost.CARD_WEEKLY_REPORT: 3,
        CirclePost.CARD_STREAK: 2,
        CirclePost.CARD_FINISH_BOOK: 2,
    }
    readers = (
        db.query(Child)
        .filter(
            Child.is_deleted == 0,
            Child.member_status.in_([Child.MEMBER_FORMAL, Child.MEMBER_OBSERVATION]),
        )
        .order_by(Child.id)
        .all()
    )
    added = removed = 0
    for post in db.query(CirclePost).filter(CirclePost.is_deleted == 0).all():
        # 清作者自赞（早期 seed 留下的；一孩对一帖一赞的唯一索引不含 is_deleted → 软删）
        self_likes = (
            db.query(CircleLike)
            .filter(
                CircleLike.post_id == post.id,
                CircleLike.child_id == post.child_id,
                CircleLike.is_deleted == 0,
            )
            .all()
        )
        for row in self_likes:
            row.is_deleted = 1
            removed += 1
        db.flush()
        have = (
            db.query(CircleLike)
            .filter(CircleLike.post_id == post.id, CircleLike.is_deleted == 0)
            .all()
        )
        have_ids = {r.child_id for r in have}
        want = TARGET.get(post.card_type, 2)
        pool = [c for c in readers if c.id != post.child_id]
        for candidate in pool:
            if len(have_ids) >= want:
                break
            if candidate.id in have_ids:
                continue
            db.add(
                CircleLike(
                    post_id=post.id,
                    parent_id=candidate.parent_id,
                    child_id=candidate.id,
                    liker_child_id=candidate.id,
                    created_at=datetime.now() - timedelta(hours=6 + len(have_ids)),
                )
            )
            have_ids.add(candidate.id)
            added += 1
        db.flush()
        real = (
            db.query(CircleLike)
            .filter(CircleLike.post_id == post.id, CircleLike.is_deleted == 0)
            .count()
        )
        post.like_count = real + (1 if post.admin_liked else 0)
    if removed:
        print(f"c   清理作者自赞 {removed} 行（点赞墙上不该出现作者自己）", flush=True)
    return added


def seed() -> None:
    db = SessionLocal()
    try:
        parent = _ensure_demo_parent(db)
        _ensure_demo_child(db, parent)
        demo_child = (
            db.query(Child).filter(Child.parent_id == parent.id, Child.is_deleted == 0).first()
        )
        _ensure_demo_books(db)
        demo_child = (
            db.query(Child).filter(Child.parent_id == parent.id, Child.is_deleted == 0).first()
        )
        if demo_child is not None:
            _ensure_demo_deposit(db, demo_child)
            # 订单图标载体（G5）：押金单 wallet / 自定义单 receipt——紧跟押金之后（同域、金额同源）
            _ensure_demo_icon_carrier_orders(db, demo_child)
            _ensure_demo_borrow(db, demo_child)
            _ensure_demo_growth(db, demo_child)
            _ensure_demo_quiz_journey(db, demo_child)
            _ensure_demo_fav_reservation(db, demo_child)
            _ensure_demo_vocabulary(db, demo_child)
        _ensure_demo_activity(db)
        _ensure_demo_wm3_states(db)
        # WM10 评估报告图（依赖：WM3 观察期孩/待评估孩 —— 必须在 wm3_states 之后）
        _ensure_demo_observation_reports(db)
        # 逾期借阅依赖演示孩（if 块内造）；押金孩依赖 WM3 家长（wm3_states 造）——
        # 故 t41_data 必须在两者之后（R3 顺序教训：跨段依赖按建序排）
        _ensure_demo_t41_data(db, demo_child)
        # 观察期孩的在用预约（依赖 WM3 家族已建 → 必须排在 wm3_states 之后）
        _ensure_watcher_active_reservation(db)
        # S21 载体：在既有预约之上把该书剩余副本也锁掉（全锁书 → 扫它才看得到"预约锁定"拦截）
        _ensure_locked_book_carrier(db)
        _ensure_activity_covers(db)
        # 活动图文详情 + 往期回顾演示素材（依赖：活动已建、封面已生成——B/C 批）
        _ensure_past_activities(db)
        _ensure_activity_detail_blocks(db)
        _ensure_demo_wm13_states(db)
        # WM4-10 批量验收补数（依赖：演示孩/小红家长、WM3 三孩、Activity 1、WM13 退款演示孩
        # ——必须在这些段之后；教训 65：跨段依赖按建序排）
        _ensure_wm4_10_acceptance_data(db)
        # WM14-A 阅读圈演示帖（依赖：演示孩/WM3 观察期孩+押金孩——上述段之后）
        _ensure_demo_circle(db)
        # WM14-B 周榜快照演示（依赖：上述孩子档案 + 书目；词账 → 快照任务真跑）
        _ensure_demo_circle_rank(db)
        # WM15 视觉演示（依赖：上述帖子 + 孩子档案；白名单头像 + 缩略图回填）
        _ensure_demo_circle_visuals(db)
        # 顺序即契约：收尾补数必须在上面的词账/榜单快照/视觉全部就位之后
        _ensure_demo_circle_extra(db)
        now = datetime.now()
        _upsert_notification(
            db,
            parent,
            scene="borrow.success",
            category="借阅",
            title="借书成功",
            content="《Dog Man》已借出，应还日期 "
            + (now + timedelta(days=30)).strftime("%Y-%m-%d")
            + "，请按时归还或续借。",
            ref_type="borrow_record",
            ref_id="901",
            dedup_key="1",
            wechat_status=Notification.WECHAT_SKIPPED,
        )
        _upsert_notification(
            db,
            parent,
            scene="borrow.overdue",
            category="借阅",
            title="图书已逾期",
            content="《Harry Potter》已逾期 3 天未还（应还日期 "
            + (now - timedelta(days=3)).strftime("%Y-%m-%d")
            + "），请尽快归还。",
            ref_type="borrow_record",
            ref_id="902",
            dedup_key="1",
            wechat_status=Notification.WECHAT_FAILED,
            wechat_error="订阅额度不足（演示失败态）",
        )
        _upsert_notification(
            db,
            parent,
            scene="member.expire_remind",
            category="会员",
            title="会员续费提醒",
            content="孩子 演示孩 的正式会员将在 7 天后（"
            + (now + timedelta(days=7)).strftime("%Y-%m-%d")
            + "）到期，请及时续费。",
            ref_type="child",
            ref_id="1",
            dedup_key="7",
            read_at=now - timedelta(hours=2),
            wechat_status=Notification.WECHAT_SKIPPED,
        )
        _upsert_notification(
            db,
            parent,
            scene="money.refund_received",
            category="资金",
            title="退款到账",
            content="退款 500.00 元已到账（人工打款登记）。",
            ref_type="refund_request",
            ref_id="801",
            dedup_key="1",
            read_at=now - timedelta(hours=5),
            wechat_status=Notification.WECHAT_SENT,
        )
        _upsert_notification(
            db,
            parent,
            scene="activity.remind",
            category="活动",
            title="活动提醒",
            content="《故事会》将于 1 天后（"
            + (now + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
            + "）开始，地点：馆内，请提前到场。",
            ref_type="activity",
            ref_id="601",
            dedup_key="1",
            wechat_status=Notification.WECHAT_SKIPPED,
        )
        _upsert_run(db, "member_expire_check", "success", 0, None, now - timedelta(minutes=10))
        _upsert_run(
            db,
            "overdue_mark",
            "failed",
            0,
            "演示失败：DatabaseError(Connection refused)（演示 failed 态）",
            now - timedelta(minutes=8),
        )
        _upsert_run(
            db,
            "activity_remind",
            "skipped",
            0,
            "配置节点为空，跳过（演示 skipped 态）",
            now - timedelta(minutes=6),
        )
        # ---------- C42 验收扩充：8 分类全场景演示（19 条，未读 10 / 已读 9） ----------
        demo_notifs = [
            # 未读 · 资金/借阅/阅读/预约/报告
            dict(
                scene="money.order_paid",
                category="资金",
                title="订单支付成功",
                content="线下会员服务费（观察期）500.00 元已支付成功。",
                ref_type="order",
                ref_id="903",
                read_at=None,
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(minutes=30),
            ),
            dict(
                scene="borrow.returned",
                category="借阅",
                title="还书成功",
                content="《The Cat in the Hat》已归还，感谢按时还书，期待下次阅读！",
                ref_type="borrow_record",
                ref_id="904",
                read_at=None,
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(hours=1),
            ),
            dict(
                scene="borrow.due_remind",
                category="借阅",
                title="借阅即将到期",
                content="《Charlotte's Web》将在 3 天后（"
                + (now + timedelta(days=3)).strftime("%Y-%m-%d")
                + "）到期，可续借 1 次（延长 7 天）。",
                ref_type="borrow_record",
                ref_id="905",
                read_at=None,
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(hours=2),
            ),
            dict(
                scene="reading.quiz_result",
                category="阅读",
                title="阅读小挑战通过",
                content="恭喜！《Dog Man》阅读小挑战答对 4/5（通过），有效词数 +2500 已入账。",
                ref_type="quiz",
                ref_id="911",
                read_at=None,
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(hours=3),
            ),
            dict(
                scene="reading.milestone",
                category="阅读",
                title="里程碑达成",
                content="累计有效阅读词数突破 100,000！获得「十万词阅读者」勋章。",
                ref_type="milestone",
                ref_id="912",
                read_at=None,
                wechat_status=Notification.WECHAT_FAILED,
                wechat_error="订阅模板未配置（演示失败态）",
                create_time=now - timedelta(hours=4),
            ),
            dict(
                scene="reservation.expiring",
                category="预约",
                title="预约即将到期",
                content="您预约的《Green Eggs and Ham》将在 12 小时后释放，请尽快到店借取。",
                ref_type="reservation",
                ref_id="913",
                read_at=None,
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(hours=5),
            ),
            dict(
                scene="report.generated",
                category="报告",
                title="周报已生成",
                content="本周阅读报告已生成：有效阅读 5 天 / 新增词数 3,200 / 打卡 5 天，点击查看。",
                ref_type="report",
                ref_id="914",
                read_at=None,
                wechat_status=Notification.WECHAT_SENT,
                wechat_error=None,
                create_time=now - timedelta(hours=6),
            ),
            # 已读 · 阅读/会员/活动/预约/资金/其他
            dict(
                scene="reading.level_up",
                category="阅读",
                title="等级提升",
                content="恭喜！累计通过 100 本，阅读等级提升至 B 级，继续加油！",
                ref_type="child",
                ref_id="921",
                read_at=now - timedelta(hours=7),
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(hours=7),
            ),
            dict(
                scene="reservation.released",
                category="预约",
                title="预约已释放",
                content="您预约的《One Fish Two Fish》超过 72 小时未到店核销，已自动释放。",
                ref_type="reservation",
                ref_id="922",
                read_at=now - timedelta(hours=8),
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(hours=8),
            ),
            dict(
                scene="member.withdraw_result",
                category="会员",
                title="退会审核结果",
                content="您的退会申请已审核通过，押金可用余额退款将原路退回。",
                ref_type="withdrawal_request",
                ref_id="923",
                read_at=now - timedelta(hours=9),
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(hours=9),
            ),
            dict(
                scene="member.pending_eval",
                category="会员",
                title="已转入待评估",
                content="观察期已结束，孩子已转入「待评估」，请到馆完成阅读评估后转正。",
                ref_type="child",
                ref_id="924",
                read_at=now - timedelta(hours=10),
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(hours=10),
            ),
            dict(
                scene="activity.cancel",
                category="活动",
                title="活动取消通知",
                content="很抱歉，《绘本共读》活动因故取消，已付费用将全额退款。",
                ref_type="activity",
                ref_id="925",
                read_at=now - timedelta(hours=11),
                wechat_status=Notification.WECHAT_FAILED,
                wechat_error="用户未订阅（演示失败态）",
                create_time=now - timedelta(hours=11),
            ),
            dict(
                scene="money.deposit_paid",
                category="资金",
                title="押金到账",
                content="押金 1,200.00 元已到账，可正常借阅实体书。",
                ref_type="order",
                ref_id="926",
                read_at=now - timedelta(hours=12),
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(hours=12),
            ),
            dict(
                scene="other.evaluation_uploaded",
                category="其他",
                title="评估报告已上传",
                content="孩子的观察期阅读评估报告已上传（共 6 张图），点击查看。",
                ref_type="observation_report",
                ref_id="927",
                read_at=now - timedelta(hours=13),
                wechat_status=Notification.WECHAT_SKIPPED,
                create_time=now - timedelta(hours=13),
            ),
        ]
        for item in demo_notifs:
            _upsert_notification(db, parent, **item)
        # 收尾：全量重算成长汇总（此后不再插词账——保证 state 与流水一致）
        _resync_all_growth_states(db)
        # 收尾：词账 ↔ 测验记录对账自愈（防「已通过但 0 分」这类自相矛盾的详情页）
        healed = _ensure_ledger_attempts(db)
        if healed:
            print(f"c 词账↔测验对账：补造 {healed} 条缺失的通过记录", flush=True)
        db.commit()
        print(
            "WM11 演示数据重建完成：通知 19 条（未读 10 / 已读 9；8 分类全覆盖；"
            "wechat skipped 13 / failed 3 / sent 3），运行记录 3 条（success/failed/skipped）；"
            "其余 9 任务保持『从未运行』态。"
        )
    finally:
        db.close()


if __name__ == "__main__":
    seed()
