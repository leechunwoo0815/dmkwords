# backend/domain/reading/miniapp_router.py — 小程序家长端 API（/api/miniapp）
"""家长登录（手机号 + 验证码）。验证码校验走 `identity/auth.py`：`LOGIN_DEV_CODE`
配置的开发后门码（生产必须置空，启动硬校验拒启）或短信码，非"固定 1234"。
家长 token = JWT（type=parent）。"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import Field
from sqlalchemy.orm import Session

from backend.common.base_schema import BaseSchema
from backend.common.cache_headers import (
    PRIVATE_MAX_AGE_60,
    PUBLIC_MAX_AGE_60,
    VARY_CACHE_RESPONSES,
    request_has_credentials,
)
from backend.common.exceptions import NotFoundError, ValidationError
from backend.common.file_utils import book_cover_url, image_media_type
from backend.common.list_meta import LIST_META_RESPONSES, stamp_list_meta
from backend.common.media_paths import is_within
from backend.database import get_db
from backend.domain.catalog.models import Book
from backend.domain.identity import guards
from backend.domain.identity.auth import (
    authenticate_parent,
    child_of_parent,
    get_current_parent,
    get_current_parent_ctx,
    get_visitor_ctx,
)
from backend.domain.identity.media_ticket import (
    parent_from_media_auth,
    visitor_from_media_auth,
)
from backend.domain.reading.playback_trace_service import PlaybackTraceService
from backend.domain.reading.schemas import PlayTraceAckResponse, PlayTraceBatchRequest
from backend.domain.reading.service import (
    FavoriteService,
    ReadingService,
    ReservationService,
    ShelfService,
    VocabularyService,
)
from backend.middleware.rate_limit import rate_limit

router = APIRouter(tags=["miniapp"])

#: 批 317：访客只允许查询前 10 本在架图书（列表/详情/封面同口径），避免访客扫全库消耗带宽。
GUEST_BOOK_LIMIT = 10


class LoginRequest(BaseSchema):
    phone: str = Field(..., pattern=r"^\d{11}$")
    code: str = Field(..., description="短信验证码（开发期可用 LOGIN_DEV_CODE 配置的后门码）")


class ProgressReportRequest(BaseSchema):
    child_id: int
    book_id: int
    position: int = Field(..., ge=0)
    session_start: int | None = Field(None, ge=0)


@router.post("/login", dependencies=[Depends(rate_limit(3, 60))])
def login(body: LoginRequest, db: Session = Depends(get_db)):
    """家长登录（A-1/T6 下沉：逻辑在 identity.auth.authenticate_parent）。"""
    return authenticate_parent(db, body.phone, body.code)


@router.get("/books")
def list_books(
    keyword: str | None = None,
    # P2-10（第九轮审查）：`page` 原先无下界——`page=-1` 时 `offset=-20` 直落 MySQL 报错
    # （实测 500）。与同文件 `vocabulary` 列表、`identity/miniapp_router` 订单列表同口径钉 `ge=1`。
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    grade: str | None = None,
    topic: str | None = None,
    ar_min: float | None = None,
    ar_max: float | None = None,
    ar_band: str | None = None,
    lexile_band: str | None = None,
    has_audio: bool = False,
    sort: str = "newest",
    auth: Any = Depends(get_visitor_ctx),
):
    """书城列表（2000 本规模检索）：筛选（年级/主题/AR 区间/有音频）+ 排序 + 分页。
    ar_level 是字符串列，范围过滤/排序一律 CAST DECIMAL（非法值按 0 处理）。

    批 311：支持访客只读 token（及登录家长 token）；访客不返回任何个人数据。
    """
    from backend.domain.catalog.service import BookService

    parent, db, _payload = auth
    if parent is None:
        # 批 317：访客固定前 10 本，忽略搜索/筛选/排序/分页（防枚举绕过）
        total, books = BookService(db).list_miniapp_books(page=1, page_size=GUEST_BOOK_LIMIT)
        return {"total": min(total, GUEST_BOOK_LIMIT), "items": [_book_view(b) for b in books]}
    total, books = BookService(db).list_miniapp_books(
        keyword=keyword,
        page=page,
        page_size=page_size,
        grade=grade,
        topic=topic,
        ar_min=ar_min,
        ar_max=ar_max,
        ar_band=ar_band,
        lexile_band=lexile_band,
        has_audio=has_audio,
        sort=sort,
    )
    return {"total": total, "items": [_book_view(b) for b in books]}


@router.get("/books/{book_id}/progress")
def get_progress(book_id: int, child_id: int, auth: Any = Depends(get_current_parent)):
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)  # P0-F1 归属校验
    return ReadingService(db).get_progress(child, book_id)


@router.post("/reading/progress")
def report_progress(body: ProgressReportRequest, auth: Any = Depends(get_current_parent)):
    parent, db = auth
    child = child_of_parent(db, parent.id, body.child_id)  # P0-F1 归属校验
    # R2/C-13：播放心跳同受 AUDIO 门禁（与 audio 流同口径，防直链后心跳续听）
    from backend.domain.identity.guards import AUDIO, require_member_action

    require_member_action(db, child, AUDIO, book_id=body.book_id)
    return ReadingService(db).report_progress(
        child, body.book_id, body.position, body.session_start
    )


@router.post("/reading/play-traces", response_model=PlayTraceAckResponse)
def report_play_traces(body: PlayTraceBatchRequest, auth: Any = Depends(get_current_parent)):
    """播放页诊断轨迹批量上报（批 325；客户端毫秒时间戳 + 服务端接收时间落库）。"""
    parent, db = auth
    return PlaybackTraceService(db).report_batch(parent, body)


@router.get("/checkins")
def checkin_calendar(
    child_id: int,
    # P2-11（2026-10-17 第六十九批·大审查）：原先无上下界——`days=-1` 会 `.limit(-1)` 直落
    # MySQL 报错（500）；`days=10**9` 则一次拉全量（无分页，可拖垮库）。钉在 1..365（一年）。
    days: int = Query(30, ge=1, le=365),
    # P3（第一百一十六批）：日历页翻月按**所看的那个月**取数。原先只能请求"最近 N 条"，
    # 往前翻超过 N 就一片空白（家长以为孩子那几个月没坚持）。区间是加法的：不给则行为不变。
    start_date: date | None = None,
    end_date: date | None = None,
    auth: Any = Depends(get_current_parent),
):
    """打卡日历（默认最近 `days` 条；给了 `start_date`/`end_date` 则按日期段取）。"""
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)  # P0-F1 归属校验
    if start_date is not None and end_date is not None:
        if end_date < start_date:
            raise ValidationError("end_date 不能早于 start_date")
        # 区间跨度钉死：单次最多一年（与 `days` 的 1..365 同一纪律——防一次拉全量）
        if (end_date - start_date).days > 366:
            raise ValidationError("日期区间最多一年，请分次查询")
    return ReadingService(db).checkin_calendar(child, days, start_date, end_date)


@router.get(
    "/reservations",
    responses=LIST_META_RESPONSES,
)
def list_reservations(
    response: Response,
    child_id: int,
    # P3（第一百一十六批）：「我的预约」页要能看到已核销/已取消/已超时的单子
    # （docs/04 S35 验收点：「家长端我的预约显示已核销」）；书架/首页/详情页仍用默认
    # 的"只回锁定中"口径 ⇒ 默认值不变，既有三端行为零变化。
    include_closed: bool = False,
    auth: Any = Depends(get_current_parent),
):
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)  # P0-F1 归属校验（含 None 检查）
    svc = ReservationService(db)
    rows = svc.list_mine(child, include_closed=include_closed)
    if include_closed:
        # 含历史时是**有上限**的列表：按 P2-44 用响应头如实告知（不静默截断）
        stamp_list_meta(response, loaded=len(rows), limit=svc.HISTORY_LIMIT)
    return rows


class ReservationCreateRequest(BaseSchema):
    child_id: int
    book_id: int


class ReservationCancelRequest(BaseSchema):
    child_id: int


@router.post("/reservations")
def create_reservation(body: ReservationCreateRequest, auth: Any = Depends(get_current_parent)):
    parent, db = auth
    child = child_of_parent(db, parent.id, body.child_id)  # P0-F1 归属校验
    res = ReservationService(db).create(child, body.book_id)
    return {"id": res.id, "expires_at": str(res.expires_at), "status": res.status}


@router.post("/reservations/{reservation_id}/cancel")
def cancel_reservation(
    reservation_id: int, body: ReservationCancelRequest, auth: Any = Depends(get_current_parent)
):
    parent, db = auth
    child = child_of_parent(db, parent.id, body.child_id)  # P0-F1 归属校验
    res = ReservationService(db).cancel(child, reservation_id)
    return {"id": res.id, "status": res.status}


def _ar_label(b: Book) -> str | None:
    """AR 展示口径与后台一致：有范围用范围，只有存量单值用单值，都没有不显示。"""
    from backend.domain.catalog.difficulty import ar_range_label, effective_ar_range

    rng = effective_ar_range(b.ar_min, b.ar_max, b.ar_level)
    if not rng:
        return None
    return ar_range_label(rng[0], rng[1])


def _book_view(b: Book) -> dict:
    return {
        "id": b.id,
        "title": b.title,
        "author": b.author,
        "isbn": b.isbn,
        "word_count": b.word_count,
        "ar_level": b.ar_level,
        # N6 批 B（2026-12-05）：AR 改档位范围后，小程序要能显示 `2.5-3.5` 与蓝思原文；
        # ar_level 保留给旧版本客户端（不删字段，见任务包 §三）。
        "ar_min": float(b.ar_min) if b.ar_min is not None else None,
        "ar_max": float(b.ar_max) if b.ar_max is not None else None,
        "ar_label": _ar_label(b),
        "lexile": b.lexile,
        "lexile_status": b.lexile_status,
        "topic": b.topic,
        "grade": b.grade,
        "description": b.description,
        "cover_url": book_cover_url(b.id, b.cover_path),
        "has_audio": bool(b.audio_path),
        "audio_duration": b.audio_duration_seconds,
        "audio_url": f"/api/miniapp/books/{b.id}/audio" if b.audio_path else None,
        "off_shelf": b.status != Book.STATUS_ON,
    }


@router.get("/operation-slots", responses=VARY_CACHE_RESPONSES)
def get_operation_slot(
    response: Response,
    request: Request,
    slot_key: str = "home_recommend",
    limit: int = 6,
    child_id: int = 0,
    authorization: str = Header(""),
    db: Session = Depends(get_db),
):
    """首页「今日推荐」（B-10 + 批 255）：手动置顶 + 按孩子 AR 自动补足。

    - 游客（无 token / 无 child_id）：只走运营位/最新入库，行为与批 243 兼容；
    - 已登录 + 带 child_id：按 `child.ar_level` 推荐（±0.5，不足自动放宽），
      排除已读完/在借/已预约；同一天顺序稳定、次日轮换；
    - `source` 说清来源（slot/ar_auto/fallback），`reason` 说明为什么没走 AR
      （如 `child_ar_missing`），**不假装个性化生效**。

    B-43（批 273）：游客结果对所有人一致 → `public, max-age=60`；带凭证时结果按
    孩子 AR 个性化 → `private, max-age=60`，并固定 `Vary: Authorization`，防止共享缓存
    把游客结果复用给登录请求。
    """
    authed = request_has_credentials(request)
    response.headers["Cache-Control"] = PRIVATE_MAX_AGE_60 if authed else PUBLIC_MAX_AGE_60
    response.headers["Vary"] = "Authorization"
    from backend.domain.catalog.home_recommend import child_from_optional_auth
    from backend.domain.catalog.operation_slots import resolve_slot_books

    # 可选身份：token 失效/孩子不属于该家长 → 当游客处理（不 500、不越权）
    child = child_from_optional_auth(db, authorization, child_id)

    result = resolve_slot_books(db, slot_key, limit=max(1, min(int(limit), 20)), child=child)
    return {
        "source": result["source"],
        "mode": result["mode"],
        "configured": result["configured"],
        "child_ar": result["child_ar"],
        "window": result["window"],
        "relaxed": result["relaxed"],
        "reason": result["reason"],
        "counts": result["counts"],
        "items": [_book_view(book) for book in result["books"]],
        "missing_book_ids": result["missing_book_ids"],
    }


@router.get("/books/filter-options")
def book_filter_options(auth: Any = Depends(get_visitor_ctx)):
    """书城筛选档位清单（AR 8 档 / 蓝思 13 档 / 主题 8 / 阶段 6）。

    N6 批 B（2026-12-05）：小程序里原先把 AR 写成 4 档（0-1.9 / 2-2.9 …），与后台/导入模板的
    8 档口径不一致——同一本书在两端口径不同就会"后台筛得到、小程序筛不到"。现在与后台
    `GET /api/admin/books/difficulty-options` 共用 `book_filters.options_payload()`，**单一来源**。
    """
    from backend.domain.catalog.book_filters import options_payload

    return options_payload()


@router.get("/books/{book_id}")
def book_detail(book_id: int, auth: Any = Depends(get_visitor_ctx)):
    """书目详情（书架收藏/在借进入时补全 audio_url 等字段）；批 311 起访客可只读。"""
    from backend.domain.catalog.service import BookService

    parent, db, _payload = auth
    if parent is None:
        from backend.domain.catalog.service import BookService

        if book_id not in BookService(db).guest_visible_book_ids(GUEST_BOOK_LIMIT):
            raise NotFoundError("图书不存在")
    book = BookService(db).get_book_public(book_id)
    if not book:
        raise NotFoundError("图书不存在")
    return _book_view(book)


@router.get("/books/{book_id}/audio-permission")
def audio_permission(book_id: int, child_id: int, auth: Any = Depends(get_current_parent)):
    """R3（插修 16）：播放入口前置预检——book-detail onPlay 先查此端点，
    allowed=false 不进播放页（按 reason 分流引导文案）；判定与 audio 流同源
    （guards.check_audio——禁两端点漂移）。"""
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)
    reason = guards.check_audio(db, child, book_id)
    return {"allowed": reason == "ok", "reason": reason}


@router.get("/books/{book_id}/audio")
def book_audio(
    book_id: int,
    child_id: int | None = None,
    token: str = "",
    ticket: str = "",
    db: Session = Depends(get_db),
):
    """音频流（query 短票/令牌：innerAudioContext 无法携带 Authorization 头）。

    R2/C-13：child_id+会员守卫（guards.AUDIO 403）——此前只验家长 token，
    未缴费/退会持有效 token 可直链听书（WM12 前置清单提前命中）。"""
    import os

    from fastapi.responses import FileResponse

    from backend.config import get_settings
    from backend.domain.catalog.service import BookService
    from backend.domain.identity.auth import child_of_parent
    from backend.domain.identity.guards import AUDIO, require_member_action

    parent = parent_from_media_auth(db, token=token, ticket=ticket)  # 401 语义先行
    from backend.common.exceptions import ForbiddenError

    if child_id is None:
        raise ForbiddenError("缺少 child_id（音频流需孩子上下文做会员门禁）")
    child = child_of_parent(db, parent.id, child_id)
    require_member_action(db, child, AUDIO, book_id=book_id)
    book = BookService(db).get_book_public(book_id)
    if not book or not book.audio_path:
        raise NotFoundError("音频不存在")
    root = os.path.abspath(get_settings().UPLOADS_DIR)
    full = os.path.abspath(os.path.join(root, book.audio_path))
    if not is_within(root, full) or not os.path.isfile(full):
        raise NotFoundError("音频不存在")
    return FileResponse(full, media_type="audio/mpeg")


@router.get("/observation-images/{path:path}")
def observation_image(path: str, token: str = "", ticket: str = "", db: Session = Depends(get_db)):
    """观察期评估报告图片（仅限 observation/ 目录；query 短票/令牌鉴权 + 归属校验）。"""
    import os

    from fastapi.responses import FileResponse

    from backend.config import get_settings
    from backend.domain.identity.observation_service import ObservationReportService

    parent = parent_from_media_auth(db, token=token, ticket=ticket)
    # P0-02（2026-12-09 专家审计）：观察报告图可能含真实儿童姓名/评语，演示会话一律 404
    # （与阅读圈海报/帖子图同口径；图片上脱敏不彻底，不给出口）。
    from backend.domain.identity.demo_mask import is_demo_session

    if is_demo_session(db):
        raise NotFoundError("演示模式不提供报告图片")
    root = os.path.abspath(get_settings().UPLOADS_DIR)
    full = os.path.abspath(os.path.join(root, "observation", path))
    # P2 #26（2026-10-16，第三轮大审查）：路径判定改用项目**单一口径** `media_paths.is_within`。
    # 原先裸 `full.startswith(root/observation)` 会被同前缀兄弟目录骗过
    # （`observation/../observation-evil/x` → abspath 落在 `uploads/observation-evil/`，前缀仍成立）；
    # 当前被后续 DB 归属校验兜住，属"未来旁路"，按 docs/15 §22.5 单一口径收口。
    from backend.common.media_paths import is_within

    if not is_within(os.path.join(root, "observation"), full) or not os.path.isfile(full):
        raise NotFoundError("图片不存在")
    # C-12/T25（P0-F1 同族第五案）：数据归属校验下沉 Service（架构关 Router 零 ORM）
    # images JSON 精确匹配 + 家长归属；查无归属一律 404（防枚举探测）
    stored_path = f"observation/{path}"
    if not ObservationReportService(db).image_owned_by(parent.id, stored_path, path):
        raise NotFoundError("图片不存在")
    # 2026-09-17：新上传一律 JPEG，但**存量**观察报告是原图直存的（可能 .png）→ 按扩展名派生
    return FileResponse(full, media_type=image_media_type(path))


@router.get("/covers/{book_id}")
def book_cover(
    book_id: int,
    token: str = "",
    ticket: str = "",
    authorization: str | None = Header(None, alias="Authorization"),
    db: Session = Depends(get_db),
):
    """封面图（query 短票/令牌；同时兼容 Header 鉴权）。"""
    import os

    from fastapi.responses import FileResponse

    from backend.config import get_settings

    # 优先 query token，其次 Authorization 头，保持旧客户端兼容
    from backend.domain.catalog.service import BookService

    effective_token = token or (authorization or "").replace("Bearer ", "").strip()
    auth_parent = visitor_from_media_auth(db, token=effective_token, ticket=ticket)
    if auth_parent is None:
        from backend.common.exceptions import NotFoundError
        from backend.domain.catalog.service import BookService

        if book_id not in BookService(db).guest_visible_book_ids(GUEST_BOOK_LIMIT):
            raise NotFoundError("封面不存在")
    book = BookService(db).get_book_public(book_id)
    if not book or not book.cover_path:
        from backend.common.exceptions import NotFoundError

        raise NotFoundError("封面不存在")
    root = os.path.abspath(get_settings().UPLOADS_DIR)
    full = os.path.abspath(os.path.join(root, book.cover_path))
    if not is_within(root, full) or not os.path.isfile(full):
        from backend.common.exceptions import NotFoundError

        raise NotFoundError("封面不存在")
    return FileResponse(full)


# ---------- 生词本与查词（WM8） ----------


@router.get("/vocabulary/lookup")
def vocabulary_lookup(
    word: str,
    child_id: int,
    book_id: int | None = None,
    auth: Any = Depends(get_current_parent_ctx),
):
    """查词（命中自动进生词本；播放页下半屏查询不中断音频）。R-313：未缴费禁/过期仅音频场景/退会禁。

    2026-12-08 审计 P1-07：本端点是 GET，但会写生词本。改法**不动 API 形状**（0.1.24 已过审）：
    演示会话或当前政策未同意时，只返回词义、不落库。
    """
    parent, db, payload = auth
    child = child_of_parent(db, parent.id, child_id)
    guards.require_member_action(db, child, guards.LOOKUP, book_id=book_id)
    from backend.domain.identity import consent as _consent

    allow_record = not payload.get("demo") and _consent.write_allowed(db, parent.id)
    return VocabularyService(db).lookup(child, word, book_id, record=allow_record)


@router.get("/vocabulary/summary")
def vocabulary_summary(child_id: int, auth: Any = Depends(get_current_parent)):
    """生词本统计三口径（PRD §8.1.1 实现说明：**服务端聚合，前端不另算**）。

    与列表同挂 VOCAB_VIEW（未缴费禁、过期/退会只读=查看放行）——统计行是列表页的一部分，
    两个端点必须同一门禁，否则会出现"看得到列表却拉不到统计数字"。
    """
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)
    guards.require_member_action(db, child, guards.VOCAB_VIEW)
    return VocabularyService(db).summary(child)


@router.get(
    "/vocabulary",
    responses=LIST_META_RESPONSES,
)
def vocabulary_list(
    response: Response,
    child_id: int,
    # P3（第一百一十六批）：生词本只增不减，原实现全表回吐 + 前端整表 setData。
    # `page_size` 与 `books` 列表同款钉在 1..50（防 `page_size=10**9` 一次拉全量）。
    page: int = Query(1, ge=1),
    page_size: int = Query(VocabularyService.PAGE_SIZE, ge=1, le=50),
    auth: Any = Depends(get_current_parent),
):
    """生词本列表（**分页**；五口径统计见 `/vocabulary/summary`）。"""
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)
    guards.require_member_action(db, child, guards.VOCAB_VIEW)
    svc = VocabularyService(db)
    rows = svc.list_words(child, page=page, page_size=page_size)
    # 是否还有下一页：`summary` 已给权威口径（word_count），前端据此判"到底了"；
    # 这里仍按 P2-44 把头带上（离线/直连调 API 的消费方也能看见上限）。
    stamp_list_meta(response, loaded=len(rows), limit=page_size)
    return rows


@router.delete("/vocabulary/{vocabulary_id}")
def vocabulary_remove(vocabulary_id: int, child_id: int, auth: Any = Depends(get_current_parent)):
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)
    guards.require_member_action(db, child, guards.VOCAB_WRITE)
    VocabularyService(db).remove(child, vocabulary_id)
    return {"detail": "已删除"}


# ---------- 收藏夹（WM8） ----------


class FavoriteAddRequest(BaseSchema):
    """收藏入参（类型化：非法入参由 FastAPI 归为 422）。

    2026-10-16（第六十五批·收藏夹域解封）：原先是裸 `body: dict` + `int(body.get(...))`——
    `{"child_id": "abc"}` / 数组 / 字符串会抛 `ValueError`/`AttributeError` → **500**（应为 422）。
    形状与前端既有传参一致（仍是 `{child_id, book_id}`），只是把校验交给 FastAPI。
    """

    child_id: int
    book_id: int


@router.get(
    "/favorites",
    responses=LIST_META_RESPONSES,
)
def favorites_list(response: Response, child_id: int, auth: Any = Depends(get_current_parent)):
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)
    rows = FavoriteService(db).list_mine(child)
    # P2-44（第九轮 P3 补齐）：原先无上限（收藏不限量 → 一次全量回传）；现按最近收藏取前 200 条，
    # 上限经响应头如实告知。
    stamp_list_meta(response, loaded=len(rows), limit=FavoriteService.LIST_LIMIT)
    return rows


@router.post("/favorites")
def favorites_add(body: FavoriteAddRequest, auth: Any = Depends(get_current_parent)):
    parent, db = auth
    child = child_of_parent(db, parent.id, body.child_id)
    guards.require_member_action(db, child, guards.FAVORITE_WRITE)
    return FavoriteService(db).add(child, body.book_id)


@router.delete("/favorites/{book_id}")
def favorites_remove(book_id: int, child_id: int, auth: Any = Depends(get_current_parent)):
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)
    guards.require_member_action(db, child, guards.FAVORITE_WRITE)
    FavoriteService(db).remove(child, book_id)
    return {"detail": "已取消收藏"}


# ---------- 书架（当前在借，WM8） ----------


@router.get("/borrows")
def current_borrows(child_id: int, auth: Any = Depends(get_current_parent)):
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)
    return ShelfService(db).current_borrows(child)


class RenewSelfRequest(BaseSchema):
    child_id: int


@router.post("/borrows/{record_id}/renew")
def renew_borrow_self(
    record_id: int, body: RenewSelfRequest, auth: Any = Depends(get_current_parent)
):
    """家长自助续借（PRD §5.1「未逾期的书一键续借」；2026-10-13 第五十三轮 G6 落地）。

    校验链与馆员代办同源（`CirculationService._load_renewable`）：越权/不存在同回应 404、
    冻结期拒、会员状态无效拒、逾期拒、每本 1 次（配置）。延期从**原到期日**加 `renew_days`。
    """
    from backend.domain.circulation.service import CirculationService

    parent, db = auth
    child = child_of_parent(db, parent.id, body.child_id)
    svc = CirculationService(db)
    record = svc.renew_self(child, record_id)
    return {
        "record_id": record.id,
        "due_at": str(record.due_at),
        "renew_used": record.renew_used,
        "renew_limit": svc.renew_meta()["renew_limit"],
    }


@router.get("/continue-listening")
def continue_listening(child_id: int, auth: Any = Depends(get_current_parent)):
    """首页"继续听"卡：最近一次有进度但未读完（finished=0）的上一本。
    读完的/无进度的不返回；无续听对象返回 null（前端隐藏卡片）。"""
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)
    data = ReadingService(db).continue_listening(child)
    if not data:
        return None
    return {
        "book": _book_view(data["book"]),
        "percent": data["percent"],
        "last_position": data["last_position"],
        "due_at": data["due_at"],
    }


@router.get("/reading-records", responses=LIST_META_RESPONSES)
def reading_records(
    response: Response,
    child_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    auth: Any = Depends(get_current_parent),
):
    """逐书阅读记录（2026-12-07）：我的 → 阅读记录。

    与「阅读评语」（馆员上传的报告图）区分：这里回答"什么时间读了什么书、
    读到多少、测验过没过、拿到多少词/积分"。分页返回，页面按 `len < page_size` 收口。
    """
    parent, db = auth
    child = child_of_parent(db, parent.id, child_id)
    from backend.domain.reading.records_api import list_records

    rows = list_records(db, child.id, page=page, page_size=page_size)
    stamp_list_meta(response, loaded=len(rows), limit=page_size)
    return rows
