"""growth 域 schemas（FE-2：测验提交响应契约，2026-10-28）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from backend.common.base_schema import BaseSchema


class QuizSubmitResponse(BaseModel):
    """小挑战提交响应。

    `extra="allow"`：通过/升级/里程碑等分支会给 dict 追加成长字段（`from_level`/`new_level`
    等），逐字段穷举会把它们过滤掉——声明已知字段 + 放行扩展，既让 OpenAPI 有真实形状，
    又不改变运行时载荷。
    """

    model_config = ConfigDict(extra="allow")

    score: int
    total: int
    passed: bool
    best_score: int
    best_percent: int
    attempts_left: int
    attempts_used: int
    points_added: int
    words_added: int
    wrong: list[Any]
    points_detail: list[Any]
    just_passed: bool
    level_up: bool
    new_milestones: list[Any]


# ---------- 管理端成长档案/报告响应契约（B5-8b）----------


class MilestoneAwardItemResponse(BaseSchema):
    """里程碑达成记录（节点词数 + 达成日期文案）。"""

    node: int
    awarded_at: str


class GrowthSummaryResponse(BaseSchema):
    """成长汇总（`GrowthService.summary`）。词数/本数/积分以流水为唯一事实源。"""

    child_id: int
    child_name: str
    words_total: int
    books_total: int
    points_total: int
    words_remainder: int
    level: str
    level_books_threshold: int
    progress_in_level: int
    milestone_nodes: list[int]
    milestones_awarded: list[int]
    milestone_awards: list[MilestoneAwardItemResponse]
    is_z_capped: bool


class WordsLedgerItemResponse(BaseSchema):
    """词数流水行（`words_list`）：书名取自 JOIN，`created_at` 为字符串。"""

    id: int
    book_id: int
    title: str
    word_count: int
    created_at: str


class PointLedgerItemResponse(BaseSchema):
    """积分明细行（`points_list`）。"""

    id: int
    points: int
    reason_type: str
    detail: str | None
    created_at: str


class QuizOverviewItemResponse(BaseSchema):
    """孩子某本书的测验状态（分母取那次作答的 `total_questions` 快照）。"""

    book_id: int
    title: str
    attempts_used: int
    best_score: int
    max_attempts: int
    total_questions: int
    passed: bool


class ChildGrowthResponse(BaseSchema):
    """管理端成长档案：汇总 + 词数流水 + 积分明细 + 测验状态。"""

    summary: GrowthSummaryResponse
    words_ledger: list[WordsLedgerItemResponse]
    points_ledger: list[PointLedgerItemResponse]
    quiz_overview: list[QuizOverviewItemResponse]


class AdjustPointsResponse(BaseSchema):
    """积分人工调整回执（只加不减，调整后累计值）。"""

    child_id: int
    points_total: int


class RecalcLevelsResponse(BaseSchema):
    """等级全量重算回执（幂等、只升不降）。"""

    threshold: int
    states: int
    level_changed: int
    milestone_new: int


class MilestoneCheckResponse(BaseSchema):
    """里程碑补发核对回执（本次新发节点词数列表）。"""

    new_nodes: list[int]


class ResetAttemptsResponse(BaseSchema):
    """重置测验次数回执（软删历史提交后的剩余次数）。"""

    child_id: int
    book_id: int
    cleared: int
    attempts_left: int


class ReportDataResponse(BaseSchema):
    """报告图数据（`ReportService.report_data`，与图片内容同源）。"""

    kind: str
    period_label: str
    child_name: str
    english_name: str | None
    books: int
    words: int
    checkin_days: int
    quiz_count: int
    quiz_avg_percent: int | None
    total_words: int
    level: str
    points_total: int


class ReportGenerateResponse(BaseSchema):
    """报告图生成回执（`path` 相对 uploads，`url` 走管理端鉴权下发）。"""

    path: str
    url: str
    data: ReportDataResponse
