#!/usr/bin/env bash
# ============================================================
# DmkWords 一键回滚（B0-2，2026-11-26 双审查）
#
# 回滚到 `release_snapshot.sh` 打出的某个版本：
#   1. 先校验收到的 MANIFEST 里的 sha256（快照本身损坏就别回滚）；
#   2. **先给当前状态再拍一张快照**——回滚本身也可回滚（这条最容易漏，出事时最要命）；
#   3. 解包 → rsync 覆盖 backend/、admin-web/dist/、deploy/（dist 用 --delete，避免残留旧 chunk）；
#   4. restart 后端 → 自检 /health（200 才算成功）与 /ready（503 会明确报出来）；
#   5. **不动数据库**：迁移降级是独立决定，脚本只把快照时的 alembic 版本打印出来对照。
#
# 用法:
#   bash scripts/release_rollback.sh <label>            # 真正回滚（需 sudo -n systemctl）
#   bash scripts/release_rollback.sh <label> --dry-run  # 只校验 + 打印计划
#   bash scripts/release_rollback.sh --list             # 列出可用快照
# ============================================================

set -Eeuo pipefail

DMK_ROOT="${DMK_ROOT:-/opt/dmkwords}"
DMK_SERVICE="${DMK_SERVICE:-dmkwords-backend}"
DMK_HEALTH_URL="${DMK_HEALTH_URL:-http://127.0.0.1:8002/health}"
DMK_READY_URL="${DMK_READY_URL:-http://127.0.0.1:8002/ready}"
RELEASES_DIR="$DMK_ROOT/backups/releases"

