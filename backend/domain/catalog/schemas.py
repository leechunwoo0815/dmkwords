# backend/domain/catalog/schemas.py — catalog 域 API Schema
import re
from datetime import date, datetime
from decimal import Decimal

from pydantic import Field, field_validator, model_validator

from backend.common.base_schema import BaseSchema, PaginatedResponse

# R7：AR 值三路统一校验（schema/导入/前端共用同一规则）
# 上限 12.9 = 美国常规学校标准最高值（用户 2026-08-28 裁定）
AR_LEVEL_RE = re.compile(r"^\d+(\.\d+)?$")
AR_LEVEL_MAX = 12.9


def validate_ar_level(value: str | None) -> str | None:
    """空/None 放行（AR 可后补）；否则校验格式与范围，非法抛 ValueError → 422。"""
    if value is None:
        return value
    s = value.strip()
    if not s:
        return None
    if not AR_LEVEL_RE.match(s):
        raise ValueError(f"AR 值格式不正确（{s}），需为 0-{AR_LEVEL_MAX} 的数字")
    if float(s) > AR_LEVEL_MAX:
        raise ValueError(f"AR 值超出范围（{s}），上限 {AR_LEVEL_MAX}")
    return s


def validate_ar_range(ar_min: Decimal | None, ar_max: Decimal | None) -> None:
    """单本录入的 AR 范围校验（允许表外自定义范围，但必须成对且有序）。

    导入走更严的“必须是 8 档之一”（见 `difficulty.find_ar_band`）——客户按表录，
    填错应报错；后台单本录入要能应对表外章节书，所以这里只校验数值域与顺序。
    """
    if (ar_min is None) != (ar_max is None):
        raise ValueError("AR 范围需同时提供下界与上界")
    if ar_min is None or ar_max is None:
        return
    if ar_min < 0 or ar_max > Decimal(str(AR_LEVEL_MAX)):
        raise ValueError(f"AR 范围需在 0-{AR_LEVEL_MAX} 内")
    if ar_min > ar_max:
        raise ValueError("AR 范围下界不能大于上界")


def clean_lexile_field(value: str | None) -> str | None:
    """单本录入的蓝思原文清洗；空串归一为 None（解析与状态由 service 落库）。"""
    if value is None:
        return None
    from backend.domain.catalog.difficulty import clean_lexile

    cleaned = clean_lexile(value)
    return cleaned or None


class BookCreateRequest(BaseSchema):
    # 2026-11-30（第一百九十七批，甲方口径）：ISBN **必填**，系统不再自动生成内部编号。
    # 为什么：无 ISBN 的书目没有去重依据（同书重复入库/副本散落），且运营实际只走扫码录入。
    isbn: str = Field(..., min_length=10, max_length=20, description="ISBN（必填；10 或 13 位）")
    title: str = Field(..., min_length=1, max_length=200)
    author: str = Field("", max_length=100)
    # P2-12：word_count 是 WM7 词数入账依据，0 词书目无业务意义（用户 2026-08-28 裁定 min 1）
    # 2026-10-12 审查 P2（T11）：books.word_count 是 INT，原先只有下界 → 溢出 500（应为 422）
    word_count: int = Field(..., ge=1, le=100_000_000)
    ar_level: str | None = Field(None, max_length=10)
    # 2026-12-04：新书按“档位范围”入库；ar_level 仅存量/旧客户端兼容
    ar_min: Decimal | None = Field(None, description="AR 档位下界")
    ar_max: Decimal | None = Field(None, description="AR 档位上界")
    lexile: str | None = Field(None, max_length=32, description="蓝思档位原文（如 BR70L-10L）")
    topic: str = Field("", max_length=50)
    grade: str = Field("", max_length=50)
    description: str | None = Field(None, max_length=2000)
    copy_count: int = Field(1, ge=1, le=99, description="入库副本数（默认1）")

    @field_validator("isbn")
    @classmethod
    def _isbn_ok(cls, v: str) -> str:
        from backend.domain.catalog.constants import ISBN_RE, clean_isbn

        cleaned = clean_isbn(v)
        if not cleaned:
            raise ValueError("ISBN 必填（系统不再自动生成内部编号）")
        if not ISBN_RE.match(cleaned):
            raise ValueError(f"ISBN 格式不正确（{v}），需 10 或 13 位（可带连字符）")
        return cleaned

    @field_validator("ar_level")
    @classmethod
    def _ar_level_ok(cls, v: str | None) -> str | None:
        return validate_ar_level(v)

    @field_validator("lexile")
    @classmethod
    def _lexile_ok(cls, v: str | None) -> str | None:
        return clean_lexile_field(v)

    @model_validator(mode="after")
    def _ar_range_ok(self):
        validate_ar_range(self.ar_min, self.ar_max)
        return self


