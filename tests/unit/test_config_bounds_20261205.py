# tests/unit/test_config_bounds_20261205.py — B-02：业务配置值域（P0 段唯一欠项）
"""外部审查 B-02：60 项业务配置此前**只做类型转换**——`borrow_limit=0`（全馆不能借书）、
`deposit_amount=-5`、`quiz_pass_percent=1000` 都能存进库并**立即生效**。

本文件钉住六类判据：
1. **不变式**：每个数值种子都有值域、默认值落在值域内、无边界的孤键不存在、bool/string 不设边界；
2. 接口层：下界/上界越界都是 422（文案含范围），边界值本身合法（闭区间）；
3. 类型隔离：bool 只认 true/false，string 不受数值值域影响；
4. **恢复默认**：写 `config.reset` 审计（含 old/new），已是默认值 422，未知键 404，staff 403；
5. 种子回填：已存在行只在边界为空时回填，**不覆盖运营期改过的值**；
6. 接口下发 `min_value/max_value/dangerous`——前端不另写一份常量。
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.common.config_bounds import CONFIG_BOUNDS, DANGEROUS_CONFIG_KEYS
from backend.database import get_session
from backend.domain.admin.models import AuditLog, SystemConfig
from backend.seeds.seed_configs import CONFIG_SEEDS

NUMERIC_TYPES = {"int", "float"}


def _find(client: TestClient, h: dict, key: str) -> dict:
    rows = client.get("/api/admin/configs", headers=h).json()
    return next(c for c in rows if c["config_key"] == key)


def _put(client: TestClient, h: dict, key: str, value: str, reason: str = "B-02 用例"):
    return client.put(
        f"/api/admin/configs/{key}", json={"value": value, "reason": reason}, headers=h
    )


def _restore(client: TestClient, h: dict, key: str, value: str) -> None:
    """用例结束必须还原业务值（配置是业务数据，不是测试夹具）。"""
    client.put(
        f"/api/admin/configs/{key}",
        json={"value": value, "reason": "B-02 用例复原"},
        headers=h,
    )


# ---------- 1. 不变式：值域表与种子表必须互相覆盖 ----------


def test_every_numeric_seed_has_bounds_and_default_within_range():
    """数值种子必须有边界、默认值在边界内；值域表不许有种子之外的孤键。"""
    seeds = {key: (value, vtype) for key, value, vtype, *_ in CONFIG_SEEDS}
    numeric = {k for k, (_, t) in seeds.items() if t in NUMERIC_TYPES}

    assert numeric == set(CONFIG_BOUNDS), (
        f"值域表与数值种子不一致：缺 {numeric - set(CONFIG_BOUNDS)}，"
        f"多 {set(CONFIG_BOUNDS) - numeric}"
    )

    for key in sorted(numeric):
        low, high = CONFIG_BOUNDS[key]
        assert low is not None and high is not None, f"{key} 必须两侧都有边界（当前 {low}/{high}）"
        assert low <= high, f"{key} 边界写反：{low} > {high}"
        default = float(seeds[key][0])
        assert low <= default <= high, f"{key} 默认值 {default} 不在值域 {low}–{high} 内"

    # bool / string 不设边界（不设边界 ≠ 无校验：类型校验仍在）
    non_numeric = {k for k, (_, t) in seeds.items() if t not in NUMERIC_TYPES}
    assert not (non_numeric & set(CONFIG_BOUNDS))


def test_dangerous_keys_are_real_configs():
    assert DANGEROUS_CONFIG_KEYS, "危险键集合不许为空（否则二次确认形同虚设）"
    seed_keys = {row[0] for row in CONFIG_SEEDS}
    assert DANGEROUS_CONFIG_KEYS <= seed_keys, DANGEROUS_CONFIG_KEYS - seed_keys


# ---------- 2. 接口下发值域与危险标记 ----------


def test_list_exposes_bounds_and_dangerous_flag(client: TestClient, admin_headers: dict):
    borrow = _find(client, admin_headers, "borrow_limit")
    assert borrow["min_value"] == 1
    assert borrow["max_value"] == 100
    assert borrow["dangerous"] is True

    # 非危险数值键：有边界但不危险
    renew_limit = _find(client, admin_headers, "renew_limit")
    assert renew_limit["dangerous"] is False
    assert renew_limit["min_value"] == 0

    # bool / string：无边界
    toggle = _find(client, admin_headers, "allow_unpaid_offline_borrow")
    assert toggle["min_value"] is None and toggle["max_value"] is None
    assert toggle["dangerous"] is True  # 安全开关：改动要确认
    nodes = _find(client, admin_headers, "milestone_nodes")
    assert nodes["min_value"] is None and nodes["value_type"] == "string"


# ---------- 3. 越界拦截（闭区间） ----------


def test_below_min_is_422_and_value_unchanged(client: TestClient, admin_headers: dict):
    before = _find(client, admin_headers, "borrow_limit")["config_value"]
    r = _put(client, admin_headers, "borrow_limit", "0")
    assert r.status_code == 422, r.text
    assert "允许范围 1–100" in r.text
    assert _find(client, admin_headers, "borrow_limit")["config_value"] == before

    assert _put(client, admin_headers, "deposit_amount", "-5").status_code == 422


def test_above_max_is_422(client: TestClient, admin_headers: dict):
    r = _put(client, admin_headers, "borrow_limit", "101")
    assert r.status_code == 422, r.text
    assert "允许范围 1–100" in r.text

    assert _put(client, admin_headers, "quiz_pass_percent", "101").status_code == 422
    assert _put(client, admin_headers, "sms_daily_limit_unregistered", "0").status_code == 422


def test_boundary_values_are_accepted(client: TestClient, admin_headers: dict):
    """闭区间：1 与 100 都必须能存（否则"范围 1–100"是假的）。"""
    try:
        assert _put(client, admin_headers, "borrow_limit", "1").status_code == 200
        assert _find(client, admin_headers, "borrow_limit")["config_value"] == "1"
        assert _put(client, admin_headers, "borrow_limit", "100").status_code == 200
        assert _find(client, admin_headers, "borrow_limit")["config_value"] == "100"
    finally:
        _restore(client, admin_headers, "borrow_limit", "30")


def test_float_bounds(client: TestClient, admin_headers: dict):
    try:
        assert _put(client, admin_headers, "ar_warning_range", "-0.1").status_code == 422
        assert _put(client, admin_headers, "ar_warning_range", "5.1").status_code == 422
        assert _put(client, admin_headers, "ar_warning_range", "0").status_code == 200
        assert _put(client, admin_headers, "ar_warning_range", "5").status_code == 200
    finally:
        _restore(client, admin_headers, "ar_warning_range", "0.5")


def test_non_numeric_types_are_not_bounded(client: TestClient, admin_headers: dict):
    """bool / string 不因值域表而受限（它们走各自的类型校验）。"""
    try:
        assert _put(client, admin_headers, "book_onboarding_check", "false").status_code == 200
        assert _put(client, admin_headers, "milestone_nodes", "1000,2000,3000").status_code == 200
    finally:
        _restore(client, admin_headers, "book_onboarding_check", "true")
        _restore(
            client,
            admin_headers,
            "milestone_nodes",
            "100000,500000,1000000,5000000,10000000,50000000",
        )
    # 类型错误仍然是 422（值域没有把类型校验顶掉）
    assert _put(client, admin_headers, "book_onboarding_check", "maybe").status_code == 422


# ---------- 4. 恢复默认值 ----------


def test_reset_restores_default_and_audits(client: TestClient, admin_headers: dict):
    try:
        assert _put(client, admin_headers, "borrow_limit", "20").status_code == 200
        r = client.post("/api/admin/configs/borrow_limit/reset", headers=admin_headers)
        assert r.status_code == 200, r.text
        assert r.json()["config_value"] == "30"
        assert _find(client, admin_headers, "borrow_limit")["config_value"] == "30"

        logs = client.get(
            "/api/admin/audit-logs",
            params={"action": "config.reset"},
            headers=admin_headers,
        ).json()
        assert logs["total"] >= 1
        detail = json.loads(logs["items"][0]["detail"])
        assert detail["old"] == "20" and detail["new"] == "30"
        assert logs["items"][0]["target_id"] == "borrow_limit"
        assert logs["items"][0]["reason"] == "恢复默认值"
    finally:
        _restore(client, admin_headers, "borrow_limit", "30")


def test_reset_when_already_default_is_422(client: TestClient, admin_headers: dict):
    r = client.post("/api/admin/configs/borrow_limit/reset", headers=admin_headers)
    assert r.status_code == 422, r.text
    assert "已是默认值" in r.text


def test_reset_unknown_key_is_404(client: TestClient, admin_headers: dict):
    r = client.post("/api/admin/configs/no_such_key/reset", headers=admin_headers)
    assert r.status_code == 404


def test_staff_cannot_reset(client: TestClient, staff_headers: dict):
    r = client.post("/api/admin/configs/borrow_limit/reset", headers=staff_headers)
    assert r.status_code == 403


def test_reset_refuses_out_of_range_default(client: TestClient, admin_headers: dict):
    """历史行的默认值若越界，恢复默认必须 422——否则"恢复默认"本身成了破坏动作。"""
    with get_session() as db:
        row = db.query(SystemConfig).filter(SystemConfig.config_key == "borrow_limit").first()
        original_default = row.default_value
        row.default_value = "0"
        db.commit()
    try:
        r = client.post("/api/admin/configs/borrow_limit/reset", headers=admin_headers)
        assert r.status_code == 422, r.text
        assert "允许范围 1–100" in r.text
    finally:
        with get_session() as db:
            row = db.query(SystemConfig).filter(SystemConfig.config_key == "borrow_limit").first()
            row.default_value = original_default
            db.commit()


# ---------- 5. 种子回填 ----------


def test_seed_backfills_bounds_without_touching_value(client: TestClient, admin_headers: dict):
    """部署迁移之外的兜底：已有行边界为空时由 seed 回填；运营改过的值不许被覆盖。"""
    from backend.seeds.seed_configs import seed

    with get_session() as db:
        row = db.query(SystemConfig).filter(SystemConfig.config_key == "borrow_limit").first()
        row.min_value = None
        row.max_value = None
        row.config_value = "55"
        db.commit()
    try:
        seed()
        with get_session() as db:
            row = db.query(SystemConfig).filter(SystemConfig.config_key == "borrow_limit").first()
            assert row.min_value == "1" and row.max_value == "100"
            assert row.config_value == "55", "种子回填不许覆盖运营期改过的业务值"
    finally:
        with get_session() as db:
            row = db.query(SystemConfig).filter(SystemConfig.config_key == "borrow_limit").first()
            row.config_value = "30"
            row.min_value = "1"
            row.max_value = "100"
            db.commit()


def test_out_of_range_update_leaves_no_audit_row(client: TestClient, admin_headers: dict):
    """被拦下的修改不许留"已变更"的审计假象（审计只在真正写入时产生）。"""
    with get_session() as db:
        before = db.query(AuditLog).filter(AuditLog.action == AuditLog.ACTION_CONFIG_UPDATE).count()
    assert _put(client, admin_headers, "borrow_limit", "0").status_code == 422
    with get_session() as db:
        after = db.query(AuditLog).filter(AuditLog.action == AuditLog.ACTION_CONFIG_UPDATE).count()
    assert after == before
