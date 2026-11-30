# tests/db_env.py — 测试/BDD 的**专用数据库隔离**（B5-2，2026-11-27；R12 族断言 2026-11-30）
"""为什么必须隔离：pytest / behave 的每个用例、每个场景都 `TRUNCATE` 业务表——
原先它们跑在**开发库 `dmkwords`** 上（与 `dev.sh` 后端同库），后果有三：
  ① 跑测试必须先 `dev.sh stop`，否则后端持表锁 → TRUNCATE 挂起/超时，表现为**一片假红**
     （2026-11-27 实测：门禁尾部自动重启 dev 后紧接着再跑门禁，单测步骤冒出 20+ 个 F）；
  ② 一个手滑的 `DB_NAME=dmkwords`（甚至生产库）就会把真实数据清空；
  ③ 无法并行（两个 pytest worker 互相清表）。

分工：
  · 库名由调用方在 **import backend 之前**调用 `resolve_db_name(runner)` 定好
    （`tests/unit/conftest.py` → pytest 族；`features/environment.py` → behave 族）。
    写成 `os.environ["DB_NAME"] = resolve_db_name(...)` 语句是刻意的：ruff 的 E402
    只对这类"必须早于 import 的变量设置"开白名单，对 `if` 块不开。
  · 本模块负责**运行器 × 库族断言 + host/user 白名单 + 建库 + 迁移**
    （`ensure_database()`，每进程跑一次）。

R12（2026-11-30，专家复审）补的两个机制缺口：
  ① **behave 在 CI 继承 `DB_NAME=dmkwords_ci`**（`ci.yml` 的 job 级 env）——"behave →
     dmkwords_bdd"只在本地成立；CI 里 behave 会直接吃 pytest 的 ci 库（语义混族，
     两种运行器的清表/种子在同一库上互相干扰）。现在 CI 下**由脚本派生**：
     pytest → `dmkwords_ci`，behave → `dmkwords_ci_bdd`，**不继承外部 DB_NAME**。
  ② **host / user 无约束**——指向远程 MySQL 或换个账号照样能跑，等于把白名单架空了。
     现在默认只允许本机 host（`127.0.0.1` / `localhost`）+ `root`；
     远程须 `DMK_ALLOW_REMOTE_DB=1`（放行时打印告警），非 root 须 `DMK_ALLOW_DB_USER=<name>`
     （逗号分隔可登记多个）显式登记，否则拒跑。

族断言矩阵（运行器 × 库族 → 允许/拒绝）：

    ==========  ===============  ===========================  ======
    运行器       环境             库名口径                     结果
    ==========  ===============  ===========================  ======
    pytest      本地             dmkwords_test[_gwN]          允许
    pytest      本地             dmkwords_bdd / dmkwords_ci*  拒绝（跨族）
    behave      本地             dmkwords_bdd[_gwN]           允许
    behave      本地             dmkwords_ci（无 CI 标记）    拒绝（跨族）
    pytest      CI               dmkwords_ci[_gwN]            允许
    pytest      CI               dmkwords_ci_bdd              拒绝（跨族）
    behave      CI               dmkwords_ci_bdd[_gwN]        允许（脚本派生）
    任何         任何             白名单外库名                   拒绝
    ==========  ===============  ===========================  ======
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Mapping, MutableMapping
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: 运行器标识（与调用方 `resolve_db_name("pytest" / "behave")` 的字符串一致）。
RUNNER_PYTEST = "pytest"
RUNNER_BEHAVE = "behave"

#: 库族标识。`ci_bdd` 必须**先于** `ci` 判定（`dmkwords_ci_bdd` 也以 `dmkwords_ci` 开头）。
FAMILY_TEST = "test"
FAMILY_BDD = "bdd"
FAMILY_CI = "ci"
FAMILY_CI_BDD = "ci_bdd"

#: 每族的合法库名（族前缀 + 可选 xdist worker 后缀 `_gwN`）。
#: 比"以 X 开头"更严：族断言同时受 `ALLOWED_DB` 兜底（不许出现白名单外的新形态）。
_FAMILY_DB = {
    FAMILY_TEST: re.compile(r"^dmkwords_test(_gw\d+)?$"),
    FAMILY_BDD: re.compile(r"^dmkwords_bdd(_gw\d+)?$"),
    FAMILY_CI: re.compile(r"^dmkwords_ci(_gw\d+)?$"),
    FAMILY_CI_BDD: re.compile(r"^dmkwords_ci_bdd(_gw\d+)?$"),
}

_FAMILY_LABEL = {
    FAMILY_TEST: "dmkwords_test（本地 pytest）",
    FAMILY_BDD: "dmkwords_bdd（本地 behave）",
    FAMILY_CI: "dmkwords_ci（CI pytest）",
    FAMILY_CI_BDD: "dmkwords_ci_bdd（CI behave）",
}

#: 判定顺序：长前缀在前（`dmkwords_ci_bdd` 不能落到 `dmkwords_ci`）。
_FAMILY_ORDER = (FAMILY_CI_BDD, FAMILY_CI, FAMILY_BDD, FAMILY_TEST)

#: 各族派生默认库名（与 `_FAMILY_DB` 的正则一一对应）。
FAMILY_TEST_DB = "dmkwords_test"
FAMILY_BDD_DB = "dmkwords_bdd"
FAMILY_CI_DB = "dmkwords_ci"
FAMILY_CI_BDD_DB = "dmkwords_ci_bdd"

#: 允许被清空的库名（**精确白名单**，不做模糊匹配）：
#: 本地 pytest `dmkwords_test[_gwN]`；本地 BDD `dmkwords_bdd`；
#: CI pytest `dmkwords_ci[_gwN]`；CI BDD `dmkwords_ci_bdd`。
#: R12：原白名单没有 `dmkwords_ci_bdd`，但 CI 下 behave 必须派生到独立库——只新增
#: 这一个由族断言严格绑定的形态，原有条目一条未放宽（仍不允许任意前缀/后缀）。
ALLOWED_DB = re.compile(r"^(dmkwords_test|dmkwords_bdd|dmkwords_ci|dmkwords_ci_bdd)(_gw\d+)?$")

#: 唯一允许的数据库主机（默认）。远程/容器别名必须显式开 `DMK_ALLOW_REMOTE_DB=1`。
LOCAL_DB_HOSTS = frozenset({"127.0.0.1", "localhost"})

#: 唯一允许的数据库账号（默认）。其它账号必须用 `DMK_ALLOW_DB_USER` 显式登记。
DEFAULT_DB_USER = "root"

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})

_ensured: set[str] = set()


def _env(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def _env_flag(name: str, environ: Mapping[str, str] | None = None) -> bool:
    return (_env(environ).get(name) or "").strip().lower() in _TRUE_VALUES


def detect_ci(environ: Mapping[str, str] | None = None) -> bool:
    """是否处于 CI：`CI` / `GITHUB_ACTIONS` 任一为真，或 `resolve_db_name` 留的 `DMK_DB_CI`。

    `DMK_DB_CI` 是脚本在 import 期派生的标记，保证 `ensure_database()`（稍后被
    pytest fixture 调用）与 import 期判定**同一口径**，不受中途 env 变化影响。
    """
    env = _env(environ)
    return _env_flag("CI", env) or _env_flag("GITHUB_ACTIONS", env) or _env_flag("DMK_DB_CI", env)


def detect_runner(environ: Mapping[str, str] | None = None) -> str:
    """判定当前测试运行器：显式标记 → `PYTEST_CURRENT_TEST` → 已加载模块。"""
    env = _env(environ)
    explicit = (env.get("DMK_DB_RUNNER") or "").strip().lower()
    if explicit in (RUNNER_PYTEST, RUNNER_BEHAVE):
        return explicit
    if env.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        return RUNNER_PYTEST
    if "behave" in sys.modules:
        return RUNNER_BEHAVE
    raise RuntimeError(
        "无法判定当前测试运行器（pytest / behave）：请经 conftest / features/environment.py 启动，"
        "或显式设 DMK_DB_RUNNER=pytest|behave。"
    )


def db_family(name: str) -> str | None:
    """库名 → 族（`test` / `bdd` / `ci` / `ci_bdd`）；白名单外返回 None。"""
    for family in _FAMILY_ORDER:
        if _FAMILY_DB[family].match(name):
            return family
    return None


def expected_family(runner: str, *, ci: bool) -> str:
    """运行器 × 环境 → 唯一合法库族。"""
    if runner == RUNNER_PYTEST:
        return FAMILY_CI if ci else FAMILY_TEST
    if runner == RUNNER_BEHAVE:
        return FAMILY_CI_BDD if ci else FAMILY_BDD
    raise RuntimeError(f"未知测试运行器 {runner!r}：只认 {RUNNER_PYTEST} / {RUNNER_BEHAVE}。")


def assert_db_family(
    name: str,
    runner: str,
    *,
    ci: bool | None = None,
    environ: Mapping[str, str] | None = None,
) -> None:
    """库名必须落在**运行器对应的族**里，否则拒跑。

    先过 `ALLOWED_DB`（白名单一条不放宽），再比对族——跨族直接抛 `RuntimeError`，
    消息写明"你正在用 X 族库跑 Y 运行器"，避免"测试能跑但清错库"。
    """
    is_ci = detect_ci(environ) if ci is None else ci
    family = db_family(name)
    if family is None or not ALLOWED_DB.match(name):
        raise RuntimeError(
            f"拒绝在数据库 {name!r} 上跑测试：pytest/behave 会 TRUNCATE 业务表。\n"
            "允许的库名只限 dmkwords_test / dmkwords_bdd / dmkwords_ci / dmkwords_ci_bdd"
            "（xdist 可带 _gwN 后缀）。\n"
            "要换库请先把 DB_NAME 改成上述形态（或清空 DB_NAME 让它自动取默认测试库）。"
        )
    want = expected_family(runner, ci=is_ci)
    if family != want:
        raise RuntimeError(
            f"拒跑：你正在用 {_FAMILY_LABEL[family]} 族库跑 {runner} 运行器"
            f"（DB_NAME={name!r}）。\n"
            f"{runner} 在当前环境（{'CI' if is_ci else '本地'}）只允许 "
            f"{_FAMILY_LABEL[want]} 族。\n"
            "对应关系：本地 pytest→dmkwords_test、本地 behave→dmkwords_bdd、"
            "CI pytest→dmkwords_ci、CI behave→dmkwords_ci_bdd（xdist 可带 _gwN 后缀）。\n"
            "修法：把 DB_NAME 换成上面匹配的那一个，或直接 unset DB_NAME 让脚本自动派生。"
        )


def assert_db_host(host: str, *, environ: Mapping[str, str] | None = None) -> None:
    """host 白名单：默认只允许本机；远程须 `DMK_ALLOW_REMOTE_DB=1`（放行时告警）。"""
    if (host or "").strip().lower() in LOCAL_DB_HOSTS:
        return
    if not _env_flag("DMK_ALLOW_REMOTE_DB", environ):
        raise RuntimeError(
            f"拒绝连接数据库 host={host!r}：测试会 TRUNCATE 业务表，默认只允许本机 "
            f"{' / '.join(sorted(LOCAL_DB_HOSTS))}。\n"
            "确实要指向远程/容器别名库，请显式设 DMK_ALLOW_REMOTE_DB=1（放行时会打印告警）。"
        )
    print(
        f"[db_env] 警告：已放行远程数据库 host={host!r}（DMK_ALLOW_REMOTE_DB=1）——"
        "本进程会 TRUNCATE 该库业务表，请确认它不是共享/生产库。",
        file=sys.stderr,
    )


def assert_db_user(user: str, *, environ: Mapping[str, str] | None = None) -> None:
    """user 白名单：默认只允许 `root`；其它须 `DMK_ALLOW_DB_USER=<name>`（逗号分隔）登记。"""
    name = (user or "").strip()
    if name == DEFAULT_DB_USER:
        return
    allowed = {
        part.strip()
        for part in (_env(environ).get("DMK_ALLOW_DB_USER") or "").split(",")
        if part.strip()
    }
    if name in allowed:
        return
    raise RuntimeError(
        f"拒绝以数据库账号 user={user!r} 跑测试：默认只允许 {DEFAULT_DB_USER}。\n"
        f"要换账号须显式登记：DMK_ALLOW_DB_USER={name}（多个用逗号分隔）。"
    )


def assert_db_target(host: str, user: str, *, environ: Mapping[str, str] | None = None) -> None:
    """host + user 双白名单（`ensure_database()` 建库前调用）。"""
    assert_db_host(host, environ=environ)
    assert_db_user(user, environ=environ)


def resolve_db_name(runner: str, environ: MutableMapping[str, str] | None = None) -> str:
    """按运行器 × 环境派生库名，写回 `environ["DB_NAME"]` 并返回它（import 期调用一次）。

    - 本地 pytest：`DB_NAME` 若已给就按 pytest 族校验（`dmkwords_test_gw7` 这类显式指定
      必须保留），否则 `dmkwords_test`；
    - 本地 behave：`DB_NAME` 已给则校验，否则 `dmkwords_bdd`；
    - CI（`CI=true` / `GITHUB_ACTIONS=true`）：**不继承外部 DB_NAME**——pytest 固定
      `dmkwords_ci`，behave 固定 `dmkwords_ci_bdd`（否则就是 R12 指出的"behave 直接吃
      ci 库"）。
    - xdist：pytest 下若 `PYTEST_XDIST_WORKER` 存在且库名还没带该 worker 后缀，就在这里
      补 `_gwN`（原逻辑散落在 conftest，2026-11-27 CI 实测：4 个 worker 共用一库 → 并发
      插 admin 1062；worker 后缀逻辑必须与族断言同处一地，避免两处漂移）。
    """
    env: MutableMapping[str, str] = os.environ if environ is None else environ
    is_ci = detect_ci(env)
    external = (env.get("DB_NAME") or "").strip()
    if runner == RUNNER_PYTEST:
        name = FAMILY_CI_DB if is_ci else (external or FAMILY_TEST_DB)
    elif runner == RUNNER_BEHAVE:
        name = FAMILY_CI_BDD_DB if is_ci else (external or FAMILY_BDD_DB)
    else:
        raise RuntimeError(f"未知测试运行器 {runner!r}：只认 {RUNNER_PYTEST} / {RUNNER_BEHAVE}。")

    worker = (env.get("PYTEST_XDIST_WORKER") or "").strip()
    if (
        runner == RUNNER_PYTEST
        and worker
        and not (name.endswith("-" + worker) or name.endswith("_" + worker))
    ):
        name = f"{name}_{worker}"

    assert_db_family(name, runner, ci=is_ci, environ=env)
    env["DB_NAME"] = name
    env["DMK_DB_RUNNER"] = runner
    env["DMK_DB_CI"] = "1" if is_ci else "0"
    return name


def _server_url() -> str:
    """不带库名的连接串（用于 CREATE DATABASE）。"""
    from backend.config import get_settings

    s = get_settings()
    return f"mysql+pymysql://{s.DB_USER}:{s.DB_PASSWORD}@{s.DB_HOST}:{s.DB_PORT}/?charset=utf8mb4"


def ensure_database() -> str:
    """校验运行器族 + 库名 + host/user → 建库（IF NOT EXISTS）→ `alembic upgrade head`。

    **先校验再动手**：库名不在白名单/不在当前运行器族里就直接抛错——宁可测试跑不起来，
    也不许把开发库/生产库的表清空（本模块唯一的权限就是"能建空库、能迁空库"）。
    """
    from sqlalchemy import create_engine, text

    from backend.config import get_settings

    settings = get_settings()
    name = settings.DB_NAME
    assert_db_family(name, detect_runner(), environ=os.environ)
    assert_db_target(settings.DB_HOST, settings.DB_USER, environ=os.environ)
    if name in _ensured:
        return name

    engine = create_engine(_server_url(), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            conn.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{name}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            )
    finally:
        engine.dispose()

    # 与 CI 同口径：表结构由**迁移**产出（不用 create_all）——否则"迁移漏列"在测试里永远发现不了
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(ROOT),
        env={**os.environ},
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"[db_env] 在 {name} 上跑 alembic upgrade head 失败：\n"
            f"stdout={proc.stdout[-2000:]}\nstderr={proc.stderr[-2000:]}"
        )
    _ensured.add(name)
    return name