class BookUpdateRequest(BaseSchema):
    isbn: str | None = Field(None, max_length=20, description="ISBN；可后补或修改")
    title: str = Field(..., min_length=1, max_length=200)
    author: str = Field("", max_length=100)
    # 2026-10-12 审查 P2（T11）：books.word_count 是 INT，原先只有下界 → 溢出 500（应为 422）
    word_count: int = Field(..., ge=1, le=100_000_000)
    ar_level: str | None = Field(None, max_length=10)
    ar_min: Decimal | None = Field(None, description="AR 档位下界")
    ar_max: Decimal | None = Field(None, description="AR 档位上界")
    lexile: str | None = Field(None, max_length=32, description="蓝思档位原文（如 BR70L-10L）")
    topic: str = Field("", max_length=50)
    grade: str = Field("", max_length=50)
    description: str | None = Field(None, max_length=2000)

    @field_validator("ar_level")
    @classmethod
    def _ar_level_ok(cls, v: str | None) -> str | None:
        return validate_ar_level(v)

    @field_validator("lexile")
    @classmethod
    def _lexile_ok(cls, v: str | None) -> str | None:
        return clean_lexile_field(v)

    @model_validator(mode="after")
    def _ar_range_ok(self):
        validate_ar_range(self.ar_min, self.ar_max)
        return self


class InheritedCopyInfo(BaseSchema):
    """复活/恢复时继承的旧副本（B-47）——只用于让运营核对，普通列表恒为空。"""

    id: int
    copy_code: str
    status: str


class BookResponse(BaseSchema):
    id: int
    isbn: str | None
    internal_code: str | None
    title: str
    author: str
    cover_path: str | None
    audio_path: str | None
    audio_duration_seconds: int | None
    word_count: int
    ar_level: str | None
    ar_min: float | None = None
    ar_max: float | None = None
    lexile: str | None = None
    lexile_min: int | None = None
    lexile_max: int | None = None
    lexile_status: int = 0
    topic: str
    grade: str
    description: str | None
    status: int
    # 批 266（甲方 2026-12-09）：图书录入时间。数据源是 BaseModel 的 create_time
    # （books 表无 created_at 列）；列表/详情/写接口共用 _to_book_response 同一口径。
    create_time: datetime = Field(..., description="录入时间")
    deleted_at: datetime | None = Field(None, description="删除时间（仅「已删除」列表有值）")
    copy_count: int = Field(0, description="在册副本总数")
    # B-47（2026-12-09）：同 ISBN 复活 / 软删恢复时，旧副本会原样继承——把清单交给运营核对。
    # 只在 create_book 的复活分支与 restore 响应里填充；列表/详情/普通写接口恒为空数组。
    inherited_copies: list[InheritedCopyInfo] = Field(
        default_factory=list, description="复活/恢复时继承的旧副本（需人工核对）"
    )
    question_count: int = Field(0, description="测验题目数量（含停用）")
    # P2-5：启用题数——与「测验未满 5 道」Tab 同口径（is_active=1）
    question_active_count: int = Field(0, description="启用题目数量")
    # D1：上架完整性缺失清单（仅下架态计算，仅详情接口填充）
    missing: list[str] = Field(
        default_factory=list, description="下架态缺失项（封面/音频/AR/词数/测验）"
    )
    # Q6（2026-12-05）：AR 档位分类由后端算好下发——列表与详情同源，前端不重算
    ar_band: str | None = Field(None, description="整段所在的精确档位；跨档为 null")
    ar_band_suggested: str | None = Field(None, description="跨档时的建议档（重叠面积最大）")
    ar_band_irregular: bool = Field(False, description="有 AR 但无精确档（跨档或超出档位表）")
    ar_band_outside: bool = Field(False, description="与 0–6.9 八档完全没有重叠")

    @model_validator(mode="after")
    def _classify_band(self):
        from backend.domain.catalog.difficulty import classify_ar_band

        info = classify_ar_band(self.ar_min, self.ar_max, self.ar_level)
        self.ar_band = info["exact"]
        self.ar_band_suggested = info["suggested"]
        self.ar_band_irregular = info["irregular"]
        self.ar_band_outside = info["outside"]
        return self


