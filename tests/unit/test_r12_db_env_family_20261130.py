# tests/unit/test_r12_db_env_family_20261130.py — R12 测试库隔离的机制缺口
"""R12（2026-11-30，专家复审）：测试库隔离的两个**机制**缺口回归。

缺口（复核结论：均成立）：
  ① `ci.yml` 的 job 级 `DB_NAME=dmkwords_ci` 会被 behave 继承——"behave → dmkwords_bdd"
     只在本地成立；CI 里 behave 直接吃 pytest 的 ci 库（族语义混用，两种运行器的
     清表/种子落在同一个库上）。
  ② host / user 完全没有约束：`DB_HOST` 指向远程、`DB_USER` 换成别的账号，白名单一样放行
     ——等于"库名白名单"可以被一条 `DB_HOST=...` 绕过。

本文件全部是**纯函数 + 显式 environ 映射**（不读写 `os.environ`、不连库），
所以可以安全地模拟 CI / 远程 host / 非 root user，而不用真的造这些环境。
"""

import pytest

from tests.db_env import (
    FAMILY_BDD,
    FAMILY_CI,
    FAMILY_CI_BDD,
    FAMILY_TEST,
    RUNNER_BEHAVE,
    RUNNER_PYTEST,
    assert_db_family,
    assert_db_host,
    assert_db_target,
    assert_db_user,
    db_family,
    detect_ci,
    detect_runner,
    expected_family,
    resolve_db_name,
)

# ---------------------------------------------------------------- 族判定（纯分类）


def test_db_family_classifies_each_family():
    assert db_family("dmkwords_test") == FAMILY_TEST
    assert db_family("dmkwords_test_gw3") == FAMILY_TEST
    assert db_family("dmkwords_bdd") == FAMILY_BDD
    assert db_family("dmkwords_bdd_gw1") == FAMILY_BDD
    assert db_family("dmkwords_ci") == FAMILY_CI
    assert db_family("dmkwords_ci_gw0") == FAMILY_CI
    # ci_bdd 不能被 ci 前缀吞掉（顺序陷阱）
    assert db_family("dmkwords_ci_bdd") == FAMILY_CI_BDD
    assert db_family("dmkwords_ci_bdd_gw1") == FAMILY_CI_BDD


@pytest.mark.parametrize(
    "name",
    ["dmkwords", "dmkwords_prod", "dmkwords_testx", "dmkwords_test_gw", "dmkwords_bdd2"],
)
def test_db_family_rejects_unknown_names(name):
    assert db_family(name) is None


def test_expected_family_matrix():
    assert expected_family(RUNNER_PYTEST, ci=False) == FAMILY_TEST
    assert expected_family(RUNNER_BEHAVE, ci=False) == FAMILY_BDD
    assert expected_family(RUNNER_PYTEST, ci=True) == FAMILY_CI
    assert expected_family(RUNNER_BEHAVE, ci=True) == FAMILY_CI_BDD


def test_expected_family_rejects_unknown_runner():
    with pytest.raises(RuntimeError, match="未知测试运行器"):
        expected_family("nose", ci=False)


# ---------------------------------------------------------------- pytest 本地族


@pytest.mark.parametrize("name", ["dmkwords_test", "dmkwords_test_gw0", "dmkwords_test_gw3"])
def test_pytest_local_accepts_test_family(name):
    assert_db_family(name, RUNNER_PYTEST, ci=False, environ={})


@pytest.mark.parametrize(
    "name", ["dmkwords_bdd", "dmkwords_bdd_gw1", "dmkwords_ci", "dmkwords_ci_bdd"]
)
def test_pytest_local_rejects_other_families(name):
    with pytest.raises(RuntimeError, match="你正在用"):
        assert_db_family(name, RUNNER_PYTEST, ci=False, environ={})


# ---------------------------------------------------------------- behave 本地族


@pytest.mark.parametrize("name", ["dmkwords_bdd", "dmkwords_bdd_gw1"])
def test_behave_local_accepts_bdd_family(name):
    assert_db_family(name, RUNNER_BEHAVE, ci=False, environ={})


@pytest.mark.parametrize(
    "name", ["dmkwords_test", "dmkwords_test_gw2", "dmkwords_ci", "dmkwords_ci_bdd"]
)
def test_behave_local_rejects_other_families(name):
    with pytest.raises(RuntimeError, match="你正在用"):
        assert_db_family(name, RUNNER_BEHAVE, ci=False, environ={})


# ---------------------------------------------------------------- CI 族


