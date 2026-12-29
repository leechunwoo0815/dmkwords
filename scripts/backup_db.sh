#!/usr/bin/env bash
# ============================================================
# DmkWords 数据库全量备份脚本（每日）
#
# 用法:
#   crontab: 10 3 * * * cd /opt/dmkwords && bash scripts/backup_db.sh >> backups/backup.log 2>&1
#   手动:   bash scripts/backup_db.sh
#
# 2026-11-06 重做（生产宿主 MySQL 实测），四个关键点：
#   1. `--no-tablespaces`：生产账号没有全局 PROCESS，缺此参数 mysqldump 会报
#      "Access denied ... PROCESS privilege ... when trying to dump tablespaces" 并非零退出；
#      旧脚本还会留下**截断的 .gz**（gzip -t 照样通过，灾难时才发现不可恢复）。
#   2. **原子写**：先写 .tmp，三重校验通过才 mv 成正式文件；失败即删临时文件。
#   3. **完整性三重校验**：gzip -t + 末行 `-- Dump completed` + `CREATE TABLE` 数量对拍。
#   4. 凭证优先 `--defaults-extra-file`（`.backup.cnf`，600），密码不进命令行；
#      没有 .backup.cnf 时回退 `.env` 的 DB_*（开发机用法不变）。
#
# 保留策略（可 env 覆盖）:
#   BACKUP_RETENTION_DAYS=14       日备保留天数
#   BACKUP_WEEKLY_RETENTION_DAYS=28 周备（周日）保留天数
#   BACKUP_UPLOADS=1               是否同时备份 uploads/
# ============================================================

set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$PROJECT_DIR/.env"

# A-P2-5：禁止 source .env（任意命令注入即 RCE）——只安全提取需要的键
load_env_val() {
  local key="$1"
  [ -f "$ENV_FILE" ] || return 0
  awk -v k="$key" '
    {
      stripped = $0
      sub(/^[[:space:]]*export[[:space:]]+/, "", stripped)
      if (stripped ~ ("^" k "=")) {
        sub(/^[[:space:]]*[^=]+=/, "", stripped)
        gsub(/^["\x27]|["\x27]$/, "", stripped)
        print stripped
        exit
      }
    }
  ' "$ENV_FILE"
}

BACKUP_DIR="${BACKUP_DIR:-$PROJECT_DIR/backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
WEEKLY_RETENTION_DAYS="${BACKUP_WEEKLY_RETENTION_DAYS:-28}"
BACKUP_UPLOADS="${BACKUP_UPLOADS:-1}"
MYSQL_CNF="${MYSQL_CNF:-$PROJECT_DIR/.backup.cnf}"

DB_HOST="${DB_HOST:-$(load_env_val DB_HOST)}"; DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-$(load_env_val DB_PORT)}"; DB_PORT="${DB_PORT:-3306}"
DB_USER="${DB_USER:-$(load_env_val DB_USER)}"; DB_USER="${DB_USER:-dmkwords}"
DB_PASSWORD="${DB_PASSWORD:-$(load_env_val DB_PASSWORD)}"
DB_NAME="${DB_NAME:-$(load_env_val DB_NAME)}"; DB_NAME="${DB_NAME:-dmkwords}"

if [ -f "$MYSQL_CNF" ]; then
  USE_CNF=1
else
  USE_CNF=0
fi

run_mysql() {
  if [ "$USE_CNF" = "1" ]; then
    mysql --defaults-extra-file="$MYSQL_CNF" "$@"
  else
    MYSQL_PWD="$DB_PASSWORD" mysql --host="$DB_HOST" --port="$DB_PORT" --user="$DB_USER" "$@"
  fi
}

run_mysqldump() {
  if [ "$USE_CNF" = "1" ]; then
    mysqldump --defaults-extra-file="$MYSQL_CNF" "$@"
  else
    MYSQL_PWD="$DB_PASSWORD" mysqldump --host="$DB_HOST" --port="$DB_PORT" --user="$DB_USER" "$@"
  fi
}

mkdir -p "$BACKUP_DIR/weekly" "$BACKUP_DIR/uploads_snapshots"
log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