class BookListQuery(BaseSchema):
    page: int = Field(1, ge=1)
    page_size: int = Field(20, ge=1, le=100)
    keyword: str | None = Field(None, max_length=100, description="书名/作者/ISBN 模糊")
    ar_pending: bool = Field(False, description="AR 待配置筛选")
    status: int | None = Field(None, description="上下架筛选")
    no_cover: bool = Field(False, description="未传封面筛选")
    no_audio: bool = Field(False, description="未传音频筛选")
    quiz_incomplete: bool = Field(False, description="测验题目少于 5 道筛选")
    has_cover: bool = Field(False, description="已传封面筛选")
    has_audio: bool = Field(False, description="已传音频筛选")
    has_quiz: bool = Field(False, description="已有测验题筛选（至少 1 道启用题）")


class CopyResponse(BaseSchema):
    id: int
    book_id: int
    copy_code: str
    status: str


class CopyStatusUpdateRequest(BaseSchema):
    status: str = Field(..., description="新状态")
    reason: str = Field(..., min_length=1, max_length=200, description="操作原因（留痕）")


class QuizQuestionCreateRequest(BaseSchema):
    question_type: str = Field("single", pattern="^(single|boolean)$")
    question_text: str = Field(..., min_length=1, max_length=500)
    options: list[str] = Field(..., min_length=2, max_length=6)
    answer: str = Field(..., max_length=200)


class QuizQuestionUpdateRequest(BaseSchema):
    question_type: str = Field("single", pattern="^(single|boolean)$")
    question_text: str = Field(..., min_length=1, max_length=500)
    options: list[str] = Field(..., min_length=2, max_length=6)
    answer: str = Field(..., max_length=200)


class QuizQuestionResponse(BaseSchema):
    id: int
    book_id: int
    question_type: str
    question_text: str
    options: list[str]
    answer: str
    sort_order: int
    is_active: int

    @field_validator("options", mode="before")
    @classmethod
    def _parse_options(cls, v):
        if isinstance(v, str):
            import json as _json

            return _json.loads(v)
        return v


class CopyDamageRequest(BaseSchema):
    """报损·遗失请求（2026-10-12 拍板 P5）。"""

    kind: str = Field(..., description="damage=损坏 / lost=遗失")
    reason: str = Field(..., min_length=2, max_length=200)


class CopyVoidRequest(BaseSchema):
    """作废副本请求（X-24，批 289）：原因必填并进审计。"""

    reason: str = Field(..., min_length=2, max_length=200, description="作废原因（必填，进审计）")


class BatchDeleteRequest(BaseSchema):
    ids: list[int] = Field(..., min_length=1, description="待删除书目 ID 列表")


class BatchBookIdsRequest(BaseSchema):
    """批 275：批量恢复（无需原因）。"""

    ids: list[int] = Field(..., min_length=1, max_length=200, description="书目 ID 列表")


class BatchBookPurgeRequest(BatchBookIdsRequest):
    """批 275：批量永久删除——原因必填（与单本同口径，逐本进审计）。"""

    reason: str = Field(..., min_length=1, max_length=200, description="永久删除原因")


