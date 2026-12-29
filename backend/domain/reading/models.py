# backend/domain/reading/models.py — 播放进度 / 打卡 / 预约
from datetime import datetime

from sqlalchemy import BigInteger, Column, Date, DateTime, Index, Integer, String, Text, text
from sqlalchemy.dialects.mysql import DATETIME as MySQLDateTime

from backend.common.base_model import BaseModel


class ReadingProgress(BaseModel):
    """播放进度（区间并集，完播判定 ≥95% 防刷核心）。

    intervals: JSON 数组 [[start_sec, end_sec], ...] 已合并排序区间。
    finished 首次达成时触发：时长记录 + 当日打卡 + Quiz 解锁（WM7）。
    """

    __tablename__ = "reading_progress"
    __table_args__ = (  # 学生×书目唯一（进程行）——P1-8（2026-10-09）：**升级为唯一索引**
        Column("child_id", Integer, nullable=False, index=True),
        # 为什么必须唯一：心跳重试/双开并发下原实现是 check-then-insert → 同一 (child, book)
        # 落两行，进度被 `first()` 随机劈开 → 覆盖率永远到不了 95%、测验永久解不开（实测）。
        # 带 is_deleted 与 `uq_order_transaction` 同款（软删行不占用唯一键）。
        Index("uq_reading_progress_child_book", "child_id", "book_id", "is_deleted", unique=True),
    )

    book_id = Column(Integer, nullable=False, index=True)
    intervals = Column(Text, nullable=False, default="[]", comment="已合并播放区间 JSON")
    coverage_seconds = Column(Integer, nullable=False, default=0, comment="累计覆盖秒数（并集）")
    total_seconds = Column(Integer, nullable=False, default=0, comment="音频总时长")
    finished = Column(Integer, nullable=False, default=0, comment="1=已完播")
    finished_at = Column(DateTime, nullable=True)
    last_position = Column(Integer, nullable=False, default=0, comment="上次播放位置（断点续播）")
    # 批 297（A-P2-02）：DATETIME(3)——秒级四舍五入会让合法 2x 心跳的墙钟差值
    # 在边界少算最多约 0.5s（×2.4 容差 ≈ 1.2s 额度），边界误判 422；毫秒精度消除该抖动。
    last_report_at = Column(
        MySQLDateTime(fsp=3), nullable=True, comment="上次上报时间（防刷：服务端墙上时钟基准）"
    )
    reading_minutes = Column(
        Integer, nullable=False, default=0, comment="阅读时长（=音频原始时长，首次完播记一次）"
    )


class CheckIn(BaseModel):
    """每日打卡（当天首次完播即打卡；与 Quiz 无关）。"""

    __tablename__ = "checkins"
    __table_args__ = (
        Column("child_id", Integer, nullable=False, index=True),
        Column("checkin_date", Date, nullable=False),
        # P1-8（2026-10-09）：同日打卡唯一——原 check-then-insert 在并发下必然漏
        # （实测 6 线程并发完播 → 6 行同日打卡）。带 is_deleted 同 `uq_order_transaction`。
        Index("uq_checkins_child_date", "child_id", "checkin_date", "is_deleted", unique=True),
    )

    book_id = Column(Integer, nullable=False, comment="触发打卡的书")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    streak = Column(Integer, nullable=False, default=1, comment="打卡时的连续天数")


class Reservation(BaseModel):
    """预约（72h 锁定；**不占借阅额度**，受独立 `reservation_limit` 约束）。"""

    __tablename__ = "reservations"

    STATUS_ACTIVE = "active"  # 锁定中
    STATUS_EXPIRED = "expired"  # 超时释放
    STATUS_CANCELLED = "cancelled"  # 家长取消
    STATUS_CHECKED_OUT = "checked_out"  # 核销转借阅
    STATUS_EXCEPTION = "exception"  # 副本异常

    #: 状态转移矩阵（第十轮 W1-4，2026-10-25）：只列**真实存在的边**（写点清单见 docs/09 第一百一十五批）。
    #: 同值写（幂等写回）由 `assert_transition` 放行，不进矩阵。
    ALLOWED_TRANSITIONS = {
        STATUS_ACTIVE: {STATUS_EXPIRED, STATUS_CANCELLED, STATUS_CHECKED_OUT, STATUS_EXCEPTION},
        STATUS_EXPIRED: set(),
        STATUS_CANCELLED: set(),
        STATUS_CHECKED_OUT: set(),
        STATUS_EXCEPTION: set(),
    }

    def can_transition(self, new_status: str) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, set())

    def assert_transition(self, new_status: str) -> None:
        """转移断言（红线：改状态机先画矩阵）。非法边抛 ConflictError；同值写放行。"""
        from backend.common.exceptions import ConflictError

        if new_status == self.status:
            return
        if not self.can_transition(new_status):
            raise ConflictError(
                f"{type(self).__name__} 当前状态 {self.status} 不允许转到 {new_status}"
            )

    child_id = Column(Integer, nullable=False, index=True)
    book_id = Column(Integer, nullable=False, index=True)
    copy_id = Column(Integer, nullable=False)
    expires_at = Column(DateTime, nullable=False, comment="锁定截止（72h）")
    status = Column(String(20), nullable=False, default=STATUS_ACTIVE, index=True)


