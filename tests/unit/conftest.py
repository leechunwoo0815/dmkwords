# tests/unit/conftest.py — WM1 测试夹具（真实 MySQL + 真实 HTTP 层）
"""反假绿纪律：测试走真实 MySQL（TRUNCATE 隔离）+ TestClient（真实 ASGI/HTTP 栈）。

**B5-2（2026-11-27）**：测试改跑**专用库**（`dmkwords_test`；xdist 下每 worker 再带 `_gwN`
后缀），不再与 `dev.sh` 后端共库。建库 + 迁移 + 库名白名单硬拦截都在 `tests/db_env.py`。
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Generator

from tests.db_env import detect_runner, resolve_db_name

# B5-2（2026-11-27）：**必须先于任何 backend import**——`backend/database.py` 在 import 时
# 就用 settings 建 engine，之后再改 DB_NAME 无效。xdist 下每 worker 一个库，避免并行清表互殴；
# 库名白名单与建库+迁移在 `tests/db_env.py`。
#
# **2026-11-27 CI 实测（必须记住的坑）**：原先用 `setdefault`，于是 CI 里
# `DB_NAME=dmkwords_ci` 已经存在 → 4 个 worker **共用一个库** → 各自 TRUNCATE + 重播种子，
# 并发插 `admin` 直接 1062（`Duplicate entry 'admin' for key 'admin_users.ix_admin_users_username'`）。
# 本地跑不出这个红，因为本地没设 DB_NAME。正确口径：**只要在 xdist 下，就一律加 worker 后缀**
# （无论 DB_NAME 是默认的还是外部给的）；CI 的 `dmkwords_ci` → `dmkwords_ci_gwN`，仍在白名单内。
#
# R12（2026-11-30）：库名派生（含 CI 族切换与 xdist worker 后缀）收敛到
# `tests/db_env.resolve_db_name()` 单一实现——原先这里是"默认值 + gw 后缀"两段裸逻辑，
# 与 `features/environment.py` 的 behave 侧各写一份，CI 里 behave 会继承 `DB_NAME=dmkwords_ci`。
# 运行器用 `detect_runner()` 判定而非硬编码 pytest：behave 会 `from tests.unit.conftest
# import ADMIN_TABLES`（清表清单单一事实源），那时本模块顶格再解析一次必须仍落在 bdd 族，
# 否则"behave 导入 conftest"当场跨族拒跑（`DMK_DB_RUNNER` 由 environment.py 先写入）。
#
# **写法约束（ruff E402）**：这里只能用顶格的 `os.environ[...] = ...` / `os.environ.setdefault(...)`
# 语句。曾经写成 `_WORKER = ...` + `if _WORKER:` 块 → 后面 6 个 import 全部 E402
# （ruff 只对 `os.environ` 形态的"必须早于 import 的赋值"开白名单，对 if 块不开）。
os.environ["DB_NAME"] = resolve_db_name(detect_runner())

# MySQL 命名锁（`dmkwords:scheduler` / `dmkwords:task:<name>`）是**服务器级**的，不随库变：
# xdist 多 worker 共用一个服务器时必须各自一把（见 `backend/tasks/registry._LOCK_SUFFIX`）。
os.environ.setdefault(
    "DMK_LOCK_SUFFIX",
    f"-{os.environ['PYTEST_XDIST_WORKER']}" if os.environ.get("PYTEST_XDIST_WORKER") else "",
)

# G-12/T34（域G）：测试上传隔离到临时目录—— uploads 与 dev 库同源共写
# （pytest 与 dev 后端共库，TRUNCATE 清业务表；上传文件此前 311MB/4136 个
# 孤儿文件永久残留）。须在首次 import backend 前设置环境变量。
# 2026-12-08 审计 P3-4：原来用 `setdefault`——外部 shell 已设 `UPLOADS_DIR`（例如从 dev
# 环境导出）时测试会**写进真实上传目录**。测试环境必须强制覆盖，不接受继承。
os.environ["UPLOADS_DIR"] = tempfile.mkdtemp(prefix="dmk-test-uploads-")

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from backend.database import SessionLocal, engine
from backend.domain.admin.service import invalidate_config_cache
from backend.main import app

ADMIN_TABLES = [
    # 批 279（2026-12-10）：筛选视图是"按账号 + 页面 + 名称"唯一的表——不清会跨用例/跨轮次串台
    # （实测：首轮 full 留下"本周上架"，下一轮同名创建直接 409）
    "admin_saved_views",
    # B-10（2026-12-05）：运营位表——不清会跨用例串台（"未配置→回落"的用例读到上个用例配的书）
    "operation_slots",
    "admin_notifications",
    "notifications",
    "task_run_logs",
    "dead_letters",
    # 媒体体检（2026-09-23）：盘点报告与回收站条目——每测试清空，否则"最新一份报告"
    # 会跨测试串台（下个用例的盘点断言读到上个用例的行）
    "media_trash_entries",
    "media_censuses",
    # 批 281（七维质检 P1-9③）：批量媒体导入任务——原清单漏登记，dev 测试库残留 5/2/12 行；
    # 漏清的后果是"任务进行中/最近一次导入"类断言读到上一轮的行。
    "book_media_import_jobs",
    # 短信验证码（2026-10-08 登录接线）：同号 60 秒发送间隔是**按库里的最新一条**判的，
    # 不清就会跨测试互相限流（实测：连跑两轮，第二轮全红）
    "sms_codes",
    "observation_reports",
    # FEAT-006 / B4-3（2026-11-29）：同意留痕表不清会跨用例串台（"从未同意过"的用例
    # 读到上个用例的 withdraw 行 —— 与 P2 #28 漏清对账表同族）
    "consent_records",
    "transfer_requests",
    "withdrawal_requests",
    "refund_requests",
    # P2 #28（2026-10-16，第三轮大审查）：对账表原先漏清——LEDGER 的"第四十九批·清理补对账表"
    # 与代码不符（grep 该表名 = 0）。漏清的后果：对账类用例读到上个用例残留的账单行。
    "payment_reconciliations",
    "activity_enrollments",
    "activity_visitor_enrollments",
    "activities",
    "activity_series",
    "vocabularies",
    "favorites",
    "circle_likes",
    "circle_posts",
    "circle_rank_snapshots",
    # dictionary_words 不清（2026-08-29 用户裁定；2026-09-02 更新：开发期词库
    # 已裁至 100 行+seed 演示词 ≈309 行，全量 335 万备份在
    # ~/dmkwords-backups/dictionary_words-full-20260902.sql.gz，上线再导回；
    # gate 禁全表读写词库——超时根因）；seed_dictionary 幂等补演示词，lookup 测试自洽
    "checkin_streak_awards",
    "milestone_awards",
    "child_growth_states",
    "point_ledgers",
    "words_ledgers",
    "quiz_attempts",
    "quiz_questions",
    "book_copies",
    "books",
    "reservations",
    "checkins",
    "reading_progress",
    # 批 325：播放诊断轨迹（跨用例残留会让按会话断言读到上一轮事件）
    "playback_traces",
    "borrow_records",
    "deposit_ledgers",
    "deposits",
    "orders",
    "children",
    "parents",
    "audit_logs",
    "system_configs",
    "admin_users",
    # FEAT-091 服务器指标：每测试清空，避免历史曲线/今日汇总跨用例串台
    "system_metrics",
]


def _force_books_on_shelf() -> None:
    """把当前库里**有音频**的书目置为上架态（仅测试环境；见 clean_db 注释）。

    批 305（2026-12-22 甲方）：上架音频成为不可绕过硬门槛——兜底 SQL 不得把无音频书
    置为上架，保持与业务口径一致。
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE books SET status = 1 "
                "WHERE is_deleted = 0 AND audio_path IS NOT NULL AND audio_path <> ''"
            )
        )


