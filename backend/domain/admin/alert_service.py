# backend/domain/admin/alert_service.py — 运维告警中心（F-04/B-07，2026-12-05）
"""外部商业化审查 F-04/B-07：三条运维告警（磁盘水位 / 备份新鲜度 / 日志告警）**只推到企业微信**，
管理端看不到任何状态——"告警今天响过没有""备份还新不新"只能去服务器翻 cron 日志。

本模块只做**只读聚合**（不发任何告警、不改任何配置），把四件事算成统一的项目形：
    key / label / level(ok|warn|critical|unknown) / summary / detail / hint

判据阈值与运维脚本**同一口径**（两边各自写死过就会漂移）：
- 磁盘水位：`disk_alert.sh` 的 `DISK_ALERT_PERCENT`（默认 85%）；
- 全量备份：`backup_status.sh` 的 `BACKUP_FULL_MAX_AGE_HOURS`（默认 26 小时）；
- binlog 备份：`BACKUP_BINLOG_MAX_AGE_HOURS`（默认 2 小时）；
- 恢复演练：`restore_check.sh` 写进 `backups/restore-check.log` 的最后一次结论。

**诚实边界（不假装知道）**：
- 告警是否"真的推到人"取决于 cron 行里注入的 webhook，应用读不到 → 该项目的 level 恒为 `unknown`，
  文案写明"在 cron 行内注入，应用侧不可见"；
- 日志告警（`log_alert.sh` 扫 nginx 日志）需要读 `/www/wwwlogs`，应用账号在开发机无此目录 →
  只报"脚本存在/不存在"，不报"今天有没有 5xx"。
"""

from __future__ import annotations

import os
from datetime import datetime

from sqlalchemy.orm import Session

from backend.config import get_settings

#: 与 `scripts/disk_alert.sh` 同一默认值（改这里也要改脚本，反之亦然）
DISK_WARN_PERCENT = 85
#: 与 `scripts/backup_status.sh` 同一默认值
FULL_BACKUP_MAX_AGE_HOURS = 26
BINLOG_MAX_AGE_HOURS = 2
#: 恢复演练日志只读尾部这么多字节（避免整份日志读进内存）
_LOG_TAIL_BYTES = 64 * 1024

LEVEL_OK = "ok"
LEVEL_WARN = "warn"
LEVEL_CRITICAL = "critical"
LEVEL_UNKNOWN = "unknown"


def _project_root() -> str:
    # uploads 的上一级就是部署根（/opt/dmkwords 或本地仓库根），与 file_manager_service 同口径
    return os.path.dirname(os.path.abspath(get_settings().UPLOADS_DIR))


def _latest_mtime(pattern_dir: str, prefix: str, suffix: str) -> tuple[str, int] | None:
    """目录里 `prefix*suffix` 的最新文件 → (文件名, mtime 秒)；没有返回 None。"""
    if not os.path.isdir(pattern_dir):
        return None
    best: tuple[str, int] | None = None
    for name in os.listdir(pattern_dir):
        if not (name.startswith(prefix) and name.endswith(suffix)):
            continue
        full = os.path.join(pattern_dir, name)
        if not os.path.isfile(full):
            continue
        try:
            mtime = int(os.stat(full).st_mtime)
        except OSError:
            continue
        if best is None or mtime > best[1]:
            best = (name, mtime)
    return best


def _age_hours(now: float, mtime: int) -> float:
    return round((now - mtime) / 3600, 1)


def _tail_lines(path: str, max_bytes: int = _LOG_TAIL_BYTES) -> list[str]:
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > max_bytes:
                fh.seek(-max_bytes, os.SEEK_END)
            data = fh.read()
    except OSError:
        return []
    text = data.decode("utf-8", errors="replace")
    # seek 到中间可能截断首行，丢掉半行
    return text.splitlines()[1:] if size > max_bytes else text.splitlines()


