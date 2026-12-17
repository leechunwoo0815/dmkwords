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
import re
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from backend.config import get_settings

#: 与 `scripts/disk_alert.sh` 同一默认值（改这里也要改脚本，反之亦然）
DISK_WARN_PERCENT = 85
#: 与 `scripts/backup_status.sh` 同一默认值
FULL_BACKUP_MAX_AGE_HOURS = 26
BINLOG_MAX_AGE_HOURS = 2
#: 恢复演练记录的有效期（X-37）：超过即 WARN——旧记录不许冒充「当前可信」
DRILL_MAX_AGE_DAYS = 7
#: P2（2026-12-10）：服务器资源阈值与采样新鲜度（采样任务每 60 秒写一行）
MEM_WARN_PERCENT = 90
MEM_CRITICAL_PERCENT = 95
CPU_WARN_PERCENT = 95
INODE_WARN_PERCENT = 90
INODE_CRITICAL_PERCENT = 95
METRIC_STALE_SECONDS = 600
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


#: binlog 备份的真实文件名（`backup_binlog.sh` 用 `mysqlbinlog --raw`，保持原名：
#: `binlog.000123` / `mysql-bin.000123`）。旧版曾有 `.sql.gz` 后缀的副本，一并兼容。
_BINLOG_NAME_RE = re.compile(r"^(?:binlog|mysql-bin)\.[0-9]+(?:\.sql\.gz)?$")