@pytest.fixture(autouse=True)
def books_on_shelf_by_default():
    """**已退役的宽松夹具**（R-30，2026-12-09）：测试默认走生产语义——新建书 = 下架。

    历史（2026-10-12）：P6「下架禁借」落地后，存量用例都是"建完立刻借"，于是本夹具包住
    `BookService.create_book` 把新书强制上架。它让 44 条用例建立在假前提上（2026-12-08
    审计 P2-06）：真实回归"新书默认下架"在测试里永远测不出来。

    现在：需要上架的用例**显式**调 `tests.unit.helpers.force_book_on`（幂等）；
    需要测下架的用例自行 toggle。本夹具保留空壳只为兼容按名请求（autouse 不变）。
    """
    yield


@pytest.fixture(scope="session", autouse=True)
def _test_database_ready():
    """B5-2：整个会话开始前把专用测试库建好并迁到 head（幂等，每进程一次）。

    为什么用 alembic 而不是 `create_all`：与 CI 同口径——表结构必须由**迁移**产出，
    否则"迁移漏了某个列"这类问题在测试里永远发现不了。
    """
    from tests.db_env import ensure_database

    assert ensure_database() == os.environ["DB_NAME"]


# ---------------- 增量重置（2026-12-03）：只清"上个用例真正写过的表" ----------------
# 为什么：TRUNCATE 50 张表实测 2.1–6.7 秒/条，是门禁 34 分钟的大头；DELETE+AUTO_INCREMENT
# 重置一张空表约 1 秒/50 张，只清脏表约 0.1–0.2 秒/条。隔离语义不变：每个用例开始前，
# 上一个用例写过的表全部清空并重置自增——只是不再清"没人动过的表"。
# 兜底（宁多勿漏）：首个用例、每 FULL_RESET_EVERY 个用例、或测试自己执行 TRUNCATE/ALTER/DROP
# 时退回全量重置；`GATE_FULL_RESET=1` 可强制全量（排查跨用例串台时用）。
_DIRTY_TABLES: set[str] = set()
_RESET_ALL_NEXT = True
_SINCE_FULL_RESET = 0
_TRACKING_PAUSED = False
FULL_RESET_EVERY = 200
FULL_RESET = os.environ.get("GATE_FULL_RESET") == "1"

