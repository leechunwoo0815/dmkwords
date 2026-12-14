# backend/domain/catalog/models.py — 书目 / 实体副本 / 测验题目 / 音频
"""catalog 域模型（WM2 图书资产）。

表：
  books          书目（一种书；ISBN 唯一，无 ISBN 走内部编号）
  book_copies    实体副本（一本真实的纸质书，5 态 + reserved）
  quiz_questions 测验题目（一书多题备用，首期前 5 道）
  book_media_import_jobs 封面/音频批量导入任务（批 272）
"""

from sqlalchemy import Column, DateTime, Index, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.dialects.mysql import MEDIUMTEXT

from backend.common.base_model import BaseModel


class Book(BaseModel):
    """书目。"""

    __tablename__ = "books"
    # P2-4（2026-10-18 第七十六批）：书城/书目列表都是 `WHERE is_deleted=0 AND status=? ORDER BY id DESC`。
    # 原先只有 PRIMARY/internal_code/isbn 三个索引 → 3 万级书目下退化为"扫全表+过滤"（造量实测见
    # tests/unit/test_audit7_p2_indexes_20261018.py）。索引列尾用 **id**（真实排序键）而不是报告建议的
    # create_time——默认排序是 `id DESC`（= 入库先后），用 create_time 收尾仍会 filesort。
    #
    # W3-06（第十轮审查，2026-10-27，B5 批复核结论：**不加索引**）：
    # 「全部」页（无 status 筛选）确实会走 (is_deleted, status, id) + filesort，
    # 但那是**统计信息陈旧**时的计划——60k 造量实测：插入后未 ANALYZE =
    # ref 30000 行 + filesort；`ANALYZE TABLE books` 后 = PRIMARY 逆序扫描 40 行、
    # 零 filesort（有无 (is_deleted,id) 都一样，该索引从没被优化器选中）。
    # 故正确处置是**批量导入后刷新统计**（InnoDB 自动采样之外的手工兜底），
    # 加索引既无收益又添写入成本。别再加 (is_deleted, id)。
    __table_args__ = (
        Index("ix_books_deleted_status_id", "is_deleted", "status", "id"),
        # 批 275：已删除页按删除时间筛/排序（默认列表只查 is_deleted=0，不受影响）
        Index("ix_books_deleted_deleted_at", "is_deleted", "deleted_at"),
    )

    STATUS_ON = 1  # 上架
    STATUS_OFF = 0  # 下架

    isbn = Column(
        String(20), unique=True, nullable=True, index=True, comment="ISBN（无 ISBN 为空）"
    )
    # 批 275（2026-12-10 甲方）：已删除页要按删除时间筛选。删除时写入、恢复时清空；
    # 历史已删除行由迁移按 update_time 回填（近似值）。
    deleted_at = Column(DateTime(), nullable=True, comment="软删时刻（恢复时清空）")
    internal_code = Column(
        String(30), unique=True, nullable=True, comment="内部编号（无 ISBN 书目自动生成）"
    )
    title = Column(String(200), nullable=False, comment="书名")
    author = Column(String(100), nullable=False, default="", comment="作者")
    cover_path = Column(String(255), nullable=True, comment="封面存储路径（服务端统一转 JPG）")
    audio_path = Column(String(255), nullable=True, comment="音频 MP3 路径")
    audio_duration_seconds = Column(Integer, nullable=True, comment="音频总时长（秒）")
    word_count = Column(Integer, nullable=False, default=0, comment="总词数（有效词数入账依据）")
    ar_level = Column(String(10), nullable=True, comment="AR 值（可后补）")
    # 2026-12-04 客户新需求：AR 改为「档位范围」（8 档），蓝思按 13 档原文入库。
    # `ar_level` 保留为**存量兼容代表值**（老版本小程序仍读它）；新书只填 ar_min/ar_max。
    ar_min = Column(Numeric(4, 1), nullable=True, comment="AR 档位下界（如 0）")
    ar_max = Column(Numeric(4, 1), nullable=True, comment="AR 档位上界（如 0.9）")
    lexile = Column(String(32), nullable=True, comment="蓝思档位原文（如 BR70L-10L）")
    lexile_min = Column(Integer, nullable=True, comment="蓝思解析下界（BR 记负值）")
    lexile_max = Column(Integer, nullable=True, comment="蓝思解析上界")
    lexile_status = Column(
        SmallInteger,
        nullable=False,
        default=0,
        server_default="0",
        comment="0=正常 1=原文无法解析（不阻断保存）",
    )
    topic = Column(String(50), nullable=False, default="", comment="主题分类")
    grade = Column(String(50), nullable=False, default="", comment="适读年级")
    description = Column(Text, nullable=True, comment="简介")
    status = Column(SmallInteger, nullable=False, default=STATUS_ON, comment="1=上架 0=下架")

    @property
    def book_code(self) -> str:
        """对外标识：优先 ISBN，无 ISBN 用内部编号。"""
        return self.isbn or self.internal_code or ""


