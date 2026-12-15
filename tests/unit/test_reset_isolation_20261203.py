# tests/unit/test_reset_isolation_20261203.py — 增量清库的隔离语义自证
"""2026-12-03：`clean_db` 从"每用例 TRUNCATE 50 张表"改为"只清上一个用例写过的表"。
本文件用**跨用例的写入**证明隔离没有退化：A 写一行 → B 必须看不到。

`xdist_group` 把两条用例钉在同一个 worker（否则并行时分到不同进程，
测的就不是"同一个库里的前后两个用例"了）。
"""

import pytest

pytestmark = pytest.mark.xdist_group("reset_isolation_probe")

PROBE_KEY = "probe_reset_isolation_20261203"


def test_a_writes_a_probe_row(db):
    from backend.common.system_models import SystemConfig

    db.add(SystemConfig(config_key=PROBE_KEY, display_name="探针", config_value="1"))
    db.commit()
    assert db.query(SystemConfig).filter_by(config_key=PROBE_KEY).count() == 1


def test_b_next_test_starts_from_a_clean_table(db):
    from backend.common.system_models import SystemConfig

    assert db.query(SystemConfig).filter_by(config_key=PROBE_KEY).count() == 0