_WRITE_SQL = re.compile(
    r"^\s*(?:INSERT|REPLACE)\s+(?:IGNORE\s+)?INTO\s+`?(\w+)`?"
    r"|^\s*UPDATE\s+`?(\w+)`?"
    r"|^\s*DELETE\s+FROM\s+`?(\w+)`?",
    re.IGNORECASE,
)


@event.listens_for(engine, "before_cursor_execute")
def _track_writes(conn, cursor, statement, parameters, context, executemany):
    """记录本次用例写过的表（ORM 与裸 SQL 都经过这里）。"""
    global _RESET_ALL_NEXT
    if _TRACKING_PAUSED:
        return
    head = statement.lstrip().upper()
    if head.startswith(("TRUNCATE", "ALTER TABLE", "DROP TABLE")):
        _RESET_ALL_NEXT = True
        return
    match = _WRITE_SQL.match(statement)
    if match:
        _DIRTY_TABLES.add(next(g for g in match.groups() if g))


def _reset_tables(tables: set[str]) -> None:
    """清空给定表并重置自增（空表 DELETE+ALTER 比 TRUNCATE 快一个量级）。"""
    if not tables:
        return
    with engine.begin() as conn:
        # 2026-08-24 事故加固：dev.sh 后端与 pytest 共库时，后端连接持有表锁会让 DDL
        # 挂起无输出；短锁等待让问题显式报错（正确流程仍是跑测试前 dev.sh stop）。
        conn.execute(text("SET SESSION lock_wait_timeout = 10"))
        conn.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        for table in sorted(tables):
            conn.execute(text(f"DELETE FROM `{table}`"))
        for table in sorted(tables):
            conn.execute(text(f"ALTER TABLE `{table}` AUTO_INCREMENT=1"))
        conn.execute(text("SET FOREIGN_KEY_CHECKS=1"))


