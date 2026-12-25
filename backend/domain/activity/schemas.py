"""activity 域 schemas。

图文详情块（2026-09-20 客户需求「像公众号一样」）的结构与边界口径集中在这里——
管理端写入、小程序读取、清理脚本对账三处都用同一份常量，避免"三处各定一套"。
"""

from __future__ import annotations

from pydantic import ConfigDict, Field

from backend.common.base_schema import BaseSchema

#: 块类型（用户拍板：只做"段落块 / 图片块"两种，不引富文本）
BLOCK_PARAGRAPH = "paragraph"
BLOCK_IMAGE = "image"
BLOCK_TYPES = (BLOCK_PARAGRAPH, BLOCK_IMAGE)

#: 边界（管理端 422 拦截；上限存在的理由是手机端渲染性能与磁盘，不是技术限制）
MAX_BLOCKS = 60
MAX_IMAGES = 30
MAX_PARAGRAPH_LEN = 1000
MAX_CAPTION_LEN = 60

#: 配图落盘目录（与 `file_storage.save_activity_detail_image` 一致；服务端校验路径必须在此前缀下）
DETAIL_IMAGE_DIR = "activity_detail/"


class DetailBlock(BaseSchema):
    """一个图文块：`paragraph` 用 text；`image` 用 path（相对 uploads）+ 可选 caption。"""

    type: str = Field(..., description="paragraph / image")
    text: str | None = Field(None, max_length=MAX_PARAGRAPH_LEN, description="段落正文")
    path: str | None = Field(None, max_length=255, description="图片相对路径（image 块必填）")
    caption: str | None = Field(None, max_length=MAX_CAPTION_LEN, description="图注（可选）")


class ActivityDetailBlocksRequest(BaseSchema):
    """图文详情全量覆盖写（顺序即展示顺序）。"""

    blocks: list[DetailBlock] = Field(default_factory=list, max_length=MAX_BLOCKS)


# ---------- 管理端响应契约（B5-8b：把 `{}` 响应补成可校验形状）----------


class ActivityDetailBlockResponse(BaseSchema):
    """图文块（**响应侧**）：同一个模型覆盖两种真实形状，故字段全可空 + `exclude_unset`。

    - 列表/详情展示形态（`detail_blocks.blocks_view`）：`paragraph` → `{type,text}`；
      `image` → `{type,image_url,caption}`（URL 由服务端拼 token）。
    - 编辑器可写形态（`AdminActivityService.raw_detail_blocks`）：`paragraph` → `{type,text}`；
      `image` → `{type,path,caption}`（相对路径）。
    两种形态的键集互斥，`response_model_exclude_unset=True` 保证"没给的键不出现在 JSON 里"，
    线上载荷逐字节不变。`extra="allow"`：库里历史块若带过别的键，也照原样透传（不静默丢字段）。
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True, extra="allow")

    type: str
    text: str | None = None
    path: str | None = None
    caption: str | None = None
    image_url: str | None = None


class ActivityAdminItemResponse(BaseSchema):
    """活动列表行（`ActivityService._activity_view(with_quota=True)`）。

    `fee`/`start_at` 等金额与时间在服务层就已 `str()` 序列化，故这里声明为 `str`。
    """

    id: int
    title: str
    activity_type: str
    start_at: str
    end_at: str | None
    location: str
    fee: str
    fee_display: str
    member_only: bool
    enroll_deadline: str | None
    status: str
    description: str | None
    # 未传封面时是 None（`activity_cover_url` 对空 cover_path 返回 None）——不是空串
    cover_url: str | None
    detail_blocks: list[ActivityDetailBlockResponse]
    is_past: bool
    # 常驻活动标记（批 308）：普通活动为 None
    series_id: int | None = None
    series_weekly_text: str | None = None
    enroll_rule: str | None = None
    quota_used: int
    quota_left: int
    max_quota: int
    full: bool


class ActivityAdminDetailResponse(ActivityAdminItemResponse):
    """活动详情（`AdminActivityService.get_detail`）：列表行 + 建档时间 + 编辑态图文 + 报名计数。"""

    created_at: str | None
    enrolled_count: int
    pending_count: int
    checked_in_count: int


class ActivityBriefResponse(BaseSchema):
    """创建/编辑/取消等动作的管理端回执（只回 id/title/status）。"""

    id: int
    title: str
    status: str


class ActivityDeleteResponse(BaseSchema):
    """删除活动回执（批 313）：软删成功 + 封面/图文配图清理结果。"""

    id: int
    title: str
    deleted: bool
    cover_removed: bool
    detail_images_removed: int


class ActivityCoverUploadResponse(BaseSchema):
    """封面上传回执（相对路径，URL 由前端按 token 拼）。"""

    id: int
    cover_path: str | None


class ActivityDetailBlocksUpdateResponse(BaseSchema):
    """图文详情保存回执：回**原始块**（编辑器可写形态）。"""

    id: int
    blocks: list[ActivityDetailBlockResponse]


class ActivityDetailImageUploadResponse(BaseSchema):
    """图文配图上传回执。"""

    path: str
    url: str


class ActivityCancelResponse(BaseSchema):
    """取消整场活动的处置统计（报名/退款待审/订单作废）。"""

    activity_id: int
    refund_pending: int
    cancelled: int
    orders_voided: int


class ActivityEnrollmentAdminItemResponse(BaseSchema):
    """报名行（管理端列表：`_enrollment_view` + `child_name`）。"""

    id: int
    activity_id: int
    child_id: int
    status: str
    ticket_code: str | None
    checked_in_at: str | None
    created_at: str
    child_name: str | None


class ActivitySigninResponse(BaseSchema):
    """扫码/手输券码签到回执（门店连扫要能当场确认"签的是谁、哪场活动"）。"""

    enrollment_id: int
    child_id: int
    child_name: str | None
    activity_title: str
    ticket_code: str
    checked_in_at: str


class ActivityRefundPendingItemResponse(BaseSchema):
    """活动退款待审行（S3 起 deprecated：审核唯一入口=退款中心，契约保留兼容）。"""

    enrollment_id: int
    activity_id: int
    activity_title: str
    child_id: int
    child_name: str
    order_id: int | None
    amount: str
    reason: str
    created_at: str


class ActivityRefundReviewResponse(BaseSchema):
    """活动退款审核回执（`ActivityService.review_refund`）。

    键是 **enrollment_id**（不是退款单 id）：本端点回的是**报名行**的现状——审核通过后
    报名仍是 `refund_pending`（等 execute 成功才联动翻 refunded），拒绝则回 `enrolled`。
    真正的退款单 id 不进响应（统一台账的推进由 `RefundService` 内部完成）。
    """

    enrollment_id: int
    status: str


class ActivityVisitorEnrollResponse(BaseSchema):
    """访客手机号授权报名回执（小程序；手机号只回脱敏值）。"""

    id: int
    activity_id: int
    status: str
    phone_masked: str
    already: bool


class ActivityVisitorEnrollmentAdminItemResponse(BaseSchema):
    """管理端访客报名行（手机号供店员现场核对/查询）。"""

    id: int
    activity_id: int
    phone: str
    status: str
    checked_in_at: str | None
    created_at: str


class ActivityVisitorSigninResponse(BaseSchema):
    """店员点击访客签到回执。"""

    id: int
    activity_id: int
    phone: str
    status: str
    checked_in_at: str
    activity_title: str


class ActivityVisitorCancelResponse(BaseSchema):
    """取消访客登记回执（释放名额）。"""

    id: int
    activity_id: int
    status: str
