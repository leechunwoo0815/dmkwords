#!/usr/bin/env bash
# ============================================================
# DmkWords 备份恢复演练（restore check）
#
# 做什么：把最新（或指定）全量备份恢复到**同一实例的临时库**，逐表对拍行数，
#         通过后删除临时库。只读业务库，不碰生产库。
#
# 用法:
#   sudo bash scripts/restore_check.sh                 # 用最新全量备份
#   sudo bash scripts/restore_check.sh <dump.sql.gz>   # 指定备份文件
#   KEEP=1 sudo bash scripts/restore_check.sh          # 演练后保留临时库供人工查看
#
# 安全阀:
#   1. 目标库名必须含 `restore_check`，且不得与业务库同名（DB_NAME）——写错也删不到生产库。
#   2. 只执行 DROP/CREATE 目标库；业务库只做 SELECT COUNT。
#   3. 需要 root（建库/导入）；凭证从 /root/.mysql-root-pw 或 RESTORE_CNF 读取。
#
# 建议频率：每周一次（cron 周日 04:30），或每次改 schema/迁移后手动跑一次。
# ============================================================

set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$PROJECT_DIR/.env"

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
DB_HOST="${DB_HOST:-$(load_env_val DB_HOST)}"; DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-$(load_env_val DB_PORT)}"; DB_PORT="${DB_PORT:-3306}"
DB_NAME="${DB_NAME:-$(load_env_val DB_NAME)}"; DB_NAME="${DB_NAME:-dmkwords}"
RESTORE_DB="${RESTORE_DB:-${DB_NAME}_restore_check}"
RESTORE_CNF="${RESTORE_CNF:-/root/.mysql-restore.cnf}"
KEEP="${KEEP:-0}"
KEY_TABLES="${KEY_TABLES:-dictionary_words books parents children orders activities borrow_records notifications}"
# 结论落盘（2026-12-05，第两百三十一批）：原先 `log()` 只打印到 stdout，只有 cron 用 >> 重定向时
# 才会进 restore-check.log。**手工跑成功的演练不会留痕** → 运维告警页读到的仍是上一次失败记录
# （2026-12-04 实测踩到：演练通过、页面显示 11-29 失败）。结论行必须自己追加，不依赖调用方重定向。
RESTORE_LOG="${RESTORE_LOG:-$BACKUP_DIR/restore-check.log}"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

#: 结论行：同时打印与追加（cron 若已把 stdout 重定向到同一文件，会多一行结论——取最后一条，无害）
record() {
  log "$*"
  mkdir -p "$(dirname "$RESTORE_LOG")" 2>/dev/null || true
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$RESTORE_LOG" 2>/dev/null || true
}

# ── 安全阀 ──
case "$RESTORE_DB" in
  *restore_check*) ;;
  *) log "❌ RESTORE_DB 必须包含 restore_check（当前：${RESTORE_DB}）"; exit 2 ;;
esac
if [ "$RESTORE_DB" = "$DB_NAME" ]; then
  log "❌ RESTORE_DB 不能等于业务库 $DB_NAME"
  exit 2
fi
case "$RESTORE_DB" in
  *[!A-Za-z0-9_]*) log "❌ RESTORE_DB 只允许字母/数字/下划线"; exit 2 ;;
esac

# ── 凭证（root）──
if [ -f "$RESTORE_CNF" ]; then
  USE_CNF=1
elif [ "$(id -u)" = "0" ] && [ -f /root/.mysql-root-pw ]; then
  USE_CNF=0
  MYSQL_PWD="$(cat /root/.mysql-root-pw)"
  export MYSQL_PWD
else
  log "❌ 需要 root（或提供 RESTORE_CNF=/path/to/root.cnf）"
  exit 2
fi

run_mysql() {
  if [ "$USE_CNF" = "1" ]; then
    mysql --defaults-extra-file="$RESTORE_CNF" "$@"
  else
    mysql --host="$DB_HOST" --port="$DB_PORT" --user=root "$@"
  fi
}

# ── 选备份文件 ──
DUMP="${1:-}"
case "$DUMP" in
  ""|--latest)
    DUMP="$(ls -t "$BACKUP_DIR"/${DB_NAME}_full_*.sql.gz 2>/dev/null | head -1 || true)"
    ;;
esac
if [ -z "$DUMP" ] || [ ! -f "$DUMP" ]; then
  log "❌ 找不到备份文件（目录：${BACKUP_DIR}）"
  exit 2