class AlertStatusService:
    """运维告警只读聚合（不发告警、不改配置）。"""

    def __init__(self, db: Session):
        self.db = db

    def status(self) -> dict:
        import shutil

        root = _project_root()
        backups = os.path.join(root, "backups")
        now = datetime.now().timestamp()
        items = [
            self._disk_item(root),
            self._full_backup_item(backups, now),
            self._binlog_item(backups, now),
            self._restore_check_item(backups),
            self._channel_item(root),
            self._login_failure_item(),
        ]
        worst = LEVEL_OK
        rank = {LEVEL_OK: 0, LEVEL_UNKNOWN: 0, LEVEL_WARN: 1, LEVEL_CRITICAL: 2}
        for item in items:
            if rank[item["level"]] > rank[worst]:
                worst = item["level"]
        return {
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "overall": worst,
            "items": items,
            "disk_free_bytes": shutil.disk_usage(root if os.path.isdir(root) else ".").free,
        }

    # ---------- 单项 ----------

    def _disk_item(self, root: str) -> dict:
        import shutil

        try:
            usage = shutil.disk_usage(root if os.path.isdir(root) else ".")
        except OSError as exc:  # pragma: no cover - 目录不可读属环境异常
            return self._item("disk", "磁盘水位", LEVEL_UNKNOWN, f"无法读取磁盘用量：{exc}")
        used_percent = round(usage.used / usage.total * 100, 1) if usage.total else 0.0
        level = (
            LEVEL_CRITICAL
            if used_percent >= DISK_WARN_PERCENT + 5
            else LEVEL_WARN
            if used_percent >= DISK_WARN_PERCENT
            else LEVEL_OK
        )
        hint = (
            f"阈值 {DISK_WARN_PERCENT}%（scripts/disk_alert.sh 同口径）；音频上百 GB 有打满风险，"
            "预案见 ADR-004（OSS 迁移）"
        )
        return self._item(
            "disk",
            "磁盘水位",
            level,
            f"已用 {used_percent}%（剩余 {round(usage.free / 1024**3, 1)} GB / 共 {round(usage.total / 1024**3, 1)} GB）",
            {"used_percent": used_percent, "threshold": DISK_WARN_PERCENT},
            hint,
        )

    def _full_backup_item(self, backups: str, now: float) -> dict:
        latest = _latest_mtime(backups, "dmkwords_full_", ".sql.gz")
        if latest is None:
            return self._item(
                "backup_full",
                "全量备份",
                LEVEL_CRITICAL,
                "找不到任何全量备份（dmkwords_full_*.sql.gz）",
                {"max_age_hours": FULL_BACKUP_MAX_AGE_HOURS},
                "先跑一次 scripts/backup_db.sh；没有备份就没有恢复能力（恢复演练也会红）",
            )
        name, mtime = latest
        age = _age_hours(now, mtime)
        level = (
            LEVEL_CRITICAL
            if age > FULL_BACKUP_MAX_AGE_HOURS * 2
            else LEVEL_WARN
            if age > FULL_BACKUP_MAX_AGE_HOURS
            else LEVEL_OK
        )
        return self._item(
            "backup_full",
            "全量备份",
            level,
            f"最近一份 {name}（{age} 小时前）",
            {"file": name, "age_hours": age, "max_age_hours": FULL_BACKUP_MAX_AGE_HOURS},
            f"超过 {FULL_BACKUP_MAX_AGE_HOURS} 小时未备份即告警（与 scripts/backup_status.sh 同口径）",
        )

    def _binlog_item(self, backups: str, now: float) -> dict:
        binlog_dir = os.path.join(backups, "binlog")
        latest = _latest_mtime(binlog_dir, "", ".sql.gz")
        if latest is None:
            # 没启用 binlog 备份不算故障（脚本可关），但要如实说明
            return self._item(
                "backup_binlog",
                "binlog 增量备份",
                LEVEL_UNKNOWN,
                "备份目录里没有 binlog 文件（可能未启用）",
                {"max_age_hours": BINLOG_MAX_AGE_HOURS},
                "启用后 scripts/backup_binlog.sh 每小时一份；未启用时该行恒为「未知」",
            )
        name, mtime = latest
        age = _age_hours(now, mtime)
        level = LEVEL_OK if age <= BINLOG_MAX_AGE_HOURS else LEVEL_WARN
        return self._item(
            "backup_binlog",
            "binlog 增量备份",
            level,
            f"最近一份 {name}（{age} 小时前）",
            {"file": name, "age_hours": age, "max_age_hours": BINLOG_MAX_AGE_HOURS},
            f"超过 {BINLOG_MAX_AGE_HOURS} 小时未备份即提醒",
        )

    def _restore_check_item(self, backups: str) -> dict:
        log_path = os.path.join(backups, "restore-check.log")
        lines = _tail_lines(log_path)
        last = ""
        for line in reversed(lines):
            if "恢复演练通过" in line or "恢复演练失败" in line:
                last = line.strip()
                break
        if not last:
            return self._item(
                "restore_check",
                "恢复演练",
                LEVEL_UNKNOWN,
                "还没有演练记录（backups/restore-check.log 里没有结论行）",
                {"log": log_path},
                "跑一次 scripts/restore_check.sh；没有演练过的备份不能宣称可恢复",
            )
        passed = "恢复演练通过" in last
        # 记录形如 `[2026-12-04 22:34:07] ✅ 恢复演练通过（备份可恢复且数据一致）`
        stamp = last[1 : last.index("]")] if last.startswith("[") and "]" in last else ""
        return self._item(
            "restore_check",
            "恢复演练",
            LEVEL_OK if passed else LEVEL_CRITICAL,
            ("最近一次通过" if passed else "最近一次失败") + (f"（{stamp}）" if stamp else ""),
            {"passed": passed, "at": stamp},
            "失败时备份不可宣称可信；先看日志里的对拍明细（哪张表/哪个文件）",
        )

    def _login_failure_item(self) -> dict:
        """登录失败告警（Q9）：判定在 `login_alert.evaluate`（与定时推送同一实现）。"""
        from backend.config import get_settings
        from backend.domain.admin.login_alert import evaluate

        try:
            info = evaluate(self.db)
        except Exception as exc:  # pragma: no cover - 只在库异常时发生
            return self._item(
                "login_failures",
                "登录失败",
                LEVEL_UNKNOWN,
                f"无法统计登录失败：{exc}",
                {
                    "webhook": "configured"
                    if get_settings().LOGIN_ALERT_WEBHOOK
                    else "not-configured"
                },
                "统计失败不代表没有攻击——先看审计库是否可读",
            )

        level = info["level"]
        if level == LEVEL_OK:
            summary = (
                f"近 {info['ip_window_minutes']} 分钟无异常"
                f"（同 IP 失败阈值 {info['ip_threshold']} 次）"
            )
        elif level == LEVEL_WARN:
            top = info["top_ips"][0] if info["top_ips"] else {"ip": "—", "count": 0}
            summary = (
                f"近 {info['ip_window_minutes']} 分钟同 IP {top['ip']} 失败 {top['count']} 次"
                f"（阈值 {info['ip_threshold']}）"
            )
        else:
            parts: list[str] = []
            if info["escalated_ips"]:
                top = info["escalated_ips"][0]
                parts.append(
                    f"近 {info['window_minutes']} 分钟同 IP {top['ip']} 失败 {top['count']} 次"
                )
            if info["escalated_users"]:
                top = info["escalated_users"][0]
                parts.append(
                    f"近 {info['window_minutes']} 分钟同账号 {top['username']} 失败 {top['count']} 次"
                )
            summary = "；".join(parts) or "登录失败已升级"

        configured = bool(get_settings().LOGIN_ALERT_WEBHOOK)
        detail = {**info, "webhook": "configured" if configured else "not-configured"}
        hint = (
            "本期**不锁定**账号（锁定会把爆破变成合法用户被锁死）；企微推送需配置 "
            "LOGIN_ALERT_WEBHOOK，未配置时页面仍按同一阈值展示。"
        )
        return self._item("login_failures", "登录失败", level, summary, detail, hint)

    def _channel_item(self, root: str) -> dict:
        """告警通道：webhook 在 cron 行内注入，应用读不到 → 只如实说明。"""
        scripts = os.path.join(root, "scripts")
        present = [
            name
            for name in ("disk_alert.sh", "backup_status.sh", "log_alert.sh")
            if os.path.isfile(os.path.join(scripts, name))
        ]
        level = LEVEL_OK if len(present) == 3 else LEVEL_WARN
        return self._item(
            "alert_channel",
            "告警脚本",
            level,
            f"服务器脚本 {len(present)}/3 就位" if len(present) == 3 else f"缺少脚本：{present}",
            {"present": present, "webhook": "cron-injected"},
            "webhook 配在 crontab 行内（DISK_ALERT_WEBHOOK 等），应用侧不可见——"
            "所以这一项只报脚本是否就位，不报「是否真的推到人」",
        )

    @staticmethod
    def _item(
        key: str,
        label: str,
        level: str,
        summary: str,
        detail: dict | None = None,
        hint: str = "",
    ) -> dict:
        return {
            "key": key,
            "label": label,
            "level": level,
            "summary": summary,
            "detail": detail or {},
            "hint": hint,
        }
