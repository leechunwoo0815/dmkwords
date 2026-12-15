# tests/unit/test_r9_demo_mask_scope_20261130.py — R9 演示账号脱敏覆盖面（2026-11-30）
"""专家复审 R9：B0-6 只脱了登录载荷与 children 列表，growth 域（成长档案/周报月报/榜单/护照）
仍把库内真实姓名、英文名、头像交给演示 token —— 生产 demo 目前是合成数据，一旦灌真数据即泄露。

判定口径（以代码为准，不是新造）：
  · 演示账号 = `.env` 的 `DEMO_LOGIN_PHONE` 指向的家长档案（`identity.auth.login_demo` 签 token）；
  · "演示会话" = 家长 token 带 `demo: true` 声明。`auth._parent_and_payload_from_token` 把结论写进
    `db.info["demo_session"]`，growth service 出口用 `demo_mask.is_demo_session(db)` 读——
    判定在**唯一解析口**，换路由也漏不掉，router 零改动。
  · 非演示会话（含管理端：它不走家长 token）一律原值返回。

判据（去修复即红）：
  1. 演示会话：growth/summary、passport、reports、leaderboard、points 里姓名/英文名/头像呈脱敏形态，
     且响应中**不出现**真实姓名、手机号、会员码；
  2. 演示会话看榜单：别家孩子的英文名/头像同样不下发（榜单是审核员能截到的"别人家"数据）；
  3. 非演示会话：同一接口逐字段等于 **service 真值**（整个 dict 比对 + 响应里没有任何 `*`）；
  4. 脱敏不落库：库内姓名/手机号/会员码/头像仍是真值；
  5. 脱敏函数自身：None / 空串 / 超短串 / 已脱敏串（幂等）。
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from backend.config import get_settings
from backend.domain.identity.demo_mask import (
    avatar_if_demo,
    is_demo_session,
    mark_demo_session,
    mask_member_code,
    mask_name,
    mask_name_optional,
    mask_phone,
    member_code_if_demo,
    name_if_demo,
    phone_if_demo,
)


class _FakeDb:
    """最小 Session 替身：`mark_demo_session` 只碰 `.info` 这一处。"""

    def __init__(self) -> None:
        self.info: dict = {}


# ---------------- 1. 脱敏函数自身（单一实现的契约） ----------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),  # None 不炸
        ("", ""),  # 空串保持空
        ("   ", ""),  # 纯空白 strip 后为空
        ("李", "李*"),  # 单字也补 1 星（既有口径 max(1, len-1)，不擅自改）
        ("李小明", "李**"),  # 留首字
        ("Tommy", "T****"),  # 英文名同口径
        ("张*", "张*"),  # 已脱敏串：短串保持
        ("张**", "张**"),  # 已脱敏串幂等
    ],
)
def test_mask_name_cases(raw, expected):
    assert mask_name(raw) == expected


@pytest.mark.parametrize("raw", ["李小明", "Tommy", "张*", "张**", "小朋友012"])
def test_mask_name_is_idempotent(raw):
    once = mask_name(raw)
    assert mask_name(once) == once, f"name 脱敏不幂等：{raw!r} → {once!r} → {mask_name(once)!r}"


def test_mask_name_optional_keeps_none():
    assert mask_name_optional(None) is None
    assert mask_name_optional("") is None
    assert mask_name_optional("Tommy") == "T****"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),
        ("", ""),
        ("12345", "*****"),  # ≤7 位整串打星（长度保持）
        ("1234567", "*******"),
        ("13900004444", "139****4444"),  # 留前 3 后 4
        ("139****4444", "139****4444"),  # 已脱敏串幂等
    ],
)
def test_mask_phone_cases(raw, expected):
    assert mask_phone(raw) == expected


def test_mask_phone_is_idempotent():
    for raw in ("13900004444", "139****4444", "12345678"):
        once = mask_phone(raw)
        assert mask_phone(once) == once, f"phone 脱敏不幂等：{raw!r} → {once!r}"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),  # 空 → None（不把 None 变空串，前端"联系馆员"兜底依赖它）
        ("", None),
        ("AB", "AB****"),  # 极短码也至少 4 星
        ("M12345678", "M1*******"),
        ("M1*******", "M1*******"),  # 已打码幂等
    ],
)
def test_mask_member_code_cases(raw, expected):
    assert mask_member_code(raw) == expected


def test_demo_session_flag_default_off():
    db = _FakeDb()
    assert is_demo_session(db) is False
    # 非演示：包装函数原值返回（不是"复制一份再返回"）
    assert name_if_demo(db, "李小明") == "李小明"
    assert name_if_demo(db, None) is None
    assert phone_if_demo(db, "13900004444") == "13900004444"
    assert member_code_if_demo(db, "M12345678") == "M12345678"
    assert avatar_if_demo(db, "cat_sun") == "cat_sun"


def test_demo_session_flag_masks_everything():
    db = _FakeDb()
    mark_demo_session(db, True)
    assert is_demo_session(db) is True
    assert name_if_demo(db, "李小明") == "李**"
    assert name_if_demo(db, "Tommy") == "T****"
    assert phone_if_demo(db, "13900004444") == "139****4444"
    assert member_code_if_demo(db, "M12345678") == "M1*******"
    assert avatar_if_demo(db, "cat_sun") is None


def test_mark_demo_session_tolerates_non_session_object():
    """非 Session 对象（假对象/第三方包装）不得把请求打成 500。"""
    mark_demo_session(object(), True)
    assert is_demo_session(object()) is False


# ---------------- 2. 数据夹具 ----------------


@pytest.fixture
def demo_phone(monkeypatch):
    """把 `DEMO_LOGIN_PHONE` 指向指定手机号（`get_settings` 是 lru_cache 单例，必须清缓存）。"""

    def _set(phone: str) -> None:
        monkeypatch.setenv("DEMO_LOGIN_PHONE", phone)
        # X-02（2026-12-06）：演示登录取"显式开关 + 手机号"两道，测试同口径打开
        monkeypatch.setenv("DEMO_LOGIN_ENABLED", "true")
        get_settings.cache_clear()

    yield _set
    get_settings.cache_clear()


def _clear_rate_limit() -> None:
    from backend.middleware.rate_limit import _limiter

    _limiter._requests.clear()


def _book(client, h, title: str = "脱敏测试书") -> dict:
    r = client.post(
        "/api/admin/books",
        # ISBN 校验只收 13 位纯数字（catalog.constants.ISBN_RE）；每用例独立库，可用同一号
        json={"isbn": "9781234567897", "title": title, "word_count": 5000},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _family(client, h, phone: str, parent_name: str, child_name: str, english: str, avatar: str):
    parent = client.post(
        "/api/admin/members/parents", json={"name": parent_name, "phone": phone}, headers=h
    ).json()
    child = client.post(
        f"/api/admin/members/parents/{parent['id']}/children",
        json={"name": child_name},
        headers=h,
    ).json()
    r = client.put(
        f"/api/admin/members/children/{child['id']}",
        json={"english_name": english, "avatar": avatar},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return parent, child


def _make_formal_with_words(db, child_id: int, book_id: int, words: int) -> None:
    """正式会员（周期榜只收有效会员）+ 一条本周词账（榜单需要有词才上榜）。"""
    from backend.domain.growth.models import WordsLedger
    from backend.domain.identity.models import Child

    db.query(Child).filter(Child.id == child_id).update(
        {
            "member_status": Child.MEMBER_FORMAL,
            "member_expire": date.today() + timedelta(days=30),
        }
    )
    db.add(WordsLedger(child_id=child_id, book_id=book_id, word_count=words))
    db.commit()


def _mini_token(client, phone: str) -> dict:
    """正式登录（测试环境 `LOGIN_DEV_CODE=1234`）→ Authorization 头。"""
    _clear_rate_limit()
    r = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _demo_login(client) -> str:
    _clear_rate_limit()
    r = client.post("/api/miniapp/login/demo", json={})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _row(db, model, pk):
    db.rollback()  # 结束旧快照：HTTP 请求在别的 Session 提交过
    return db.query(model).filter(model.id == pk).first()


# ---------------- 3. 演示会话：growth 域全出口脱敏 ----------------


def test_demo_session_growth_outlets_are_masked(client, admin_headers, db, demo_phone):
    """演示会话下 档案/护照/周报/积分明细 的姓名、英文名、头像均呈脱敏形态，且无手机号/会员码。"""
    book = _book(client, admin_headers)
    parent, child = _family(
        client, admin_headers, "13900009901", "张伟", "张小宝", "Tommy", "cat_sun"
    )
    _make_formal_with_words(db, child["id"], book["id"], 5000)
    # 积分流水：明细里只有书名，但必须证明整条响应不含任何 PII
    from backend.domain.growth.models import PointLedger

    db.add(
        PointLedger(
            child_id=child["id"],
            points=50,
            reason_type="words_convert",
            detail="《脱敏测试书》入账 5000 词折算",
        )
    )
    db.commit()
    from backend.domain.identity.models import Child

    real = _row(db, Child, child["id"])
    real_name, real_english, real_code = real.name, real.english_name, real.member_code
    assert real_code and real.avatar, "前置不成立：会员码/头像没建出来"

    demo_phone("13900009901")
    tok = _demo_login(client)
    h = {"Authorization": f"Bearer {tok}"}
    cid = child["id"]

    # ① 成长档案
    summary = client.get(f"/api/miniapp/growth/summary?child_id={cid}", headers=h)
    assert summary.status_code == 200, summary.text
    assert summary.json()["child_name"] == "张**", summary.json()

    # ② 阅读护照（姓名/英文名/头像）
    passport = client.get(f"/api/miniapp/passport?child_id={cid}", headers=h)
    assert passport.status_code == 200, passport.text
    p = passport.json()
    assert p["child_name"] == "张**", p
    assert p["english_name"] == "T****", p
    assert p["avatar"] is None, "真实头像不得下发"

    # ③ 周报数据（图片署名同源取这份 dict）
    report = client.get(f"/api/miniapp/reports/weekly?child_id={cid}", headers=h)
    assert report.status_code == 200, report.text
    rp = report.json()
    assert rp["child_name"] == "张**", rp
    assert rp["english_name"] == "T****", rp

    # ④ 积分明细（署名面：不能出现任何真值）
    points = client.get(f"/api/miniapp/points?child_id={cid}", headers=h)
    assert points.status_code == 200, points.text

    blob = json.dumps([summary.json(), p, rp, points.json()], ensure_ascii=False, default=str)
    for leak, label in (
        (real_name, "真实姓名"),
        (real_english, "真实英文名"),
        (real_code, "真实会员码"),
    ):
        assert leak not in blob, f"{label} {leak!r} 泄进了演示会话响应"


def test_demo_session_board_hides_other_families(client, admin_headers, db, demo_phone):
    """榜单是演示员能截到的"别人家"数据：演示会话下所有条目的英文名/头像都不下发。"""
    book = _book(client, admin_headers)
    demo_parent, demo_child = _family(
        client, admin_headers, "13900009902", "张伟", "张小宝", "Tommy", "cat_sun"
    )
    other_parent, other_child = _family(
        client, admin_headers, "13900009903", "李雷", "李小雷", "Jerry", "owl_sun"
    )
    _make_formal_with_words(db, demo_child["id"], book["id"], 5000)
    _make_formal_with_words(db, other_child["id"], book["id"], 3000)
    assert demo_parent["id"] != other_parent["id"]

    demo_phone("13900009902")
    h = {"Authorization": f"Bearer {_demo_login(client)}"}
    r = client.get(f"/api/miniapp/leaderboard?period=week&child_id={demo_child['id']}", headers=h)
    assert r.status_code == 200, r.text
    entries = r.json()["entries"]
    assert len(entries) >= 2, f"前置不成立：两个正式会员都应上榜：{entries}"
    for e in entries:
        assert e["name"] not in ("Tommy", "Jerry"), f"真实英文名上榜：{e}"
        assert "*" in e["name"], f"榜单单条名字未脱敏：{e}"
        assert e["avatar"] is None, f"榜单头像未清空：{e}"
    # 名次/词数不受脱敏影响（只改展示字段）
    assert [e["words"] for e in entries] == [5000, 3000], entries


# ---------------- 4. 非演示会话：逐字段与脱敏前完全一致 ----------------


def test_non_demo_session_is_identical_to_service_truth(client, admin_headers, db):
    """对照组（硬约束）：非演示会话每个接口整 dict 等于 service 真值，响应里没有任何 `*`。"""
    from backend.domain.growth.board_service import LeaderboardService, PassportService
    from backend.domain.growth.report_service import ReportService
    from backend.domain.growth.service import GrowthService
    from backend.domain.identity.models import Child

    book = _book(client, admin_headers)
    _parent, child = _family(
        client, admin_headers, "13900009904", "李雷", "李小雷", "Jerry", "owl_sun"
    )
    _make_formal_with_words(db, child["id"], book["id"], 3000)
    mini = _mini_token(client, "13900009904")
    cid = child["id"]

    summary = client.get(f"/api/miniapp/growth/summary?child_id={cid}", headers=mini)
    passport = client.get(f"/api/miniapp/passport?child_id={cid}", headers=mini)
    report = client.get(f"/api/miniapp/reports/weekly?child_id={cid}", headers=mini)
    board = client.get(f"/api/miniapp/leaderboard?period=week&child_id={cid}", headers=mini)
    for resp in (summary, passport, report, board):
        assert resp.status_code == 200, resp.text
        assert "*" not in resp.text, f"非演示会话被脱敏了：{resp.text}"

    # 逐字段比对：整 dict 相等（不是只看姓名）
    db.rollback()
    row = db.query(Child).filter(Child.id == cid).first()
    expected_report = ReportService(db).report_data(row, "weekly")
    # 路由层只补一个图片地址（不是数据字段），也要如实带上再比
    expected_report["image_url"] = f"/api/miniapp/reports/weekly/image?child_id={cid}"
    assert summary.json() == GrowthService(db).summary(row)
    assert passport.json() == PassportService(db).passport(row)
    assert report.json() == expected_report
    assert board.json() == LeaderboardService(db).board(row, "week")

    # 真值面（独立断言，避免 service 自身也错时"两边一起错"）
    assert summary.json()["child_name"] == "李小雷"
    assert passport.json()["english_name"] == "Jerry"
    assert passport.json()["avatar"] == "owl_sun"
    assert report.json()["child_name"] == "李小雷"
    assert [e["name"] for e in board.json()["entries"]] == ["Jerry"]
    assert [e["avatar"] for e in board.json()["entries"]] == ["owl_sun"]


# ---------------- 5. 脱敏不落库 + 开关唯一性 ----------------


def test_demo_masking_never_writes_back(client, admin_headers, db, demo_phone):
    """脱敏只作用于响应：库内姓名/手机号/会员码/头像仍是真值（后台/客服要用）。"""
    from backend.domain.identity.models import Child, Parent

    book = _book(client, admin_headers)
    parent, child = _family(
        client, admin_headers, "13900009905", "张伟", "张小宝", "Tommy", "cat_sun"
    )
    _make_formal_with_words(db, child["id"], book["id"], 5000)
    before = _row(db, Child, child["id"])
    snapshot = (before.name, before.english_name, before.avatar, before.member_code)

    demo_phone("13900009905")
    h = {"Authorization": f"Bearer {_demo_login(client)}"}
    for path in ("growth/summary", "passport", "reports/weekly"):
        assert (
            client.get(f"/api/miniapp/{path}?child_id={child['id']}", headers=h).status_code == 200
        )
    client.get(f"/api/miniapp/leaderboard?period=week&child_id={child['id']}", headers=h)

    db.rollback()
    after = db.query(Child).filter(Child.id == child["id"]).first()
    assert (after.name, after.english_name, after.avatar, after.member_code) == snapshot
    prow = db.query(Parent).filter(Parent.id == parent["id"]).first()
    assert prow.phone == "13900009905", "库内手机号被改了（脱敏必须只在载荷上）"


def test_session_flag_is_the_single_switch(db):
    """同一 Session、同一行数据：只翻 `demo_session` 标记就切换 真值/脱敏（证明无第二判据）。"""
    from backend.database import SessionLocal
    from backend.domain.growth.service import GrowthService
    from backend.domain.identity.models import Child, Parent

    parent = Parent(name="王芳", phone="13900009906")
    db.add(parent)
    db.flush()
    child = Child(parent_id=parent.id, name="王小芳")
    db.add(child)
    db.commit()
    cid = child.id

    db.rollback()
    row = db.query(Child).filter(Child.id == cid).first()
    real = GrowthService(db).summary(row)["child_name"]
    mark_demo_session(db, True)
    masked = GrowthService(db).summary(row)["child_name"]
    mark_demo_session(db, False)
    back = GrowthService(db).summary(row)["child_name"]
    db.close()

    assert real == "王小芳"
    assert masked == "王**"
    assert back == "王小芳", "关闭标记后必须立刻回到真值（标记不残留、不落库）"
    # 另一个 Session 默认不受影响
    other = SessionLocal()
    try:
        assert is_demo_session(other) is False
    finally:
        other.close()


def test_demo_report_image_renders_with_masked_name(client, admin_headers, db, demo_phone):
    """报告图与数据同源：演示会话取图不 500，且落盘的是 JPEG（署名走 report_data 的脱敏值）。"""
    book = _book(client, admin_headers)
    _parent, child = _family(
        client, admin_headers, "13900009907", "张伟", "张小宝", "Tommy", "cat_sun"
    )
    _make_formal_with_words(db, child["id"], book["id"], 5000)
    demo_phone("13900009907")
    tok = _demo_login(client)
    r = client.get(f"/api/miniapp/reports/weekly/image?child_id={child['id']}&token={tok}")
    assert r.status_code == 200, r.text
    assert r.content[:3] == b"\xff\xd8\xff", "报告图应为 JPEG"