def _latest_binlog(pattern_dir: str) -> tuple[str, int] | None:
    """binlog 备份目录里最新一份 → (文件名, mtime 秒)；没有返回 None。

    F-07/G-04（2026-12-06 终审）：原先只认 `.sql.gz` 后缀，而真实文件叫 `binlog.NNNNNN`
    → 备份每小时都在跑，告警页却恒报"可能未启用"，还被写进了风险登记。
    """
    if not os.path.isdir(pattern_dir):
        return None
    best: tuple[str, int] | None = None
    for name in os.listdir(pattern_dir):
        if not _BINLOG_NAME_RE.match(name):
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
            self._resource_item(),
            self._full_backup_item(backups, now),
            self._binlog_item(backups, now),
            self._restore_check_item(backups),
            self._channel_item(root),
            self._login_failure_item(),
            # X-38（2026-12-06 终审）：死信是"跨域副作用失败"的最后一道可见性，
            # 不能只靠每天 09:00 的批处理——停在告警页上，值班当天就能看到。
            self._dead_letter_item(),
            # P2（2026-12-10）：通知投递失败此前只能去通知中心翻成绩单，告警页看不到。
            self._notification_failure_item(),
            # X-20（批 289）：资金/库存恒等式每日校验结果（任务红色/有反例 → critical）。
            self._finance_invariants_item(),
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

    def _resource_item(self) -> dict:
        """服务器资源阈值（P2，2026-12-10）：CPU / 内存 / inode 从最新采样读。

        与磁盘项分工：磁盘用 `shutil` 实时读（不依赖采样任务），本项看采样表；
        采样过期（>10 分钟）报 UNKNOWN——**采样器停了不能假装资源健康**。
        """
        from backend.domain.admin.models import SystemMetric

        try:
            row = (
                self.db.query(SystemMetric)
                .order_by(SystemMetric.collected_at.desc(), SystemMetric.id.desc())
                .first()
            )
        except Exception as exc:  # pragma: no cover - 只在库异常时发生
            return self._item(
                "resources",
                "服务器资源",
                LEVEL_UNKNOWN,
                f"采样读取失败：{type(exc).__name__}",
                {},
                "库异常时该行不假装正常；先看应用日志",
            )
        if row is None:
            return self._item(
                "resources",
                "服务器资源",
                LEVEL_UNKNOWN,
                "尚无资源采样",
                {},
                "采样任务在调度器内每 60 秒写一行；没有数据说明采样器未运行",
            )
        age_seconds = int((datetime.now() - row.collected_at).total_seconds())
        if age_seconds > METRIC_STALE_SECONDS:
            return self._item(
                "resources",
                "服务器资源",
                LEVEL_UNKNOWN,
                f"资源采样已过期（{age_seconds} 秒前）",
                {"age_seconds": age_seconds, "stale_after": METRIC_STALE_SECONDS},
                "采样器可能停了；去「任务看板」看 system_metric_sampler 是否在跑",
            )

        mem_percent = (
            round(row.mem_used_mb / row.mem_total_mb * 100, 1) if row.mem_total_mb else 0.0
        )
        mem_level = (
            LEVEL_CRITICAL
            if mem_percent >= MEM_CRITICAL_PERCENT
            else LEVEL_WARN
            if mem_percent >= MEM_WARN_PERCENT
            else LEVEL_OK
        )
        inode_level = (
            LEVEL_CRITICAL
            if row.inode_percent >= INODE_CRITICAL_PERCENT
            else LEVEL_WARN
            if row.inode_percent >= INODE_WARN_PERCENT
            else LEVEL_OK
        )
        cpu_level = LEVEL_WARN if row.cpu_percent >= CPU_WARN_PERCENT else LEVEL_OK
        rank = {LEVEL_OK: 0, LEVEL_WARN: 1, LEVEL_CRITICAL: 2}
        level = max((mem_level, inode_level, cpu_level), key=lambda x: rank[x])
        return self._item(
            "resources",
            "服务器资源",
            level,
            f"CPU {row.cpu_percent:.1f}% · 内存 {mem_percent:.1f}% · inode {row.inode_percent:.1f}%",
            {
                "collected_at": row.collected_at.strftime("%Y-%m-%d %H:%M:%S"),
                "age_seconds": age_seconds,
                "cpu_percent": row.cpu_percent,
                "mem_percent": mem_percent,
                "inode_percent": row.inode_percent,
                "thresholds": {
                    "mem_warn": MEM_WARN_PERCENT,
                    "mem_critical": MEM_CRITICAL_PERCENT,
                    "cpu_warn": CPU_WARN_PERCENT,
                    "inode_warn": INODE_WARN_PERCENT,
                    "inode_critical": INODE_CRITICAL_PERCENT,
                },
            },
            "单次 CPU 尖峰不代表故障；持续高负载看「服务器监控」六档曲线再决定是否升配",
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
        # F-07/G-04（2026-12-06 终审）：认真实文件名 `binlog.NNNNNN` / `mysql-bin.NNNNNN`
        # （旧版只认 `.sql.gz` → 备份明明在跑，告警页却恒 unknown，还被写进风险登记）
        latest = _latest_binlog(binlog_dir)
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
        # X-37（2026-12-06 终审）：一份"通过"记录会**永不过期**——三个月前跑过一次也算绿。
        # 超过 DRILL_MAX_AGE_DAYS 天没再演练 → WARN（不否定旧记录，但不许冒充"当前可信"）。
        age_days = None
        if stamp:
            try:
                age_days = (datetime.now() - datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")).days
            except ValueError:
                age_days = None
        stale = bool(passed and age_days is not None and age_days > DRILL_MAX_AGE_DAYS)
        if not passed:
            level = LEVEL_CRITICAL
        elif stale:
            level = LEVEL_WARN
        else:
            level = LEVEL_OK
        summary = ("最近一次通过" if passed else "最近一次失败") + (f"（{stamp}）" if stamp else "")
        if stale:
            summary += f"，距今 {age_days} 天未再演练"
        return self._item(
            "restore_check",
            "恢复演练",
            level,
            summary,
            {"passed": passed, "at": stamp, "age_days": age_days},
            "失败时备份不可宣称可信；先看日志里的对拍明细（哪张表/哪个文件）"
            + (f"；超过 {DRILL_MAX_AGE_DAYS} 天应重跑一次" if stale else ""),
        )

    def _dead_letter_item(self) -> dict:
        """死信积压（X-38）：未销项的死信 > 0 即 CRITICAL（跨域副作用失败 = 数据静默缺失）。"""
        from backend.common.notification_models import DeadLetter

        try:
            unresolved = (
                self.db.query(DeadLetter)
                .filter(DeadLetter.is_deleted == 0, DeadLetter.handled_at.is_(None))
                .count()
            )
        except Exception as exc:  # pragma: no cover - 只在库异常时发生
            return self._item(
                "dead_letters",
                "事件死信",
                LEVEL_UNKNOWN,
                f"死信计数失败：{type(exc).__name__}",
                {},
                "库异常时该行不假装正常；先看应用日志",
            )
        if unresolved > 0:
            return self._item(
                "dead_letters",
                "事件死信",
                LEVEL_CRITICAL,
                f"有 {unresolved} 条未销项死信（跨域副作用可能缺失）",
                {"unresolved": unresolved},
                "去「任务/死信」页逐条销项或重放；销项后该行自动转绿",
            )
        return self._item(
            "dead_letters",
            "事件死信",
            LEVEL_OK,
            "无未销项死信",
            {"unresolved": 0},
            "事件处理器失败会落这里；有未销项即红",
        )

    def _notification_failure_item(self) -> dict:
        """通知投递失败（P2，2026-12-10）：微信订阅是一次性授权、失败**不自动重试**。

        此前只有「通知中心」顶部成绩单能看到 failed 计数；值班停在告警页时看不到。
        口径：近 24h 失败 0 = OK；1–5 = WARN；>5 = CRITICAL（持续失败更像模板/网络问题）。
        """
        from backend.common.notification_models import Notification
        from backend.config import get_settings

        now = datetime.now()
        since_24h = now - timedelta(hours=24)
        since_7d = now - timedelta(days=7)
        try:
            base = self.db.query(Notification).filter(
                Notification.is_deleted == 0,
                Notification.wechat_status == Notification.WECHAT_FAILED,
            )
            failed_24h = base.filter(Notification.create_time >= since_24h).count()
            failed_7d = base.filter(Notification.create_time >= since_7d).count()
            last = base.order_by(Notification.create_time.desc(), Notification.id.desc()).first()
        except Exception as exc:  # pragma: no cover - 只在库异常时发生
            return self._item(
                "notification_failures",
                "通知投递",
                LEVEL_UNKNOWN,
                f"无法统计投递失败：{type(exc).__name__}",
                {},
                "库异常时该行不假装正常；先看应用日志",
            )

        enabled = bool(get_settings().WECHAT_SUBSCRIBE_ENABLED)
        suffix = "" if enabled else "（微信通道未启用，仅站内信）"
        if failed_24h == 0:
            level = LEVEL_OK
            summary = "近 24 小时无投递失败" + suffix
        elif failed_24h <= 5:
            level = LEVEL_WARN
            summary = f"近 24 小时 {failed_24h} 条微信通知发送失败" + suffix
        else:
            level = LEVEL_CRITICAL
            summary = f"近 24 小时 {failed_24h} 条微信通知发送失败（持续失败）" + suffix
        # 批 290C（P1-13 / S619）：列表直接带最后错误摘要（完整 detail 仍可在页面展开）
        last_error = ((last.wechat_error or "")[:160]) if last is not None else ""
        if last_error:
            summary += f"（最后错误：{last_error[:60]}）"
        return self._item(
            "notification_failures",
            "通知投递",
            level,
            summary,
            {
                "channel_enabled": enabled,
                "failed_24h": failed_24h,
                "failed_7d": failed_7d,
                "last_failed_at": last.create_time.strftime("%Y-%m-%d %H:%M")
                if last is not None
                else None,
                "last_error": ((last.wechat_error or "")[:160] if last is not None else ""),
            },
            "订阅消息是一次性授权、失败不自动重试；按 last_error 区分模板/网络/授权问题，"
            "必要时请家长重新订阅",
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

    def _finance_invariants_item(self) -> dict:
        """X-20（批 289）：资金/库存恒等式每日校验的最近一次结果。

        只读判据从 `task_run_logs` 取 `finance_invariant_check` 最新一行：
        失败/有反例 = critical；无记录 = unknown（不假装健康）；超过 26h 未跑 = warn。
        """
        from backend.common.notification_models import TaskRunLog
        from backend.domain.admin.finance_invariants import INVARIANTS

        row = (
            self.db.query(TaskRunLog)
            .filter(
                TaskRunLog.task_name == "finance_invariant_check",
                TaskRunLog.is_deleted == 0,
            )
            .order_by(TaskRunLog.id.desc())
            .first()
        )
        detail = {"checked_invariants": len(INVARIANTS)}
        if row is None:
            return self._item(
                "finance_invariants",
                "资金/库存恒等式",
                LEVEL_UNKNOWN,
                "尚未运行资金/库存恒等式校验",
                detail,
                "每日 03:00 自动执行（任务看板仅超管可手动触发）；首次部署后等待首跑或手动触发",
            )
        detail.update(
            {
                "status": row.status,
                "processed": row.processed,
                "started_at": row.started_at.strftime("%Y-%m-%d %H:%M:%S")
                if row.started_at
                else "",
                "error": (row.error or "")[:160],
            }
        )
        if row.status == TaskRunLog.STATUS_FAILED:
            return self._item(
                "finance_invariants",
                "资金/库存恒等式",
                LEVEL_CRITICAL,
                f"最近一次校验失败：{(row.error or '未知错误')[:120]}",
                detail,
                "反例清单见任务看板运行记录与管理待办（资金异常）；校验只读，不会自动改账",
            )
        if row.status == TaskRunLog.STATUS_RUNNING:
            return self._item(
                "finance_invariants",
                "资金/库存恒等式",
                LEVEL_UNKNOWN,
                "最近一次校验正在运行",
                detail,
                "任务尚未结束；稍后刷新查看结果（长时间卡在运行中请查任务看板与调度器）",
            )
        if row.status == TaskRunLog.STATUS_SKIPPED:
            return self._item(
                "finance_invariants",
                "资金/库存恒等式",
                LEVEL_WARN,
                "最近一次校验被跳过（未实际执行）",
                detail,
                "跳过通常因同一任务锁被占用；确认没有卡住的手动执行后等待下一次 03:00 调度",
            )
        if (row.processed or 0) > 0:
            return self._item(
                "finance_invariants",
                "资金/库存恒等式",
                LEVEL_CRITICAL,
                f"最近一次校验发现 {row.processed} 项不变量反例",
                detail,
                "请到任务看板查看运行日志，逐条复核是否为口径变化或真实账实差异",
            )
        started = row.started_at
        if started is not None:
            age_hours = (datetime.now() - started).total_seconds() / 3600
            detail["age_hours"] = round(age_hours, 1)
            if age_hours > 26:
                return self._item(
                    "finance_invariants",
                    "资金/库存恒等式",
                    LEVEL_WARN,
                    f"最近一次校验已超过 26 小时未运行（{round(age_hours, 1)} 小时前）",
                    detail,
                    "调度器可能未运行该任务；去任务看板确认 scheduler 与 finance_invariant_check 最近执行时间",
                )
        return self._item(
            "finance_invariants",
            "资金/库存恒等式",
            LEVEL_OK,
            f"最近一次校验通过（{len(INVARIANTS)} 条不变量，0 反例）",
            detail,
            "每日 03:00 自动校验；发现反例会写入管理待办并把任务运行记录标红",
        )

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
