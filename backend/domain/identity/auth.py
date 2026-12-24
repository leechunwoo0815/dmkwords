# backend/domain/identity/auth.py — 小程序家长鉴权统一（A-1/T6 下沉 20260903）
"""家长 token 签发/解析、当前家长依赖、孩子归属校验、家长登录。
从各域 miniapp_router 下沉（架构门禁扩 miniapp_router 后 Router 零违规）。

query-token 鉴权：音频/图片等组件无法携带 Authorization 头时用。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Depends, Header, Request
from sqlalchemy.exc import IntegrityError

from backend.common.exceptions import ForbiddenError, UnauthorizedError, ValidationError
from backend.config import get_settings
from backend.database import get_db
from backend.domain.identity.demo_mask import (
    demo_read_blocked,
    mark_demo_session,
    mask_member_code,
    mask_name,
    mask_phone,
)
from backend.domain.identity.models import Child, Parent


def _parent_token(parent: Parent, demo: bool = False) -> str:
    """签发家长 token（P1-11：带 `gen` 代数——撤销 = parents.token_generation +1）。

    2026-11-12：`demo=True` 多带一个 `demo` 声明 = **只读演示体验**（微信审核用，审核员没有本店账号）。
    有效期压到 2 天（正式 30 天）——演示态不该长期有效。
    """
    import jwt as pyjwt

    payload = {
        "sub": str(parent.id),
        "type": "parent",
        "gen": int(parent.token_generation or 0),
        "exp": datetime.now(UTC) + timedelta(days=2 if demo else 30),
    }
    if demo:
        payload["demo"] = True
    return pyjwt.encode(payload, get_settings().SECRET_KEY, algorithm="HS256")


def _parent_from_token(token: str, db) -> Parent:
    return _parent_and_payload_from_token(token, db)[0]


def _parent_and_payload_from_token(token: str, db) -> tuple[Parent, dict]:
    """解析家长 token → (Parent, 原始 payload)；payload 可能含 `demo`（见 `_parent_token`）。"""
    import jwt as pyjwt

    try:
        payload = pyjwt.decode(token, get_settings().SECRET_KEY, algorithms=["HS256"])
    except pyjwt.PyJWTError as e:
        raise UnauthorizedError("请先登录") from e
    if payload.get("type") != "parent":
        raise UnauthorizedError("无效的家长凭证")
    parent = (
        db.query(Parent).filter(Parent.id == int(payload["sub"]), Parent.is_deleted == 0).first()
    )
    if not parent:
        raise UnauthorizedError("账号不存在")
    # P1-11（2026-10-09）：代数不符 = 已被撤销（退出登录/馆员踢下线）。
    # 老 token 无 `gen` 字段按 0 处理 → 未撤销的账号仍可用；撤销后（gen≥1）一律 401。
    if int(payload.get("gen", 0) or 0) != int(parent.token_generation or 0):
        raise UnauthorizedError("登录已失效，请重新登录")
    # R9（2026-11-30，专家复审）：脱敏判定下沉到**会话**这一层——token 带 `demo` 就是演示会话。
    # 标记挂在 `db.info`（每请求一个新 Session），growth 等 service 出口用 `is_demo_session(db)` 读。
    # 这样"换个路由就漏"不可能发生：判定发生在唯一解析口，router 一行都不用改。
    mark_demo_session(db, bool(payload.get("demo")))
    return parent, payload


GUEST_SCOPE_PUBLIC_READ = "public_read"
GUEST_SESSION_TTL_HOURS = 24
GUEST_SESSION_TTL_SECONDS = GUEST_SESSION_TTL_HOURS * 3600


def _decode_any_token(token: str, invalid_msg: str = "请先登录") -> dict:
    """无类型分派的 JWT 解码（仅校验签名/有效期）；调用方必须再校验 type/scope。"""
    import jwt as pyjwt

    try:
        return pyjwt.decode(token, get_settings().SECRET_KEY, algorithms=["HS256"])
    except pyjwt.PyJWTError as e:
        raise UnauthorizedError(invalid_msg) from e


def _assert_guest_payload(payload: dict) -> dict:
    if payload.get("type") != "guest" or payload.get("scope") != GUEST_SCOPE_PUBLIC_READ:
        raise UnauthorizedError("无效的访客凭证")
    return payload


def issue_guest_token() -> str:
    """签发短期访客只读 token（批 311）：无账号、无手机号/孩子信息，只给公开浏览白名单。

    与审核用 demo token 刻意分开：demo 复用真实演示家庭（脱敏），访客不触碰任何家长/孩子数据。
    """
    import uuid

    import jwt as pyjwt

    now = datetime.now(UTC)
    payload = {
        "type": "guest",
        "scope": GUEST_SCOPE_PUBLIC_READ,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + timedelta(hours=GUEST_SESSION_TTL_HOURS),
    }
    return pyjwt.encode(payload, get_settings().SECRET_KEY, algorithm="HS256")


def parse_guest_token(token: str) -> dict:
    """校验访客 token；任何家长/管理员/演示票据都不能当访客用（反之亦然）。"""
    if not token:
        raise UnauthorizedError("请先登录")
    payload = _decode_any_token(token, "访客体验已过期，请重新进入")
    return _assert_guest_payload(payload)


def get_visitor_ctx(
    authorization: str = Header(""), db=Depends(get_db)
) -> tuple[Parent | None, Any, dict]:
    """公开只读端点鉴权：家长 token（含审核 demo）或访客 token 二选一。

    访客返回 `(None, db, payload)`；家长返回 `(Parent, db, payload)`。只允许用在
    「图书列表/详情、活动列表/详情、往期活动、会员引导」这类公开读接口——个人/写接口
    必须继续用 `get_current_parent`（访客 token 因 type!=parent 会被 401 拒绝）。
    """
    token = (authorization or "").replace("Bearer ", "").strip()
    if not token:
        raise UnauthorizedError("请先登录")
    payload = _decode_any_token(token)
    kind = payload.get("type")
    if kind == "guest":
        return None, db, _assert_guest_payload(payload)
    if kind != "parent":
        raise UnauthorizedError("无效的凭证")
    parent, real_payload = _parent_and_payload_from_token(token, db)
    return parent, db, real_payload


def get_current_parent_ctx(
    request: Request, authorization: str = Header(""), db=Depends(get_db)
) -> tuple[Parent, Any, dict]:
    """FastAPI 依赖：解析家长 token，返回 (Parent, Session, payload)。

    需要判断"这是不是演示 token"的端点用这个（`payload["demo"]`）；其余端点仍用
    `get_current_parent`（少一个返回值，调用方不用改）。B0-6 复审 P1：演示脱敏必须覆盖
    `GET /api/miniapp/children` 这类**独立刷新路径**，而它原先拿不到 payload 就脱不了敏。
    """
    token = (authorization or "").replace("Bearer ", "").strip()
    if not token:
        raise UnauthorizedError("请先登录")
    parent, payload = _parent_and_payload_from_token(token, db)
    if payload.get("demo"):
        # `/media-ticket` 是**读取用的短票**，不是业务写：不签发票，演示态的音频/图片
        # 只能退回 30 天 token（与本批"URL 不放长期凭证"的目标相反）。票据本身仍受
        # 下面的 demo_read_blocked 约束（观察图 404 等）。
        if (
            request.method not in ("GET", "HEAD", "OPTIONS")
            and not request.url.path.endswith("/logout")
            and not request.url.path.endswith("/media-ticket")
        ):
            raise ForbiddenError("演示模式仅供浏览，未开通会员无法提交")
        # P0-02（2026-12-09 专家审计）：演示账号（DEMO_LOGIN_PHONE）是**真实会员家庭**，
        # 只读不等于"可以看真实订单/退款/押金/通知/报告/个人记录"。浏览类（书城/音频/
        # 阅读圈/活动）放行，个人业务数据一律 403——不能靠"换个路由就漏"。
        if demo_read_blocked(request.url.path):
            raise ForbiddenError(
                "演示模式不展示订单、资金、报告等个人数据", error_code="demo_scope"
            )
    # X-10（2026-12-06 终审 P1）：同意不是处理的前置条件 = 撤回同意后写操作照常，
    # 系统既不记录"失去合法性基础"、也不停用数据处理（《个保法》第 14 条）。
    # 口径：非 GET 一律要"当前政策版本已同意"；同意上报与退出登录本身放行。
    # 为什么只在生产态强制：本地/CI 夹具造的家长没有同意留痕（几百条用例），
    # 开发态强制等于逼测试造假；`CONSENT_ENFORCE=true` 可手动打开（用例用它验行为）。
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        path = request.url.path
        # 同 demo 口径：媒体短票是读取凭证，不是数据处理写入，不拿同意闸拦。
        if not (
            path.endswith("/consent") or path.endswith("/logout") or path.endswith("/media-ticket")
        ):
            from backend.domain.identity import consent as _consent

            # 判据只有一份（consent.write_allowed）：端点要知道"这次能不能写"时也调它，
            # 不再各自抄一遍环境条件（2026-12-08 审计 P1-07）。
            if not _consent.write_allowed(db, parent.id):
                raise ForbiddenError(
                    "请先阅读并同意《隐私政策》后再操作", error_code="consent_required"
                )
    return parent, db, payload


def get_current_parent(
    request: Request, authorization: str = Header(""), db=Depends(get_db)
) -> tuple[Parent, Any]:
    """FastAPI 依赖：解析家长 token，返回 (Parent, Session)。

    P2-11（2026-10-09 审查）：缺头/空 token 一律 **401**——原先 `Header(...)` 缺头会被
    FastAPI 参数校验拦成 422，与"未登录"语义不一致（前端按 401 触发重新登录）。

    2026-11-12（微信审核整改）：`demo` token 是**只读**的——除 `logout`（POST，退演示态）外，
    一切非 GET/HEAD/OPTIONS 请求统一 403。写端点分散在 6 个 miniapp_router 里，漏一个
    就等于演示账号能下预约/借阅/点赞，所以放在鉴权口而不是逐个端点。

    鉴权逻辑只有 `get_current_parent_ctx` 一份，这里只负责裁掉 payload。
    """
    parent, session, _payload = get_current_parent_ctx(request, authorization, db)
    return parent, session


def child_of_parent(db, parent_id: int, child_id: int) -> Child:
    """孩子归属校验（P0-F1 防越权）：查孩子且属该家长，否则 422。"""
    child = (
        db.query(Child)
        .filter(Child.id == child_id, Child.parent_id == parent_id, Child.is_deleted == 0)
        .first()
    )
    if not child:
        raise ValidationError("孩子不存在")
    return child


def children_payload(db, parent_id: int, *, demo: bool = False) -> list[dict]:
    """家长名下孩子的**唯一序列化入口**（登录与 `GET /api/miniapp/children` 共用）。

    为什么必须单源：小程序把这份列表缓存在本地，两个消费方（登录快照 / 刷新接口）
    若各写一份，字段迟早漂移。2026-09-16 用户报「点赞的头像跟我的页面的头像不匹配」——
    根因就是本地快照只此一份、且**缺 member_expire**（我的页"到期时间"行永远是空的，
    后台改了头像也不会同步）。改这里 = 两个消费方一起改。

    **演示态脱敏必须走这里**（B0-6 复审 P1，2026-11-26）：原先只脱了登录载荷，
    而小程序「会员码」页会主动拉 `GET /api/miniapp/children` 刷新（`member-code.js`），
    那条路返回的是**真实姓名/头像/完整会员码**——审核员截图即可拿到能在借阅台冒用的码。
    既然本函数自称"唯一序列化入口"，脱敏就只能在它内部按 `demo` 分流（调用方别再各脱一遍）。

    字段约定（前端消费点）：
      - id / name / english_name / avatar / level → 我的页头像、切换孩子、阅读圈头像框
      - member_status → 会员状态文案
      - member_start / member_expire → 我的页「到期时间」行（_expireLine 依赖）
    """
    children = (
        db.query(Child)
        .filter(Child.parent_id == parent_id, Child.is_deleted == 0)
        .order_by(Child.id)
        .all()
    )
    from backend.domain.growth.service import levels_map

    lv = levels_map(db, [c.id for c in children])
    rows: list[dict] = []
    for c in children:
        rows.append(
            {
                "id": c.id,  # id 保留真值：演示 token 要靠它读 GET 数据（详情/进度）
                "name": _mask_name(c.name) if demo else c.name,
                "english_name": (_mask_name(c.english_name or "") or None)
                if demo
                else c.english_name,
                "member_status": c.member_status,
                "member_start": str(c.member_start) if c.member_start else None,
                "member_expire": str(c.member_expire) if c.member_expire else None,
                "avatar": None if demo else c.avatar,
                # fix34 R4：带等级（前端按等级映射头像框档位；批查一次，禁逐条）
                "level": lv.get(c.id, "A"),
                # 会员码（2026-09-21 任务包 A 批）：小程序「会员码」页出示给借阅台扫码。
                # 历史行为空时前端走"联系馆员"兜底文案，不要把 None 当码显示。
                # 演示态打码：真码能在借阅台冒用，绝不能给审核员。
                "member_code": _mask_member_code(c.member_code) if demo else c.member_code,
            }
        )
    return rows


def _login_payload(db, parent: Parent, *, demo: bool = False) -> dict:
    """登录成功的统一载荷（三条通道共用：开发固定码 / 短信 / 微信）。

    `demo=True` 时家长与孩子的展示字段一并脱敏（B0-6；脱敏只在**这一层**做，
    孩子的脱敏再下沉到 `children_payload`，避免"登录脱了、刷新没脱"的漏口）。
    """
    return {
        "token": _parent_token(parent, demo=demo),
        "parent": {
            "id": parent.id,
            "name": _mask_name(parent.name) if demo else parent.name,
            "phone": _mask_phone(parent.phone) if demo else parent.phone,
            # WM12-C（审查 P0-3，用户裁定"线上支付只允许微信一键登录"）：
            # 前端据此隐藏支付入口——短信/固定码登录拿不到 openid，点了必然 422。
            "wechat_bound": bool((parent.wechat_openid or "").strip()),
        },
        "children": children_payload(db, parent.id, demo=demo),
    }


def authenticate_parent(db, phone: str, code: str) -> dict:
    """短信验证码登录（2026-10-08 接线）：校验通过 + 查家长 + 返回 token 与孩子列表。

    两条通道（互斥）：
      ① 开发固定码：`LOGIN_DEV_CODE` 非空且 code 与之相等 → 直接放行（供测试/演示；生产置空）；
      ② 短信验证码：表 `sms_codes` 的服务端校验（限流、一次性、失败次数上限）。
    生产 `LOGIN_DEV_CODE` 为空 ⇒ ① 恒不成立 ⇒ 任何 code 都必须过短信校验（fail-closed）。

    ⚠️ 微信 openid 是**主通道**（`login_by_wechat` / `bind_wechat`），本函数是兜底与"换手机号"用。
    """
    dev_code = get_settings().LOGIN_DEV_CODE
    if not (dev_code and code == dev_code):
        from backend.domain.identity.models import SmsCode
        from backend.domain.identity.sms_service import SmsCodeService

        SmsCodeService(db).verify(phone, code, SmsCode.PURPOSE_LOGIN)
    parent = db.query(Parent).filter(Parent.phone == phone, Parent.is_deleted == 0).first()
    if not parent:
        raise ValidationError("该手机号未注册（请到店建档）")
    return _login_payload(db, parent)


# ---------------- 微信 openid 登录（主通道） ----------------


def _wechat_openid(code: str) -> str:
    """code2session（异步集成 → 同步端点内跑一次事件循环）。"""
    import asyncio

    from backend.integrations.wechat.auth import WeChatAuth

    data = asyncio.run(WeChatAuth.code_to_session(code))
    openid = data.get("openid")
    if not openid:
        raise ValidationError("登录失败：未取到用户标识")
    return openid


def make_bind_ticket(openid: str, ttl_minutes: int = 10) -> str:
    """首次登录的绑定凭证（JWT，type=bind）：只够用来绑一次手机号，不能当登录态使。"""
    import jwt as pyjwt

    payload = {
        "sub": openid,
        "type": "bind",
        "exp": datetime.now(UTC) + timedelta(minutes=ttl_minutes),
    }
    return pyjwt.encode(payload, get_settings().SECRET_KEY, algorithm="HS256")


def parse_bind_ticket(ticket: str) -> str:
    import jwt as pyjwt

    try:
        payload = pyjwt.decode(ticket, get_settings().SECRET_KEY, algorithms=["HS256"])
    except pyjwt.PyJWTError as e:
        raise UnauthorizedError("绑定凭证无效或已过期，请重新登录") from e
    if payload.get("type") != "bind" or not payload.get("sub"):
        raise UnauthorizedError("绑定凭证无效")
    return str(payload["sub"])


def login_by_wechat(db, code: str) -> dict:
    """微信一键登录：openid 已绑家长 → 直接发登录态；未绑 → 返回 need_bind + 绑定凭证。"""
    from backend.domain.identity.sms_service import parent_by_openid

    openid = _wechat_openid(code)
    parent = parent_by_openid(db, openid)
    if parent:
        return _login_payload(db, parent)
    return {"need_bind": True, "bind_ticket": make_bind_ticket(openid)}


def _mask_phone(phone: str) -> str:
    """手机号脱敏（保留旧名）：实现已抽到 `identity.demo_mask.mask_phone`（R9 单一实现）。"""
    return mask_phone(phone)


def _mask_name(name: str) -> str:
    """姓名脱敏（保留旧名）：实现见 `identity.demo_mask.mask_name`（R9 单一实现）。"""
    return mask_name(name)


def _mask_member_code(code) -> str | None:
    """会员码打码（保留旧名）：实现见 `identity.demo_mask.mask_member_code`（R9）。"""
    return mask_member_code(code)


def _demo_payload(db, parent: Parent) -> dict:
    """演示登录载荷（B0-6）：脱敏已下沉到 `_login_payload(demo=True)` 与 `children_payload`。

    这里只负责"演示专属"的三件事：token 带 `demo` 声明（写请求在鉴权口被 403）、
    载荷标 `demo=True`（前端据此显示演示横幅）、有效期压到 2 天。
    2026-11-26 复审 P1 教训：脱敏写在调用点会漏——小程序「会员码」页另有一条
    `GET /api/miniapp/children` 刷新路径，那条路当时返回的是真实姓名/头像/会员码。
    """
    payload = _login_payload(db, parent, demo=True)
    payload["demo"] = True
    return payload


def login_demo(db) -> dict:
    """只读「演示体验」登录（2026-11-12，微信审核：审核员没有本店账号也要能体验核心功能）。

    账号来源：`.env` 的 `DEMO_LOGIN_PHONE`（**手机号**，由馆员在后台正常建档的那个演示家长）。
    两道开关缺一即关（X-02，2026-12-06 终审 P0）：
      `DEMO_LOGIN_ENABLED=true` **且** `DEMO_LOGIN_PHONE` 非空；
    关闭时段点直接 422，登录页也不显示按钮——不留"能点但用不了"的死入口。

    为什么加显式开关：原先"填了手机号 = 开启"。生产 `.env` 留着演示手机号，任何人都能
    无凭据拿到 token；脱敏又只覆盖登录载荷/孩子列表，阅读圈名片没盖 → 儿童资料可被匿名枚举。
    现在生产默认关（`DEMO_LOGIN_ENABLED` 缺省 false），要开必须同时显式确认。

    安全边界：token 带 `demo:true`，`get_current_parent` 对它的写请求一律 403，2 天过期；
    演示家长与正式会员共用同一张表，但**不新建账号、不写资料**，因此不会污染会员数据。
    载荷经 `_demo_payload` 脱敏（B0-6）；阅读圈名片/海报/信息流另在出口按会话脱敏。
    """
    settings = get_settings()
    phone = (settings.DEMO_LOGIN_PHONE or "").strip()
    if not settings.DEMO_LOGIN_ENABLED or not phone:
        raise ValidationError("演示模式未开启")
    parent = db.query(Parent).filter(Parent.phone == phone, Parent.is_deleted == 0).first()
    if not parent:
        raise ValidationError("演示账号未建档，请联系馆员")
    return _demo_payload(db, parent)


def _bind_openid_to_parent(db, openid: str, phone: str) -> dict:
    """把已验证归属的手机号与 openid 绑定（手机号必须已在馆建档）。

    家长档案由馆员"到店建档"创建（phone 唯一）——家长端**不允许自助注册**，
    所以这里只做"认领"：手机号必须已存在。同一 openid 已绑别的家长 → 拒绝（防顶号）。
    """
    from backend.domain.identity.sms_service import parent_by_openid

    parent = db.query(Parent).filter(Parent.phone == phone, Parent.is_deleted == 0).first()
    if not parent:
        raise ValidationError("该手机号未注册（请到店建档）")
    if parent.wechat_openid and parent.wechat_openid != openid:
        raise ValidationError("该手机号已绑定其他账号，请联系馆员处理")
    occupied = parent_by_openid(db, openid)
    if occupied and occupied.id != parent.id:
        raise ValidationError("当前登录账号已绑定其他手机号，请联系馆员处理")
    # P2-6（2026-10-17 第六十九批·大审查）：软删家长仍占着 `wechat_openid` 全局唯一索引；
    # 直接绑定会撞索引、被下面兜底成"刚刚已被绑定"（误导）。这里先如实拦截并给可执行指引。
    stale = db.query(Parent).filter(Parent.wechat_openid == openid, Parent.is_deleted != 0).first()
    if stale is not None:
        raise ValidationError("当前登录账号曾绑定一个已删除的家长档案，请联系馆员在后台处理后重试")
    parent.wechat_openid = openid
    try:
        db.commit()
    except IntegrityError as exc:
        # WM12-C（审查 P2-13）：`parents.wechat_openid` 是唯一索引，两个请求同时绑同一微信时
        # 后到者原先会以 500 收场（堆栈暴露）；这里是业务冲突，回滚并转 422。
        db.rollback()
        raise ValidationError("当前登录账号刚刚已被绑定，请重新登录或联系馆员处理") from exc
    return _login_payload(db, parent)


def bind_wechat(db, bind_ticket: str, phone: str, code: str) -> dict:
    """短信绑定（兼容通道）：绑定凭证 + 短信验证码 → 落 openid 并发登录态。

    `SMS_ENABLED=false` 时由 `SmsCodeService.verify` fail-closed；首次登录请走
    `bind_wechat_by_phone_code`（微信手机号快速验证，2026-10-29 起为主通道）。
    """
    from backend.domain.identity.models import SmsCode
    from backend.domain.identity.sms_service import SmsCodeService

    openid = parse_bind_ticket(bind_ticket)
    SmsCodeService(db).verify(phone, code, SmsCode.PURPOSE_BIND)
    return _bind_openid_to_parent(db, openid, phone)


def bind_wechat_by_phone_code(db, bind_ticket: str, phone_code: str) -> dict:
    """微信手机号快速验证绑定（2026-10-29 短信退役后的首次登录主通道）。

    `phone_code` 是小程序 `<button open-type="getPhoneNumber">` 回调里的 `e.detail.code`；
    服务端用它向微信换取该微信绑定的手机号，再按"手机号必须已在馆建档"认领，不依赖短信。
    """
    import asyncio

    from backend.integrations.wechat.auth import WeChatAuth

    openid = parse_bind_ticket(bind_ticket)
    phone = asyncio.run(WeChatAuth.get_phone_number(phone_code))
    if not phone:
        raise ValidationError("手机号获取失败，请重试或联系馆员")
    return _bind_openid_to_parent(db, openid, phone)
