"""reading_circle 域 schemas。

请求体沿用 BaseSchema 内联惯例；**响应侧**模型集中在这里（B5-8b：管理端响应契约）。
"""

from __future__ import annotations

from backend.common.base_schema import BaseSchema


class CirclePostAdminItemResponse(BaseSchema):
    """管理端帖子行（`AdminCircleService._admin_post_view`；`image_url` 走鉴权端点）。"""

    id: int
    parent_name: str
    child_name: str
    child_cn_name: str
    card_type: str
    card_type_label: str
    image_url: str
    like_count: int
    admin_liked: bool
    is_pinned: bool
    created_at: str


class CirclePostListResponse(BaseSchema):
    """帖子列表分页包裹（`has_next` 由服务层按 `page*page_size < total` 算）。"""

    items: list[CirclePostAdminItemResponse]
    total: int
    page: int
    page_size: int
    has_next: bool


class CircleCardTypeOptionResponse(BaseSchema):
    """类型下拉选项（显式含「全部」——A4 三犯纪律）。"""

    value: str
    label: str


class CircleCardTypesResponse(BaseSchema):
    items: list[CircleCardTypeOptionResponse]


class CircleUnlikedCountResponse(BaseSchema):
    """未赞徽标数据源（今日新帖 admin_liked=0 计数）。"""

    count: int


class CircleOverviewResponse(BaseSchema):
    """运营概览（本周新帖/分享家长数/点赞总数/馆长赞覆盖率/类型分布）。

    `card_type_distribution` 的键是**中文类型标签**（动态集合），故用 `dict[str, int]`。
    """

    week_new_posts: int
    sharing_parents: int
    total_likes: int
    admin_liked_coverage: float
    card_type_distribution: dict[str, int]


class CircleAdminLikeResponse(BaseSchema):
    """馆长赞/取消回执（`like_count` 为原子更新后的最新值）。"""

    post_id: int
    admin_liked: bool
    like_count: int


class CirclePinResponse(BaseSchema):
    """置顶/取消置顶回执。"""

    post_id: int
    is_pinned: bool


class CircleDeleteResponse(BaseSchema):
    """超管删帖回执。"""

    id: int
    deleted: bool