@pytest.mark.parametrize("name", ["dmkwords_ci", "dmkwords_ci_gw0"])
def test_ci_pytest_accepts_ci_family(name):
    assert_db_family(name, RUNNER_PYTEST, ci=True, environ={"CI": "true"})


def test_ci_pytest_rejects_ci_bdd_family():
    """`dmkwords_ci_bdd` 以 `dmkwords_ci` 开头，但 pytest 不许吃 behave 的 CI 库。"""
    with pytest.raises(RuntimeError, match="你正在用"):
        assert_db_family("dmkwords_ci_bdd", RUNNER_PYTEST, ci=True, environ={"CI": "true"})


@pytest.mark.parametrize("name", ["dmkwords_ci_bdd", "dmkwords_ci_bdd_gw1"])
def test_ci_behave_accepts_ci_bdd_family(name):
    assert_db_family(name, RUNNER_BEHAVE, ci=True, environ={"GITHUB_ACTIONS": "true"})


def test_ci_behave_keeping_ci_db_is_rejected():
    """缺口①的直接回归：CI 里 behave 若仍指向 `dmkwords_ci` 必须拒跑。"""
    with pytest.raises(RuntimeError, match="你正在用"):
        assert_db_family("dmkwords_ci", RUNNER_BEHAVE, ci=True, environ={"CI": "true"})


# ---------------------------------------------------------------- 白名单不许丢


@pytest.mark.parametrize("name", ["dmkwords", "dmkwords_prod", "dmkwords_testx", "dmkwords_bdd2"])
@pytest.mark.parametrize("runner", [RUNNER_PYTEST, RUNNER_BEHAVE])
def test_whitelist_outside_names_still_rejected(name, runner):
    with pytest.raises(RuntimeError, match="拒绝在数据库"):
        assert_db_family(name, runner, ci=False, environ={})


# ---------------------------------------------------------------- 派生（resolve）


def test_resolve_local_defaults():
    env: dict[str, str] = {}
    assert resolve_db_name(RUNNER_PYTEST, env) == "dmkwords_test"
    assert env["DB_NAME"] == "dmkwords_test"
    assert env["DMK_DB_RUNNER"] == RUNNER_PYTEST
    assert env["DMK_DB_CI"] == "0"

    env = {}
    assert resolve_db_name(RUNNER_BEHAVE, env) == "dmkwords_bdd"
    assert env["DMK_DB_RUNNER"] == RUNNER_BEHAVE


def test_resolve_local_keeps_explicit_name():
    env = {"DB_NAME": "dmkwords_test_gw7"}
    assert resolve_db_name(RUNNER_PYTEST, env) == "dmkwords_test_gw7"
    env = {"DB_NAME": "dmkwords_bdd"}
    assert resolve_db_name(RUNNER_BEHAVE, env) == "dmkwords_bdd"


def test_resolve_local_rejects_cross_family_explicit_name():
    with pytest.raises(RuntimeError, match="你正在用"):
        resolve_db_name(RUNNER_BEHAVE, {"DB_NAME": "dmkwords_test"})
    with pytest.raises(RuntimeError, match="你正在用"):
        resolve_db_name(RUNNER_PYTEST, {"DB_NAME": "dmkwords_bdd"})


def test_resolve_ci_pytest_inherits_ci_name():
    """CI 里 pytest 继承 `DB_NAME=dmkwords_ci` 仍然合法（与旧行为一致）。"""
    env = {"CI": "true", "GITHUB_ACTIONS": "true", "DB_NAME": "dmkwords_ci"}
    assert resolve_db_name(RUNNER_PYTEST, env) == "dmkwords_ci"
    assert env["DMK_DB_CI"] == "1"
    assert_db_family("dmkwords_ci", RUNNER_PYTEST, environ=env)


def test_resolve_ci_behave_derives_ci_bdd_from_inherited_ci():
    """缺口①的修复点：CI 里 behave 继承 `dmkwords_ci` → 派生 `dmkwords_ci_bdd`。"""
    env = {"CI": "true", "GITHUB_ACTIONS": "true", "DB_NAME": "dmkwords_ci"}
    name = resolve_db_name(RUNNER_BEHAVE, env)
    assert name == "dmkwords_ci_bdd"
    assert db_family(name) == FAMILY_CI_BDD
    assert db_family(name) != FAMILY_CI
    assert env["DB_NAME"] == "dmkwords_ci_bdd"
    assert_db_family(name, RUNNER_BEHAVE, environ=env)