class PurgeDeletableRequest(BaseSchema):
    """批 275：清空所有「可删」书目（有历史的一律跳过）。"""

    reason: str = Field(..., min_length=1, max_length=200)
    confirm_text: str = Field(..., description="二次确认：必须输入「清空」")


class BatchBookOutcome(BaseSchema):
    """逐条结果（成功/跳过都要给原因，前端可直接展开）。"""

    id: int
    title: str = ""
    ok: bool
    reason: str = ""


class BatchBookResultResponse(BaseSchema):
    detail: str
    success: int
    failed: int
    items: list[BatchBookOutcome] = Field(default_factory=list)


class PurgePreviewResponse(BaseSchema):
    """清空前的诚实数字：能删多少、被历史挡住多少。"""

    total_deleted: int
    deletable: int
    blocked: int


class BatchToggleStatusRequest(BaseSchema):
    ids: list[int] = Field(..., min_length=1, description="待上下架书目 ID 列表")
    status: int = Field(..., ge=0, le=1, description="目标状态：1=上架，0=下架")


class BatchToggleStatusByFilterRequest(BaseSchema):
    """批 312：按当前列表筛选条件批量上下架（不受每页 100 条限制）。

    字段名与 `GET /api/admin/books` 查询参数同名同义；`target_status` 是目标状态，
    `status` 是当前筛选项（如「上架中/已下架」tab），不要把两者混用。
    """

    target_status: int = Field(..., ge=0, le=1, description="目标状态：1=上架，0=下架")
    keyword: str | None = Field(None, max_length=100)
    ar_pending: bool = False
    status: int | None = None
    no_cover: bool = False
    no_audio: bool = False
    quiz_incomplete: bool = False
    has_cover: bool = False
    has_audio: bool = False
    has_quiz: bool = False
    grade: str | None = None
    topic: str | None = None
    ar_band: str | None = None
    lexile_band: str | None = None
    lexile_pending: bool = False
    lexile_invalid: bool = False
    ar_irregular: bool = False
    lexile_todo: bool = False
    created_from: date | None = None
    created_to: date | None = None
    deleted_from: date | None = None
    deleted_to: date | None = None


class ImportResultResponse(BaseSchema):
    total_rows: int
    success_count: int
    failed_count: int
    errors: list[str] = Field(default_factory=list, description="行号+原因")


class BookListResponse(PaginatedResponse[BookResponse]):
    """C3：图书列表响应 = 分页结构 + 筛选 Tab 的计数。

    `counts` 键（2026-12-04 N3 起）：`all/on/off/ar/no_cover/no_audio/quiz_incomplete/
    lexile_pending/lexile_invalid`——与列表筛选**同一实现**（`book_filters`）。
    """

    counts: dict[str, int] = Field(default_factory=dict, description="Tab 计数（与列表筛选同口径）")


class DifficultyBand(BaseSchema):
    """一个难度档位：`value` 是**可回填的原文**（下拉/导入/筛选都用它）。"""

    value: str = Field(description="档位原文（如 2.5-3.5 / 530L-810L）")
    min: float = Field(description="档位下界（蓝思 BR 档为负值）")
    max: float = Field(description="档位上界")


class LexileBand(DifficultyBand):
    """蓝思档 + 它自动带入的 AR 档（2026-12-07：AR 不再手选，由蓝思派生）。"""

    ar_band: str = Field(description="该蓝思档默认带入的 AR 档")
    ar_options: list[str] = Field(
        default_factory=list, description="可选 AR 档（通常 1 个；920L-1120L 为 2 个）"
    )


class DifficultyOptionsResponse(BaseSchema):
    """难度档位清单（AR 8 档互不重叠 / 蓝思 13 档互相重叠）——前端与小程序唯一下发口。"""

    ar_bands: list[DifficultyBand]
    lexile_bands: list[LexileBand]
    topics: list[str] = Field(default_factory=list, description="主题白名单（8 值）")
    grades: list[str] = Field(default_factory=list, description="适读阶段（6 档）")