# ── 单实例锁（mkdir 原子；崩溃残留按 PID 存活判断）──
LOCK_DIR="$BACKUP_DIR/.backup.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  if [ -f "$LOCK_DIR/pid" ] && kill -0 "$(cat "$LOCK_DIR/pid")" 2>/dev/null; then
    # 2026-12-09 审计 P1-07：默认"已有备份就跳过"对日备是合理幂等；但部署的 pre-migrate
    # 备份要求**本次必须产出新快照**——调用方传 BACKUP_REQUIRED=1 时必须非零退出，
    # 否则 deploy 只看到 exit 0 就继续执行不可回退的迁移。
    if [ "${BACKUP_REQUIRED:-0}" = "1" ]; then
      log "已有备份在运行（pid $(cat "$LOCK_DIR/pid")）；BACKUP_REQUIRED=1 → 本次失败退出"
      exit 3
    fi
    log "已有备份在运行（pid $(cat "$LOCK_DIR/pid")），本次退出"
    exit 0
  fi
  rm -rf "$LOCK_DIR"
  mkdir "$LOCK_DIR"
fi
echo $$ > "$LOCK_DIR/pid"

DATE_TAG="$(date +%Y%m%d_%H%M%S)"
TMP_SQL="$BACKUP_DIR/.tmp_${DATE_TAG}_$$.sql.gz"
TMP_UPLOADS="$BACKUP_DIR/.tmp_uploads_${DATE_TAG}_$$.tar.gz"
cleanup() {
  rm -f "$TMP_SQL" "$TMP_UPLOADS"
  rm -rf "$LOCK_DIR"
}
trap cleanup EXIT

log "开始全量备份: $DB_NAME -> $BACKUP_DIR"

EXPECTED_TABLES="$(run_mysql -N -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$DB_NAME' AND table_type='BASE TABLE'")"
if [ -z "$EXPECTED_TABLES" ] || [ "$EXPECTED_TABLES" -lt 1 ]; then
  log "❌ 无法读取 $DB_NAME 的表数量（库不存在或权限不足）"
  exit 1
fi

# X-09（2026-12-06 终审 P1）：dump 必须记 binlog 坐标，否则 PITR 只能猜起点。
# `--source-data=2` 需要 RELOAD/FLUSH_TABLES 权限；备份账号没有时**降级但不静默**：
# 清单里写 `binlog_coords_status=privilege-missing`，backup_status/交接卡都看得见。
DUMP_OPTS=(--single-transaction --quick --routines --triggers --events
  --set-gtid-purged=OFF --column-statistics=0 --no-tablespaces
  --default-character-set=utf8mb4)
DUMP_ERR="$(mktemp)"
COORDS_STATUS="unavailable"
if run_mysqldump "${DUMP_OPTS[@]}" --source-data=2 "$DB_NAME" 2>"$DUMP_ERR" | gzip -6 > "$TMP_SQL"; then
  COORDS_STATUS="recorded"
else
  if grep -qiE "access denied|reload|privilege" "$DUMP_ERR"; then
    log "⚠ --source-data 被拒（备份账号缺 RELOAD 权限）——本次不记 binlog 坐标；请给备份账号 RELOAD 以启用 PITR 坐标"
    COORDS_STATUS="privilege-missing"
    if ! run_mysqldump "${DUMP_OPTS[@]}" "$DB_NAME" | gzip -6 > "$TMP_SQL"; then
      log "❌ mysqldump 失败（临时文件已删除）"
      rm -f "$DUMP_ERR"
      exit 1
    fi
  else
    log "❌ mysqldump 失败（临时文件已删除）"
    sed -n '1,5p' "$DUMP_ERR" >&2 || true
    rm -f "$DUMP_ERR"
    exit 1
  fi
fi
rm -f "$DUMP_ERR"
# 从 dump 头部取坐标（`--source-data=2` 写成注释行，恢复时也可直接重放）
BINLOG_COORDS="$(gzip -dc "$TMP_SQL" | grep -m1 -E "CHANGE (MASTER|REPLICATION SOURCE) TO" | tr -d '\r' || true)"
BINLOG_FILE="$(printf '%s' "$BINLOG_COORDS" | sed -n "s/.*LOG_FILE='\([^']*\)'.*/\1/p")"
BINLOG_POS="$(printf '%s' "$BINLOG_COORDS" | sed -n "s/.*LOG_POS=\([0-9]*\).*/\1/p")"
if [ -n "$BINLOG_FILE" ]; then
  COORDS_STATUS="recorded"
fi

# 校验 1：压缩流完整
if ! gzip -t "$TMP_SQL" 2>/dev/null; then
  log "❌ gzip 完整性校验失败"
  exit 1
fi

# 校验 2+3：结束标记 + 表数量（一次解压同时统计）
STATS="$(gzip -dc "$TMP_SQL" | awk '/^CREATE TABLE/{n++} {last=$0} END{printf "%d\t%s", n, last}')"
TABLE_COUNT="${STATS%%$'\t'*}"
LAST_LINE="${STATS#*$'\t'}"
if [ "$TABLE_COUNT" != "$EXPECTED_TABLES" ]; then
  log "❌ 表数量不符：dump=${TABLE_COUNT}，库内=${EXPECTED_TABLES}（疑似截断）"
  exit 1
