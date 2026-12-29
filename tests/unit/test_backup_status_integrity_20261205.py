# tests/unit/test_backup_status_integrity_20261205.py — B-30/B-31 备份完整性判据
"""专家 Q10 的两条零成本建议：

**B-30**：`backup_status.sh` 原先只看新鲜度 + `gzip -t`——截断的 .gz 仍可能通过 gzip
（`docs/20` 有实录）。现在每天做一次**轻量深检**（不建临时库）：
末段 `-- Dump completed` + `CREATE TABLE` 数 vs manifest `tables=`。

**B-31**：易变表清单（不比行数的那批）必须登记——11-29 演练失配的根因就是口径漂移。

本文件用真实脚本 + 假备份目录跑（不连库、不建库），钉住五种结局与清单注册。
"""

from __future__ import annotations

import gzip
import os
import re
import subprocess
from pathlib import Path

SCRIPT = Path("scripts/backup_status.sh")


def _write_backup(
    root: Path,
    *,
    create_tables: int = 3,
    completed: bool = True,
    manifest_tables: int = 3,
    write_manifest: bool = True,
    write_binlog: bool = True,
) -> Path:
    backups = root / "backups"
    (backups / "binlog").mkdir(parents=True, exist_ok=True)
    dump = backups / "dmkwords_full_20261205_030000.sql.gz"
    body = "".join(f"CREATE TABLE t{i} (id int);\n" for i in range(create_tables))
    if completed:
        body += "-- Dump completed on 2026-12-05 03:00:00\n"
    with gzip.open(dump, "wt", encoding="utf-8") as fh:
        fh.write(body)
    if write_manifest:
        Path(str(dump) + ".manifest").write_text(
            "created_at=2026-12-05 03:00:00 +0800\n"
            f"tables={manifest_tables}\n"
            "volatile=system_metrics audit_logs\n",
            encoding="utf-8",
        )
    if write_binlog:
        with gzip.open(
            backups / "binlog" / "mysql-bin.000001.sql.gz", "wt", encoding="utf-8"
        ) as fh:
            fh.write("x\n")
    return backups


def _run(backups: Path) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "BACKUP_DIR": str(backups),
        "BACKUP_ALERT_WEBHOOK": "",
    }
    return subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=60
    )


def test_healthy_backup_passes(tmp_path: Path):
    r = _run(_write_backup(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "备份健康" in r.stdout
    assert "完整性: 建表 3 张 / 结束标记 有" in r.stdout


def test_truncated_dump_is_rejected(tmp_path: Path):
    """没有 `-- Dump completed`：gzip -t 仍能通过，但深检必须报「疑似截断」。"""
    r = _run(_write_backup(tmp_path, completed=False))
    assert r.returncode == 2
    assert "Dump completed" in r.stdout
    assert "备份异常" in r.stdout


def test_table_count_mismatch_is_rejected(tmp_path: Path):
    r = _run(_write_backup(tmp_path, create_tables=3, manifest_tables=5))
    assert r.returncode == 2
    assert "建表数对不上" in r.stdout


def test_missing_manifest_is_rejected(tmp_path: Path):
    r = _run(_write_backup(tmp_path, write_manifest=False))
    assert r.returncode == 2
    assert "缺 manifest" in r.stdout


def test_all_problems_are_reported_together(tmp_path: Path):
    """binlog 缺失不能掩盖全量深检的错误——两类问题必须同时出现。"""
    r = _run(_write_backup(tmp_path, completed=False, write_binlog=False))
    assert r.returncode == 2
    assert "无 binlog 备份" in r.stdout
    assert "Dump completed" in r.stdout


def test_volatile_table_list_is_registered_and_real():
    """B-31：易变表清单必须登记且每张表真实存在（改名/删表立刻抓到）。

    清单变化必须同时改 `scripts/backup_db.sh`、本用例与 `docs/20`——这就是"登记"动作。
    """
    import backend.main  # noqa: F401 — 导入应用以注册全部 ORM 模型
    from backend.database import Base

    src = Path("scripts/backup_db.sh").read_text(encoding="utf-8")
    match = re.search(r'VOLATILE_TABLES="([^"]+)"', src)
    assert match, "backup_db.sh 里找不到 VOLATILE_TABLES 声明"
    names = set(match.group(1).split())
    assert names, "易变表清单不能为空"

    known = set(Base.metadata.tables)
    unknown = sorted(names - known)
    assert not unknown, f"清单里有不存在（或已改名）的表：{unknown}"

    assert names == {
        "system_metrics",
        "audit_logs",
        "task_run_logs",
        "sms_codes",
        "notifications",
        "admin_notifications",
        "playback_traces",
    }, "易变表清单变了：请同时更新 backup_db.sh / 本用例 / docs/20，并说明新增表的保留清理行为"