class DictionaryWord(BaseModel):
    """词典（FEAT-055：精确查询；全量 ECDICT 后续导入，结构已对齐）。"""

    __tablename__ = "dictionary_words"

    # unique=True（第十轮 W3-03）：`scripts/import_ecdict.py` 靠 `INSERT IGNORE` 去重，
    # 而 INSERT IGNORE 只在**存在可冲突的唯一键**时才跳过重复——原先是 non_unique 普通索引，
    # "保留已有词 / 可重跑续传"的自述因此物理上不成立（重跑 = 整库再插 340 万词）。
    word = Column(String(64), nullable=False, unique=True, index=True, comment="词条（小写）")
    phonetic = Column(String(128), nullable=True, comment="音标")
    definition = Column(Text, nullable=True, comment="英文释义")
    translation = Column(Text, nullable=True, comment="中文翻译")


class Vocabulary(BaseModel):
    """生词本（查词自动收录；同词唯一；记来源书目；记累计被查次数）。"""

    __tablename__ = "vocabularies"
    __table_args__ = (Index("uq_vocab_child_word", "child_id", "word", unique=True),)

    child_id = Column(Integer, nullable=False, index=True)
    word = Column(String(64), nullable=False, comment="单词")
    book_id = Column(Integer, nullable=True, comment="来源书目（查词时正在听的书）")
    # 查词次数（2026-09-15）：生词本的成就感来自「我查过多少次」。
    # 重复查同一个词自增（此前只有 created_at 一个时间点，前端无法呈现积累感）。
    lookup_count = Column(
        Integer, nullable=False, default=1, server_default="1", comment="累计被查次数"
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class Favorite(BaseModel):
    """收藏夹（想读清单；纯标记不占额度；任何状态可用）。"""

    __tablename__ = "favorites"
    __table_args__ = (Index("uq_fav_child_book", "child_id", "book_id", unique=True),)

    child_id = Column(Integer, nullable=False, index=True)
    book_id = Column(Integer, nullable=False, comment="书目")
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class PlaybackTrace(BaseModel):
    """播放诊断轨迹（批 325）：播放页每一步带客户端时间戳落后端，供无真机复述排障。

    `parent_id` 来自鉴权 token（不信任请求体）；`client_ts` 是客户端 `Date.now()` 毫秒，
    `received_at` 是服务端接收时间（毫秒精度）。同一会话内 `seq` 从 1 递增；唯一键
    `(parent_id, session_id, seq)` 保证超时重发幂等。保留 14 天由
    `scripts/purge_soft_deleted.py` 物理清理。
    """

    __tablename__ = "playback_traces"
    __table_args__ = (
        Index(
            "uq_playback_traces_parent_session_seq", "parent_id", "session_id", "seq", unique=True
        ),
        Index("ix_playback_traces_session_ts", "session_id", "client_ts"),
        Index("ix_playback_traces_book_received", "book_id", "received_at"),
        Index("ix_playback_traces_child_received", "child_id", "received_at"),
        Index("ix_playback_traces_received", "received_at"),
    )

    parent_id = Column(Integer, nullable=False, comment="家长 ID（鉴权来源）")
    child_id = Column(Integer, nullable=True, comment="孩子 ID")
    book_id = Column(Integer, nullable=True, comment="书目 ID")
    session_id = Column(String(64), nullable=False, comment="客户端播放会话 ID")
    seq = Column(Integer, nullable=False, comment="会话内事件序号（从 1 递增）")
    client_ts = Column(BigInteger, nullable=False, comment="客户端事件时间戳（毫秒）")
    tag = Column(String(64), nullable=False, comment="事件名")
    detail = Column(Text, nullable=False, comment="事件明细 JSON 字符串")
    platform = Column(
        String(16),
        nullable=False,
        default="",
        server_default=text("''"),
        comment="平台 ios/android/ohos/devtools",
    )
    received_at = Column(
        MySQLDateTime(fsp=3),
        nullable=False,
        default=datetime.now,
        comment="服务端接收时间（毫秒精度）",
    )