fi
case "$LAST_LINE" in
  "-- Dump completed"*) ;;
  *) log "❌ 缺少 mysqldump 结束标记（末行：${LAST_LINE:-<空>}）"; exit 1 ;;
esac

BACKUP_FILE="$BACKUP_DIR/${DB_NAME}_full_${DATE_TAG}.sql.gz"
mv "$TMP_SQL" "$BACKUP_FILE"
chmod 600 "$BACKUP_FILE"
BACKUP_SIZE="$(du -h "$BACKUP_FILE" | awk '{print $1}')"
log "✅ 全量备份完成: $BACKUP_FILE ($BACKUP_SIZE, $TABLE_COUNT 表)"

# ── 备份清单（B2-3，2026-11-26 双审查）──
# 为什么必须有：`restore_check.sh` 原先拿"恢复出来的临时库"跟**此刻的生产库**对拍行数。
# 生产库每秒都在写（system_metrics 每 60 秒一行），备份是几小时/几天前的快照——两边数字
# 天然不同，于是演练要么永远报假差异、要么被当成噪音忽略，等于没有校验。
# 现在把"备份那一刻的行数"钉在清单里，恢复后对清单（而不是对现在）。
# 易变表（append-only 的采样/审计/任务日志/短信码/通知）只要求"恢复库 ≤ 生产现在"，
# 不做等值比较——否则备份之后新增的行会把它判红。
BACKUP_MANIFEST="$BACKUP_FILE.manifest"
VOLATILE_TABLES="system_metrics audit_logs task_run_logs sms_codes notifications admin_notifications playback_traces"
{
  echo "# DmkWords backup manifest（restore_check.sh 的一致性事实源；勿手改）"
  echo "created_at=$(date '+%Y-%m-%d %H:%M:%S %z')"
  echo "db=$DB_NAME"
  echo "file=$(basename "$BACKUP_FILE")"
  echo "tables=$TABLE_COUNT"
  echo "volatile=$VOLATILE_TABLES"
  echo "sha256=$(sha256sum "$BACKUP_FILE" 2>/dev/null | cut -d' ' -f1 || shasum -a 256 "$BACKUP_FILE" | cut -d' ' -f1)"
  echo "binlog_coords_status=$COORDS_STATUS"
  echo "binlog_file=${BINLOG_FILE:-}"
  echo "binlog_pos=${BINLOG_POS:-}"
  echo "--- row counts at dump time ---"
  for t in $(run_mysql -N -e "SELECT table_name FROM information_schema.tables WHERE table_schema='$DB_NAME' AND table_type='BASE TABLE' ORDER BY table_name"); do
    n="$(run_mysql -N -e "SELECT COUNT(*) FROM \`$DB_NAME\`.\`$t\`" 2>/dev/null || echo NA)"
    echo "$t $n"
  done
} > "$BACKUP_MANIFEST"
chmod 600 "$BACKUP_MANIFEST"
manifest_rows="$(grep -cE '^[A-Za-z0-9_]+ [0-9]+$' "$BACKUP_MANIFEST" || true)"
log "✅ 备份清单: ${BACKUP_MANIFEST}（${manifest_rows} 张表行数已钉住）"

# 周日额外留周备（日备只留 RETENTION_DAYS 天，周备覆盖更久）
if [ "$(date +%u)" = "7" ]; then
  cp -p "$BACKUP_FILE" "$BACKUP_DIR/weekly/$(basename "$BACKUP_FILE")"
  log "✅ 周备已保留: weekly/$(basename "$BACKUP_FILE")"
fi

# ── uploads 文件备份（可选；失败**不阻塞**数据库备份，但退出码非零）──
# X-07（2026-12-06 终审 P1）：原先每天整目录 tar、同盘留 14 份 → 媒体占用放大 **15 倍**
# （5 分钟/本的有声书约 420–450 本即碰 85% 告警，580–610 本写满 40G）。现在默认改成
# **硬链接快照**（`rsync --link-dest`）：未变化的文件在快照之间共享 inode，物理占用≈1×，
# 仍保留 N 份可回看的时点。恢复 = `rsync -a backups/uploads_snapshots/<tag>/ uploads/`。
# 仍需要 tar 的场景：`BACKUP_UPLOADS_MODE=tar`（行为同旧版，保留 RETENTION_DAYS 份）。
UPLOADS_BACKUP_FAILED=0
if [ "$BACKUP_UPLOADS" = "1" ] && [ -d "$PROJECT_DIR/uploads" ]; then
  if [ "${BACKUP_UPLOADS_MODE:-snapshot}" = "tar" ]; then
    if tar -czf "$TMP_UPLOADS" -C "$PROJECT_DIR" uploads/ && tar -tzf "$TMP_UPLOADS" >/dev/null 2>&1; then
      UPLOADS_ARCHIVE="$BACKUP_DIR/uploads_${DATE_TAG}.tar.gz"
      mv "$TMP_UPLOADS" "$UPLOADS_ARCHIVE"
      chmod 600 "$UPLOADS_ARCHIVE"
      log "✅ 文件备份完成（tar）: $UPLOADS_ARCHIVE ($(du -h "$UPLOADS_ARCHIVE" | awk '{print $1}'))"
    else
      log "❌ uploads 备份失败（tar；数据库备份已完成）"
      rm -f "$TMP_UPLOADS"
      UPLOADS_BACKUP_FAILED=1
    fi
  else
    SNAP_ROOT="$BACKUP_DIR/uploads_snapshots"
    SNAP_DIR="$SNAP_ROOT/$DATE_TAG"
    mkdir -p "$SNAP_ROOT"
    PREV="$(ls -1dt "$SNAP_ROOT"/*/ 2>/dev/null | head -1 || true)"
    # 不用数组（macOS 自带 bash 3.2 + `set -u`：空数组展开会报 unbound variable 并中断后续清理）
    if [ -n "$PREV" ]; then
      if rsync -a --delete --link-dest="$PREV" "$PROJECT_DIR/uploads/" "$SNAP_DIR/"; then
        UPLOADS_SNAPSHOT_OK=1
      else
        UPLOADS_SNAPSHOT_OK=0
      fi
    else
      if rsync -a --delete "$PROJECT_DIR/uploads/" "$SNAP_DIR/"; then
        UPLOADS_SNAPSHOT_OK=1
      else
        UPLOADS_SNAPSHOT_OK=0
      fi
    fi
    if [ "${UPLOADS_SNAPSHOT_OK:-0}" = "1" ]; then
      log "✅ 文件备份完成（硬链接快照）: ${SNAP_DIR}（物理增量，回看 $(ls -1d "$SNAP_ROOT"/*/ 2>/dev/null | wc -l | tr -d ' ') 份）"
    else
      log "❌ uploads 快照失败（rsync；数据库备份已完成）"
      rm -rf "$SNAP_DIR"
      UPLOADS_BACKUP_FAILED=1
    fi
  fi
fi

# ── 清理过期 ──
DELETED_DB="$(find "$BACKUP_DIR" -maxdepth 1 -name "${DB_NAME}_full_*.sql.gz*" -mtime +"$RETENTION_DAYS" -print -delete 2>/dev/null | wc -l)"
DELETED_WEEKLY="$(find "$BACKUP_DIR/weekly" -name "${DB_NAME}_full_*.sql.gz*" -mtime +"$WEEKLY_RETENTION_DAYS" -print -delete 2>/dev/null | wc -l)"
DELETED_UPLOADS="$(find "$BACKUP_DIR" -maxdepth 1 -name "uploads_*.tar.gz" -mtime +"$RETENTION_DAYS" -print -delete 2>/dev/null | wc -l)"
DELETED_SNAPSHOTS="$(find "$BACKUP_DIR/uploads_snapshots" -mindepth 1 -maxdepth 1 -type d -mtime +"${UPLOADS_SNAPSHOT_KEEP_DAYS:-14}" -print -exec rm -rf {} + 2>/dev/null | wc -l)"
log "清理过期备份: 日备 ${DELETED_DB} / 周备 ${DELETED_WEEKLY} / tar ${DELETED_UPLOADS} / 快照 ${DELETED_SNAPSHOTS}"

# ── 元数据（便于事后核对；不做判据）──
META_FILE="$BACKUP_DIR/backup_log.csv"
[ -f "$META_FILE" ] || echo "timestamp,file,size,tables,db_size_mb" > "$META_FILE"
DB_SIZE="$(run_mysql -N -e "SELECT ROUND(SUM(data_length+index_length)/1024/1024,2) FROM information_schema.tables WHERE table_schema='$DB_NAME'" 2>/dev/null || echo NA)"
echo "${DATE_TAG},$(basename "$BACKUP_FILE"),$BACKUP_SIZE,$TABLE_COUNT,${DB_SIZE:-NA}" >> "$META_FILE"

if [ "$UPLOADS_BACKUP_FAILED" = "1" ]; then
  log "❌ 流程结束：数据库备份成功，但 uploads 备份失败（退出码 1，供 cron/告警捕获）"
  exit 1
fi
log "全量备份流程结束"