# ---------- 管理端响应契约（B5-8b：把 `{}` 响应补成可校验形状）----------


class MessageResponse(BaseSchema):
    """单句回执（删除类端点：`{"detail": "已删除"}`）。"""

    detail: str


class BookPurgeRequest(BaseSchema):
    """永久删除「已删除」书目（批 272）：原因必填并进审计。"""

    reason: str = Field(..., min_length=2, max_length=200, description="永久删除原因（必填）")


class BookMediaImportJobResponse(BaseSchema):
    """封面/音频批量导入任务状态（批 272）。"""

    id: int
    status: str
    source_name: str
    current_isbn: str = ""
    cancel_requested: int = 0
    total: int
    processed: int
    succeeded: int
    failed: int
    skipped: int
    error: str
    results: list[dict] = Field(default_factory=list, description="逐 ISBN 结果（成功/失败/跳过）")
    started_at: datetime | None = None
    heartbeat_at: datetime | None = None
    finished_at: datetime | None = None


class BatchActionResultResponse(BaseSchema):
    """批量操作回执（部分成功语义：逐条错误进 `errors`，最多 50 条）。

    `detail` 是**动作文案**（"批量删除完成"/"批量上架完成"…），由 router 拼；
    `success`/`failed`/`errors` 来自 `BookService.batch_*` 的逐条结果。
    """

    detail: str
    success: int
    failed: int
    errors: list[str]


class CopyDamageResponse(BaseSchema):
    """报损·遗失回执（`BookService.report_copy_damage` 直接返回 ORM `BookCopy`）。

    `response_model` 前该端点由 FastAPI 用 `jsonable_encoder` 摊平 ORM 实例，
    对外就是这 7 个键——这里逐字段钉住（**不换成 `CopyResponse`**：那会过滤掉
    create_time/update_time/is_deleted，线上 JSON 就变了）。
    """

    book_id: int
    copy_code: str
    status: str
    id: int
    create_time: datetime
    update_time: datetime
    is_deleted: int


# ---------- B-10（2026-12-05）：首页运营位 ----------


class OperationSlotBookItem(BaseSchema):
    """运营位里的书（管理端核对用：能看到书名与是否上架）。"""

    id: int
    title: str
    status: int
    # 批 277：运营位页面要显示封面缩略图（甲方：排版不美观）
    cover_path: str | None = None


class OperationSlotResponse(BaseSchema):
    slot_key: str
    book_ids: list[int]
    enabled: bool
    note: str
    # 2026-12-07（批 255）：按孩子 AR 自动推荐
    mode: str = "hybrid"
    ar_window: float = 0.5
    display_limit: int = 6
    exclude_read: bool = True
    books: list[OperationSlotBookItem] = []


class OperationSlotUpdateRequest(BaseSchema):
    """保存运营位（字段都可选：只改一个不影响其它）。"""

    book_ids: list[int] | None = None
    enabled: bool | None = None
    note: str | None = None
    mode: str | None = None
    ar_window: float | None = None
    display_limit: int | None = None
    exclude_read: bool | None = None
    reason: str = ""


class OperationSlotChildItem(BaseSchema):
    """运营位预览的孩子选择项（轻量；不暴露家长手机号等 PII）。"""

    id: int
    name: str
    ar_level: str | None = None
    member_status: str = ""


class OperationSlotPreviewItem(BaseSchema):
    id: int
    title: str
    status: int
    ar_min: float | None = None
    ar_max: float | None = None
    lexile: str | None = None
    cover_path: str | None = None


class OperationSlotPreviewResponse(BaseSchema):
    """管理端「按孩子预览」：今天实际会推什么、为什么。"""

    slot_key: str
    source: str
    mode: str
    child_ar: float | None = None
    window: float = 0.5
    relaxed: bool = False
    reason: str = ""
    counts: dict[str, int] = {}
    missing_book_ids: list[int] = []
    items: list[OperationSlotPreviewItem] = []