DRY_RUN=0
LABEL=""

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --list)
      [ -d "$RELEASES_DIR" ] || { echo "（还没有任何快照：$RELEASES_DIR 不存在）"; exit 0; }
      for d in $(ls -1dt "$RELEASES_DIR"/*/ 2>/dev/null); do
        label="$(basename "$d")"
        info="$(grep -E '^(created_at|alembic_current)=' "$d/MANIFEST" 2>/dev/null | tr '\n' ' ' || true)"
        echo "$label  $info"
      done
      exit 0 ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    -*) echo "未知参数: $arg" >&2; exit 64 ;;
    *) LABEL="$arg" ;;
  esac
done

log() { echo "[rollback $(date '+%H:%M:%S')] $*"; }
_sha256_check() {  # CentOS: sha256sum -c；macOS: shasum -a 256 -c
  if command -v sha256sum >/dev/null 2>&1; then sha256sum -c "$1"; else shasum -a 256 -c "$1"; fi
}
die() { echo "✗ $*" >&2; exit 1; }
run() { if [ "$DRY_RUN" -eq 1 ]; then echo "  [dry-run] $*"; else eval "$@"; fi }

[ -n "$LABEL" ] || die "用法：bash scripts/release_rollback.sh <label> [--dry-run]（--list 看有哪些）"
SNAP="$RELEASES_DIR/$LABEL"
[ -d "$SNAP" ] || die "快照不存在：${SNAP}（用 --list 看可用列表）"
[ -f "$SNAP/MANIFEST" ] || die "快照缺 MANIFEST：$SNAP"

# ---- 1. 校验快照完整性 ----
log "校验 $LABEL 的包校验和…"
if [ -f "$SNAP/MANIFEST" ]; then
  (
    cd "$SNAP"
    grep -A99 -- '--- sha256 ---' MANIFEST | grep '\.tar\.gz$' > /tmp/dkm_rollback_sums.$$ || true
    if [ -s /tmp/dkm_rollback_sums.$$ ]; then
      _sha256_check /tmp/dkm_rollback_sums.$$ || { rm -f /tmp/dkm_rollback_sums.$$; die "快照包校验失败：$SNAP 已损坏，不要回滚"; }
    else
      log "⚠ MANIFEST 没有校验和段（旧格式快照），跳过校验"
    fi
    rm -f /tmp/dkm_rollback_sums.$$
  )
fi

alembic_at_snapshot="$(grep -E '^alembic_current=' "$SNAP/MANIFEST" | cut -d= -f2- || true)"
log "快照当时的迁移版本：${alembic_at_snapshot:-(未知)}"
log "当前迁移版本：$(cd "$DMK_ROOT" && "${DMK_PYTHON:-.venv/bin/python}" -m alembic current 2>/dev/null | tail -1 || echo '(读取失败)')"
log "注意：本脚本**不动数据库**。若之后跑过新迁移，回滚代码前需单独决定是否 alembic downgrade。"

# ---- 2. 先给当前状态拍快照（回滚也可回滚）----
pre_label="pre-rollback-$(date +%Y%m%d-%H%M%S)"
log "先把当前状态快照为 ${pre_label}（回滚失败可再回来）"
run "DMK_ROOT='$DMK_ROOT' bash '$(dirname "$0")/release_snapshot.sh' '$pre_label'"

# ---- 3. 解包 + 覆盖 ----
tmpdir="$(mktemp -d)"
trap 'rm -rf "$tmpdir"' EXIT
run "tar -xzf '$SNAP/backend.tar.gz' -C '$tmpdir'"
run "mkdir -p '$tmpdir/dist' && tar -xzf '$SNAP/admin-dist.tar.gz' -C '$tmpdir/dist'"
run "mkdir -p '$tmpdir/deploy-root' && tar -xzf '$SNAP/deploy.tar.gz' -C '$tmpdir/deploy-root'"
alembic_pkg=0
[ -f "$SNAP/alembic.tar.gz" ] && alembic_pkg=1

# backend/：不用 --delete（uploads/data 等运行期写入不能被打包内容以外的东西抹掉）
run "rsync -a '$tmpdir/backend/' '$DMK_ROOT/backend/'"
# dist：**必须 --delete**，否则旧 chunk 残留 → index.html 引用旧 hash（S2 产物漂移同族）
run "rsync -a --delete '$tmpdir/dist/' '$DMK_ROOT/admin-web/dist/'"
run "rsync -a '$tmpdir/deploy-root/deploy/' '$DMK_ROOT/deploy/'"

# 依赖与运维脚本（2026-12-09 审计 P1-09）：部署会更新它们，回滚也必须还原。
# 顺序：先还原 scripts/（后面的 sync_deps 用旧版脚本，cron 也不该跑新版），再覆盖依赖清单。
deps_pkg=0
scripts_pkg=0
[ -f "$SNAP/deps.tar.gz" ] && deps_pkg=1
[ -f "$SNAP/scripts.tar.gz" ] && scripts_pkg=1
deps_changed=0
if [ "$deps_pkg" = "1" ]; then
  run "tar -xzf '$SNAP/deps.tar.gz' -C '$tmpdir'"
  for f in pyproject.toml uv.lock; do
    if [ -f "$tmpdir/$f" ] && [ -f "$DMK_ROOT/$f" ] && ! cmp -s "$tmpdir/$f" "$DMK_ROOT/$f"; then
      deps_changed=1
    fi
  done
fi
if [ "$scripts_pkg" = "1" ]; then
  run "tar -xzf '$SNAP/scripts.tar.gz' -C '$tmpdir'"
  # --checksum：脚本新旧版本大小可能相同、mtime 又落在同一秒，默认 quick-check 会误判"未变化"
  run "rsync -a --checksum '$tmpdir/scripts/' '$DMK_ROOT/scripts/'"
fi
if [ "$deps_pkg" = "1" ]; then
  run "rsync -a --checksum '$tmpdir/pyproject.toml' '$tmpdir/uv.lock' '$DMK_ROOT/'"
fi

# 迁移目录（复审 N2，2026-11-26）：**绝不能盲目覆盖/删除**。
# 场景：本版之后跑过新迁移 → DB 的 head 在 versions/ 里只存在于"新"文件。
# 若拿旧快照把 versions/ 覆盖回去，`alembic current` 立刻报 Can't locate revision，历史断裂。
# 规则：只有"快照记录的迁移版本 == DB 当前版本"时才允许还原 versions/（成对回退），
# 否则保留现有迁移文件，并把需要人工执行的降级命令打出来。
db_rev="$(cd "$DMK_ROOT" && "${DMK_PYTHON:-.venv/bin/python}" -m alembic current 2>/dev/null | tail -1 || true)"
if [ "$alembic_pkg" = "1" ]; then
  if [ -n "$alembic_at_snapshot" ] && [ "$alembic_at_snapshot" != "(unknown)" ] \
     && [ "$(printf '%s' "$db_rev" | awk '{print $1}')" = "$(printf '%s' "$alembic_at_snapshot" | awk '{print $1}')" ]; then
    run "tar -xzf '$SNAP/alembic.tar.gz' -C '$tmpdir'"
    run "rsync -a '$tmpdir/alembic/' '$DMK_ROOT/alembic/'"
    log "迁移目录已与代码成对回退（快照版本 = DB 版本：${alembic_at_snapshot}）"
  else
    MIGRATION_MISMATCH=1
    log "⚠ 迁移目录**未回退**：快照版本 ${alembic_at_snapshot:-未知} ≠ DB 当前 ${db_rev:-未知}"
    log "  原因：DB 已应用本版之后的新迁移，删/覆盖 versions/ 会让 alembic 历史断裂（Can't locate revision）"
    log "  如确需连库回退，人工执行（先备份）："
    log "    cd $DMK_ROOT && .venv/bin/python -m alembic downgrade ${alembic_at_snapshot:-<rev>}"
  fi
else
  log "⚠ 该快照没有 alembic 包（旧格式），迁移目录保持现状不动"
fi

# 依赖还原（2026-12-09 审计 P1-09）：文件已回到快照版本；若与回滚前不同，必须在重启前
# 把 .venv 也对齐。失败即中止——旧代码跑新依赖比"回滚失败"更难查。
if [ "$deps_changed" = "1" ]; then
  if [ "${DMK_SKIP_DEPS:-0}" = "1" ]; then
    log "⚠ 依赖文件已还原，但 DMK_SKIP_DEPS=1 跳过安装（须人工确认运行时匹配）"
  elif [ -x "$DMK_ROOT/.venv/bin/python" ] && [ -f "$DMK_ROOT/scripts/sync_deps.sh" ]; then
    log "依赖文件与快照不同：重启前同步依赖（scripts/sync_deps.sh）"
    run "cd '$DMK_ROOT' && bash scripts/sync_deps.sh" || \
      die "依赖同步失败：回滚未完成，禁止旧代码跑新依赖"
  else
    log "⚠ 依赖文件已还原，但缺 .venv/sync_deps.sh：未安装（演练环境）"
  fi
fi

# ---- 4. 重启 + 自检 ----
if [ "$DRY_RUN" -eq 1 ]; then
  log "DRY-RUN：计划 restart $DMK_SERVICE 并自检 $DMK_HEALTH_URL / $DMK_READY_URL"
  log "DRY-RUN 完成（未改动任何线上文件）"
  exit 0
fi

if [ "${DMK_SKIP_RESTART:-0}" = "1" ]; then
  log "DMK_SKIP_RESTART=1：跳过 restart 与自检（只还原文件；演练/测试用）"
  log "✓ 已还原文件到 ${LABEL}（当前状态另存为 ${pre_label}）"
  exit 0
fi

log "重启 ${DMK_SERVICE}…"
sudo -n systemctl restart "$DMK_SERVICE" || die "重启失败：请立刻看 journalctl -u $DMK_SERVICE"

health=""
for _ in $(seq 1 20); do
  health="$(curl -s -m 2 -o /dev/null -w '%{http_code}' "$DMK_HEALTH_URL" 2>/dev/null || echo 000)"
  [ "$health" = "200" ] && break
  sleep 1
done
ready="$(curl -s -m 3 -o /dev/null -w '%{http_code}' "$DMK_READY_URL" 2>/dev/null || echo n/a)"

log "自检：/health=$health /ready=$ready"
if [ "$health" != "200" ]; then
  die "回滚后 /health 不是 200（${health}）——**立刻**用 $pre_label 再回滚一次：bash scripts/release_rollback.sh $pre_label"
fi
if [ "$ready" != "200" ]; then
  # 2026-12-08 审计 P1-12：原实现只打 warning 就宣布"回滚成功"——进程活着但数据库/调度器/
  # 采样器没就绪时，运维会被误导为事故已收口。未就绪 = 回滚**未达成**，非零退出。
  # 确属可接受（如维护窗口）时，用 DMK_IGNORE_NOT_READY=1 显式确认后再跑。
  if [ "${DMK_IGNORE_NOT_READY:-0}" = "1" ]; then
    log "⚠ /ready 未就绪（${ready}）——已用 DMK_IGNORE_NOT_READY=1 显式忽略（人工确认）"
  else
    die "/ready 未就绪（${ready}）：服务活着但依赖/调度器有问题，看 curl $DMK_READY_URL 的 checks 段。确认可接受后加 DMK_IGNORE_NOT_READY=1 重试"
  fi
fi

# 2026-12-08 审计 P1-12：迁移未成对回退必须人工确认，不许静默成功。
if [ "${MIGRATION_MISMATCH:-0}" = "1" ] && [ "${DMK_ACK_MIGRATION_MISMATCH:-0}" != "1" ]; then
  log "✗ 回滚未完全达成：代码已回到 ${LABEL}，但迁移目录未成对回退（需人工决定是否 downgrade）"
  log "  确认知悉并接受后，加 DMK_ACK_MIGRATION_MISMATCH=1 重跑；或先按上面的 downgrade 命令处理"
  exit 3
fi

log "✓ 已回滚到 ${LABEL}（当前状态另存为 ${pre_label}）"