class BookCopy(BaseModel):
    """实体副本（一本纸质书）。"""

    __tablename__ = "book_copies"
    __table_args__ = (Index("uq_copy_code", "copy_code", "is_deleted", unique=True),)

    STATUS_AVAILABLE = "available"  # 在馆可借
    STATUS_RESERVED = "reserved"  # 预约锁定
    STATUS_BORROWED = "borrowed"  # 借出
    STATUS_MAINTENANCE = "maintenance"  # 维护中
    STATUS_LOST = "lost"  # 遗失

    # 允许的状态转移矩阵（红线 8：改状态机先画矩阵）
    ALLOWED_TRANSITIONS = {
        STATUS_AVAILABLE: {STATUS_RESERVED, STATUS_BORROWED, STATUS_MAINTENANCE, STATUS_LOST},
        STATUS_RESERVED: {STATUS_AVAILABLE, STATUS_BORROWED, STATUS_MAINTENANCE},
        STATUS_BORROWED: {STATUS_AVAILABLE, STATUS_MAINTENANCE, STATUS_LOST},
        STATUS_MAINTENANCE: {STATUS_AVAILABLE, STATUS_LOST},
        STATUS_LOST: {STATUS_AVAILABLE, STATUS_MAINTENANCE},  # 找回恢复
    }

    book_id = Column(Integer, nullable=False, index=True, comment="书目ID")
    copy_code = Column(String(40), nullable=False, comment="副本码（内部唯一）")
    status = Column(String(20), nullable=False, default=STATUS_AVAILABLE, comment="副本状态")

    def can_transition(self, new_status: str) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, set())


class QuizQuestion(BaseModel):
    """测验题目。提交测验时保存快照（WM7）；本题库可改可停用，不影响历史成绩。"""

    __tablename__ = "quiz_questions"

    TYPE_SINGLE = "single"  # 单选
    TYPE_BOOLEAN = "boolean"  # 判断

    book_id = Column(Integer, nullable=False, index=True, comment="书目ID")
    question_type = Column(String(10), nullable=False, default=TYPE_SINGLE, comment="题型")
    question_text = Column(Text, nullable=False, comment="题干")
    options = Column(Text, nullable=False, comment="选项 JSON 数组（单选4项；判断为 [对,错]）")
    answer = Column(String(200), nullable=False, comment="正确答案（单选=选项值；判断=对/错）")
    sort_order = Column(Integer, nullable=False, default=0, comment="排序（首期取前5）")
    is_active = Column(SmallInteger, nullable=False, default=1, comment="1=启用 0=停用")


class BookMediaImportJob(BaseModel):
    """封面/音频批量导入任务（批 272）：zip 解压与逐本处理在后台线程，前端轮询进度。"""

    __tablename__ = "book_media_import_jobs"

    STATUS_QUEUED = "queued"
    STATUS_RUNNING = "running"
    STATUS_DONE = "done"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"

    ALLOWED_TRANSITIONS = {
        STATUS_QUEUED: {STATUS_RUNNING, STATUS_CANCELLED},
        STATUS_RUNNING: {STATUS_DONE, STATUS_FAILED, STATUS_CANCELLED},
        STATUS_DONE: set(),
        STATUS_FAILED: set(),
        STATUS_CANCELLED: set(),
    }

    def can_transition(self, new_status: str) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, set())

    def assert_transition(self, new_status: str) -> None:
        from backend.common.exceptions import ValidationError

        if not self.can_transition(new_status):
            raise ValidationError(f"导入任务不允许从 {self.status} 变更为 {new_status}")

    status = Column(String(16), nullable=False, default=STATUS_QUEUED, index=True)
    source_name = Column(String(255), nullable=False, default="", comment="上传文件名")
    current_isbn = Column(String(32), nullable=False, default="", comment="当前处理的 ISBN")
    cancel_requested = Column(
        SmallInteger, nullable=False, default=0, server_default="0", comment="1=请求取消"
    )
    total = Column(Integer, nullable=False, default=0, comment="ISBN 文件夹总数")
    processed = Column(Integer, nullable=False, default=0, comment="已处理数")
    succeeded = Column(Integer, nullable=False, default=0, comment="成功数")
    failed = Column(Integer, nullable=False, default=0, comment="失败数")
    skipped = Column(Integer, nullable=False, default=0, comment="跳过数（未匹配/无文件）")
    # 批 282（七维 P1-6）：TEXT 只有 64KB，约 640 本导入结果即溢出；MEDIUMTEXT 16MB。
    # 结果最多保留 5000 条（约 600KB），前端列表可筛选/导出。
    result_json = Column(
        MEDIUMTEXT(),
        nullable=False,
        default="[]",
        comment="逐 ISBN 结果（失败/跳过明细）",
    )
    error = Column(Text, nullable=False, default="", comment="整体失败原因")
    actor_id = Column(Integer, nullable=True, comment="发起人 id")
    actor_name = Column(String(64), nullable=False, default="", comment="发起人显示名")
    started_at = Column(DateTime, nullable=True, comment="开始处理时间")
    heartbeat_at = Column(DateTime, nullable=True, comment="最近心跳时间")
    finished_at = Column(DateTime, nullable=True, comment="结束时间")