def test_resolve_ci_does_not_inherit_external_db_name():
    """CI 口径由脚本派生：外部给的 bdd/test 名也不影响 pytest 侧。"""
    env = {"GITHUB_ACTIONS": "true", "DB_NAME": "dmkwords_bdd"}
    assert resolve_db_name(RUNNER_PYTEST, env) == "dmkwords_ci"
    env = {"CI": "true", "DB_NAME": "dmkwords_ci_gw3"}
    assert resolve_db_name(RUNNER_BEHAVE, env) == "dmkwords_ci_bdd"


def test_resolve_applies_xdist_worker_suffix():
    env = {"PYTEST_XDIST_WORKER": "gw2"}
    assert resolve_db_name(RUNNER_PYTEST, env) == "dmkwords_test_gw2"
    env = {"CI": "true", "PYTEST_XDIST_WORKER": "gw2"}
    assert resolve_db_name(RUNNER_PYTEST, env) == "dmkwords_ci_gw2"
    # 已带后缀不重复追加（历史 1062 的坑：worker 共库）
    env = {"PYTEST_XDIST_WORKER": "gw2", "DB_NAME": "dmkwords_test_gw2"}
    assert resolve_db_name(RUNNER_PYTEST, env) == "dmkwords_test_gw2"


def test_resolve_rejects_unknown_runner():
    with pytest.raises(RuntimeError, match="未知测试运行器"):
        resolve_db_name("nose", {})


# ---------------------------------------------------------------- CI / 运行器探测


def test_detect_ci_flags():
    assert detect_ci({"CI": "true"}) is True
    assert detect_ci({"CI": "1"}) is True
    assert detect_ci({"GITHUB_ACTIONS": "true"}) is True
    assert detect_ci({}) is False
    assert detect_ci({"CI": "false"}) is False


def test_detect_ci_honours_resolver_marker():
    """`resolve_db_name` 留的 DMK_DB_CI 让后续 ensure_database 与 import 期同口径。"""
    assert detect_ci({"DMK_DB_CI": "1"}) is True
    assert detect_ci({"DMK_DB_CI": "0"}) is False


def test_detect_runner_explicit_marker_and_pytest_env():
    assert detect_runner({"DMK_DB_RUNNER": "behave"}) == RUNNER_BEHAVE
    assert detect_runner({"DMK_DB_RUNNER": "pytest"}) == RUNNER_PYTEST
    assert detect_runner({"PYTEST_CURRENT_TEST": "x.py::t (call)"}) == RUNNER_PYTEST


# ---------------------------------------------------------------- host 白名单


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "LOCALHOST"])
def test_local_hosts_allowed(host):
    assert_db_host(host, environ={})


def test_remote_host_rejected_without_switch():
    with pytest.raises(RuntimeError, match="拒绝连接数据库"):
        assert_db_host("10.0.0.5", environ={})
    with pytest.raises(RuntimeError, match="拒绝连接数据库"):
        assert_db_host("db.internal", environ={"DMK_ALLOW_REMOTE_DB": "0"})


def test_remote_host_allowed_with_switch_and_warns(capsys):
    assert_db_host("10.0.0.5", environ={"DMK_ALLOW_REMOTE_DB": "1"})
    err = capsys.readouterr().err
    assert "警告" in err
    assert "10.0.0.5" in err


# ---------------------------------------------------------------- user 白名单


def test_root_user_allowed():
    assert_db_user("root", environ={})


def test_non_root_user_rejected_without_registration():
    with pytest.raises(RuntimeError, match="DMK_ALLOW_DB_USER"):
        assert_db_user("dmk_test", environ={})


def test_non_root_user_allowed_when_registered():
    assert_db_user("dmk_test", environ={"DMK_ALLOW_DB_USER": "dmk_test"})
    assert_db_user("dmk_test", environ={"DMK_ALLOW_DB_USER": "other, dmk_test"})
    with pytest.raises(RuntimeError, match="DMK_ALLOW_DB_USER"):
        assert_db_user("dmk_test", environ={"DMK_ALLOW_DB_USER": "someone_else"})


# ---------------------------------------------------------------- 组合入口


def test_assert_db_target_composes_host_and_user():
    assert_db_target("127.0.0.1", "root", environ={})
    with pytest.raises(RuntimeError, match="拒绝连接数据库"):
        assert_db_target("10.0.0.5", "root", environ={})
    with pytest.raises(RuntimeError, match="DMK_ALLOW_DB_USER"):
        assert_db_target("127.0.0.1", "dmk_test", environ={})
    assert_db_target(
        "10.0.0.5",
        "dmk_test",
        environ={"DMK_ALLOW_REMOTE_DB": "1", "DMK_ALLOW_DB_USER": "dmk_test"},
    )