fi
log "演练备份: $DUMP ($(du -h "$DUMP" | awk '{print $1}'))"

# ── 备份文件自检 ──
gzip -t "$DUMP" 2>/dev/null || { log "❌ gzip 校验失败"; exit 1; }
LAST_LINE="$(gzip -dc "$DUMP" | tail -n 1)"
case "$LAST_LINE" in
  "-- Dump completed"*) ;;
  *) log "❌ 备份缺少 mysqldump 结束标记（末行：${LAST_LINE:-<空>}）"; exit 1 ;;
esac

# ── 恢复 ──
log "恢复到临时库: $RESTORE_DB"
run_mysql -e "DROP DATABASE IF EXISTS \`$RESTORE_DB\`; CREATE DATABASE \`$RESTORE_DB\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
if ! gzip -dc "$DUMP" | run_mysql "$RESTORE_DB"; then
  log "❌ 恢复导入失败"
  exit 1
fi

# ── 对拍 ──
SRC_TABLES="$(run_mysql -N -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$DB_NAME' AND table_type='BASE TABLE'")"
DST_TABLES="$(run_mysql -N -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$RESTORE_DB' AND table_type='BASE TABLE'")"
log "表数量: 源=$SRC_TABLES 恢复=$DST_TABLES"

FAIL=0
[ "$SRC_TABLES" = "$DST_TABLES" ] || { log "❌ 表数量不一致"; FAIL=1; }

# ── 对拍（B2-3，2026-11-26 双审查）──
# 原先拿"恢复出来的临时库"跟**此刻的生产库**比行数：生产每 60 秒就写 system_metrics，
# 备份却是几小时前的快照——两边天然不同，演练要么永远报假差异、要么被当噪音忽略。
# 现在以备份时写下的 manifest 为事实源；没有 manifest 就**不假装通过**（退出 2）。
MANIFEST="${DUMP}.manifest"
if [ ! -f "$MANIFEST" ]; then
  log "❌ 无法校验一致性：备份缺少 manifest（${MANIFEST}）"
  log "   旧备份没有 manifest，与生产现值对拍会因正常写入而永远不一致 → 拒绝给假结论"
  log "   处理：跑一次 scripts/backup_db.sh 生成带 manifest 的新备份，再演练那份"
  run_mysql -e "DROP DATABASE IF EXISTS \`$RESTORE_DB\`"
  exit 2
fi

log "对拍依据：$MANIFEST"
manifest_sha="$(awk -F= '$1=="sha256"{print $2}' "$MANIFEST")"
# 2026-12-08 审计 P1-10：sha256 为空时原实现**静默跳过**校验——没有哈希就等于没有完整性证据，
# 必须判红（旧备份没有哈希就重新备一份，不许"演练通过"）。
if [ -z "$manifest_sha" ]; then
  log "❌ manifest 缺少 sha256（无法证明备份文件未被替换/损坏）"
  log "   处理：用 scripts/backup_db.sh 重新生成带 sha256 的备份，再演练那份"
  run_mysql -e "DROP DATABASE IF EXISTS \`$RESTORE_DB\`"
  exit 1
fi
actual_sha="$(sha256sum "$DUMP" 2>/dev/null | cut -d' ' -f1 || shasum -a 256 "$DUMP" | cut -d' ' -f1)"
if [ "$actual_sha" != "$manifest_sha" ]; then
  log "❌ 备份文件与 manifest 的 sha256 不符（文件被替换/损坏）"
  run_mysql -e "DROP DATABASE IF EXISTS \`$RESTORE_DB\`"
  exit 1
fi
log "✅ sha256 与 manifest 一致"

VOLATILE_TABLES="$(awk -F= '$1=="volatile"{print $2}' "$MANIFEST")"
is_volatile() {
  local t="$1" v
  for v in $VOLATILE_TABLES; do [ "$t" = "$v" ] && return 0; done
  return 1
}