@pytest.fixture(autouse=True)
def clean_db(request):
    """每个测试独立数据：只清上一个用例写过的表 + 按需重播种子 + 清进程内缓存。

    `@pytest.mark.no_db` 的纯静态判据（读契约/文件/种子表）跳过整套重置。
    """
    if request.node.get_closest_marker("no_db"):
        yield
        return

    global _RESET_ALL_NEXT, _SINCE_FULL_RESET, _TRACKING_PAUSED

    # I-3/T8：RateLimiter 全局实例（内存）跨测试累积会误伤——每测试重置
    from backend.middleware.rate_limit import _limiter as _rate_limiter

    _rate_limiter._requests.clear()
    # FEAT-091：应用指标与监控缓存都是进程内状态，跨测试必须清空
    from backend.domain.admin.monitor_service import reset_caches
    from backend.metrics import app_metrics

    app_metrics.reset()
    reset_caches()
    # 第八轮审查 P1-3：支付异常留痕的分钟预算同样是进程内状态，跨测试累积会误伤
    from backend.domain.identity.payment_notify import reset_anomaly_budget

    reset_anomaly_budget()
    # 批 290D：预支付结果缓存按 order.id 建键（TTL 5s）；每例重置自增会让 id 复用，
    # 非即时网关用例写入的缓存会误命中下一个用例的 /pay → 200 但不结算。
    from backend.domain.identity.payment_service import reset_prepay_cache

    reset_prepay_cache()

    _SINCE_FULL_RESET += 1
    full_reset = FULL_RESET or _RESET_ALL_NEXT or _SINCE_FULL_RESET >= FULL_RESET_EVERY
    if full_reset:
        tables = set(ADMIN_TABLES)
        _RESET_ALL_NEXT = False
        _SINCE_FULL_RESET = 0
    else:
        # 只清"表清单内"的脏表；清单外的表原本也不清（保持既有隔离口径）
        tables = {t for t in _DIRTY_TABLES if t in ADMIN_TABLES}
    _DIRTY_TABLES.clear()

    from backend.seeds.seed_admin import seed as seed_admin
    from backend.seeds.seed_configs import seed as seed_configs
    from backend.seeds.seed_dictionary import seed as seed_dictionary

    _TRACKING_PAUSED = True
    try:
        _reset_tables(tables)
        if full_reset or "admin_users" in tables:
            seed_admin()
        if full_reset or "system_configs" in tables:
            seed_configs()
        if full_reset:
            seed_dictionary()
        invalidate_config_cache()
        # P2-40：社区横幅/仪表盘都是进程内 TTL 缓存，数据变了必须清
        from backend.domain.admin.service import invalidate_dashboard_cache
        from backend.domain.reading_circle.service import invalidate_banner_cache

        invalidate_dashboard_cache()
        invalidate_banner_cache()
        # 2026-10-12（P6）：测试里新建的书默认上架（建书发生在用例执行中，由
        # books_on_shelf_by_default 处理）；这里只兜底种子/历史行
        if full_reset or "books" in tables:
            _force_books_on_shelf()
    finally:
        _TRACKING_PAUSED = False
        _DIRTY_TABLES.clear()
    yield


@pytest.fixture
def db() -> Generator:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def session_pair() -> Generator:
    """P1 并发测试基建：双独立 session（各起事务）。

    用法：session A 手动锁定主体行（with_for_update 不提交）模拟先到者，
    session B 走被测 service —— B 应阻塞后读到 A 已提交的新状态并失败/跳过，
    而非快照覆盖写。注意 MySQL REPEATABLE READ：B 会话跨事务读 A 提交的数据
    需先 commit/expire_all 刷新快照（先例注释 test_wm13_admin_notify.py）。
    """
    s1 = SessionLocal()
    s2 = SessionLocal()
    try:
        yield s1, s2
    finally:
        s1.rollback()
        s2.rollback()
        s1.close()
        s2.close()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def admin_headers(client: TestClient) -> dict:
    resp = client.post(
        "/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


@pytest.fixture
def staff_headers(client: TestClient) -> dict:
    resp = client.post(
        "/api/admin/login", json={"username": "staff01", "password": "dmkwords-dev-only"}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}