checked=0
while read -r t want; do
  case "$t" in ''|'#'*|---*) continue ;; esac
  [ -n "$want" ] || continue
  # 2026-12-08 审计 P1-10：备份时取不到行数（NA）不是"跳过"的理由——那张表就是没被验证。
  if [ "$want" = "NA" ]; then
    log "❌ $t: 备份时未取到行数（manifest=NA），无法对拍 → 按失败处理"
    FAIL=1
    continue
  fi
  dst_n="$(run_mysql -N -e "SELECT COUNT(*) FROM \`$RESTORE_DB\`.\`$t\`" 2>/dev/null || echo MISSING)"
  if [ "$dst_n" = "MISSING" ]; then
    log "❌ $t: 恢复库里没有这张表（manifest 记了 $want 行）"
    FAIL=1
    continue
  fi
  if is_volatile "$t"; then
    # A7（2026-12-04）：易变表**不比数量**，只要求"恢复出来了且有行"。
    # 为什么撤掉原来的"恢复值 ≤ 生产现在"：2026-11-29 演练就是被它判红的——
    # `system_metrics` 有保留期清理（task_run_logs 也按 30 天归档），备份之后生产**删了旧行**，
    # 于是 恢复=1440 > 现值=1439，一个完全健康备份被报成"恢复出了备份之后才有的行"。
    # 这类表在两个方向上都会自然漂移（既追加也清理），跨时点比行数**不是**完整性信号；
    # 真正的完整性由 sha256 + 表数量 + 结束标记 + 稳定表逐表等值保证。
    # 保留的最小判据：表存在且行数 > 0（恢复成空表说明导入真的坏了）。
    now_n="$(run_mysql -N -e "SELECT COUNT(*) FROM \`$DB_NAME\`.\`$t\`" 2>/dev/null || echo 0)"
    # 以 manifest 为准判"空对不对"：备份时就是 0 行（如 sms_codes 五分钟过期，凌晨常为空）→ 恢复成 0 才对；
    # 备份时非空却恢复成空 → 导入不完整，必须红。
    if [ "$want" = "0" ] && [ "$dst_n" = "0" ]; then
      log "✅ $t: 0（易变表；备份时即 0 行，空前一致）"
    elif [ "$dst_n" -gt 0 ] 2>/dev/null; then
      log "✅ $t: ${dst_n}（易变表；manifest=${want} 现值=${now_n}，保留清理会让数量双向漂移，不比数量）"
    else
      log "❌ $t: 恢复=0 但备份时有 ${want} 行（导入不完整）"
      FAIL=1
    fi
  else
    if [ "$dst_n" = "$want" ]; then
      log "✅ $t: $dst_n"
    else
      log "❌ $t: manifest=$want 恢复=$dst_n"
      FAIL=1
    fi
  fi
  checked=$((checked + 1))
done < <(awk 'f && $1 !~ /^---/ {print $1" "$2} /^--- row counts at dump time ---/ {f=1}' "$MANIFEST")

log "对拍表数: ${checked}（manifest 记录 $(grep -cE '^[A-Za-z0-9_]+ ([0-9]+|NA)$' "$MANIFEST" || true) 张）"
[ "$checked" -gt 0 ] || { log "❌ manifest 里没有可对拍的行数段"; FAIL=1; }

# 2026-12-08 审计 P1-10：原实现只要求"至少一张表对得上"，恢复库多出/缺少表都不会红。
# 表集合必须**逐表相等**：少一张 = 导入不完整，多一张 = 备份来源与恢复目标不一致。
manifest_tables="$(awk 'f && $1 !~ /^---/ {print $1} /^--- row counts at dump time ---/ {f=1}' "$MANIFEST" | sort)"
restore_tables="$(run_mysql -N -e "SELECT table_name FROM information_schema.tables WHERE table_schema='$RESTORE_DB' AND table_type='BASE TABLE'" | sort)"
if [ "$manifest_tables" != "$restore_tables" ]; then
  log "❌ 表集合不一致（manifest 记录 vs 恢复库实际）"
  diff <(printf '%s\n' "$manifest_tables") <(printf '%s\n' "$restore_tables") | sed -n '1,20p' || true
  FAIL=1
else
  log "✅ 表集合一致（$(printf '%s\n' "$manifest_tables" | grep -c . ) 张）"
fi

if [ "$KEEP" = "1" ]; then
  log "临时库保留: ${RESTORE_DB}（KEEP=1）"
else
  run_mysql -e "DROP DATABASE IF EXISTS \`$RESTORE_DB\`"
  log "临时库已删除: $RESTORE_DB"
fi

if [ "$FAIL" != "0" ]; then
  record "❌ 恢复演练失败"
  exit 1
fi
record "✅ 恢复演练通过（备份可恢复且数据一致）"
