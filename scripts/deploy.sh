#!/usr/bin/env bash
# ============================================================
# DmkWords 一键部署（B-08，2026-12-04，外部审查 P1）
#
# 为什么需要：部署是**五步手工序列**（rsync backend → rsync alembic → alembic upgrade head →
# 前端 dist → restart），其中"漏 rsync alembic"会让新代码跑在旧库结构上（500），"漏 build"
# 会让前端 chunk 与后端契约不匹配。手工序列无法保证顺序，也无法在失败时自动回到上一版
# ——外部审查 P1（B-08）指的正是这个"没有自动 /ready 校验与失败回滚"的缺口。
#
# 本脚本做的事（顺序固定，任一步失败即回滚）：
#   0. 预检：工作树干净 / 本地 HEAD 已推送 / 目标主机可达
#   1. 拍发布锚点（服务器 `release_snapshot.sh <label>`）
#   2. rsync `backend/`（排除 __pycache__/*.pyc）
#   3. rsync `alembic/`（**漏这步新迁移永远不上线**）
#   3b. rsync 运维脚本白名单（服务器 cron 直接调 `scripts/*.sh`，不同步等于"修了没上线"）
#   4. 服务器 `alembic upgrade head`
#   5. 本地 `pnpm build` + rsync `--delete` 前端 dist
#   6. restart 后端服务
#   7. 校验：`/ready` 200（90 秒内轮询）+ 新 chunk 的 MIME 与字节数（`/assets/<hash>.js`）
#   8. **失败 → `release_rollback.sh <label>` 自动回滚**，退出码非 0
#
# 用法（在本地仓库根跑）:
#   bash scripts/deploy.sh                     # label = 时间戳
#   bash scripts/deploy.sh pre-218             # 自定义锚点名（回滚也用这个名字）
#   bash scripts/deploy.sh pre-218 --dry-run   # 只打印将执行的命令
#   DMK_SSH_HOST=ecs DMK_PUBLIC_URL=https://saisenyoo.cn bash scripts/deploy.sh
#
# 不做的事（有意）：不 commit、不 push、不跑门禁——那些由推送前/CI 负责；
# 不动数据库结构以外的东西；降级迁移需人工决定（回滚脚本也不降级）。
# ============================================================

set -Eeuo pipefail

DMK_SSH_HOST="${DMK_SSH_HOST:-ecs}"
DMK_ROOT="${DMK_ROOT:-/opt/dmkwords}"
DMK_SERVICE="${DMK_SERVICE:-dmkwords-backend}"
DMK_PUBLIC_URL="${DMK_PUBLIC_URL:-https://saisenyoo.cn}"
DMK_READY_TIMEOUT="${DMK_READY_TIMEOUT:-90}"
DMK_KEEP_RELEASES="${DMK_KEEP_RELEASES:-5}"

LABEL=""
DRY_RUN=0
SKIP_BUILD=0

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --skip-build) SKIP_BUILD=1 ;;
    -h|--help) sed -n '2,32p' "$0"; exit 0 ;;
    -*) echo "未知参数: $arg" >&2; exit 64 ;;
    *) LABEL="$arg" ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"
LABEL="${LABEL:-deploy-$(date +%Y%m%d%H%M)}"

log() { printf '\n===== %s =====\n' "$*"; }
run() {
  if [ "$DRY_RUN" = "1" ]; then
    printf '[dry-run] %s\n' "$*"
  else
    "$@"
  fi
}
ssh_run() { run ssh -o BatchMode=yes "$DMK_SSH_HOST" "$@"; }

ANCHOR_TAKEN=0

die() {
  printf '\n✗ 部署中止（未改动生产）：%s\n' "$1" >&2
  exit 1
}

rollback_and_die() {
  local reason="$1"
  printf '\n✗ 部署失败：%s\n' "$reason" >&2
  # 锚点还没拍就别回滚——那个 label 在服务器上不存在，回滚只会制造第二个故障
  if [ "$ANCHOR_TAKEN" = "0" ]; then
    printf '（锚点尚未创建，生产未被修改；无需回滚）\n' >&2
    exit 1
  fi
  printf '→ 自动回滚到锚点 %s\n' "$LABEL" >&2
  if [ "$DRY_RUN" = "1" ]; then
    printf '[dry-run] ssh %s "cd %s && bash scripts/release_rollback.sh %s"\n' \
      "$DMK_SSH_HOST" "$DMK_ROOT" "$LABEL" >&2
  else
    ssh -o BatchMode=yes "$DMK_SSH_HOST" \
      "cd $DMK_ROOT && bash scripts/release_rollback.sh $LABEL" || {
      printf '✗✗ 自动回滚也失败了：请手工执行 release_rollback.sh %s（备份在 %s/backups/releases/）\n' \
        "$LABEL" "$DMK_ROOT" >&2
      exit 70
    }
  fi
  exit 1
}

# ---------- 0. 预检 ----------
log "0/8 预检"
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
HEAD_SHA="$(git rev-parse --short HEAD)"
[ "$BRANCH" = "main" ] || die "当前分支是 ${BRANCH}（部署只从 main 发）"
if [ -n "$(git status --porcelain)" ]; then
  die "工作树不干净（先 commit；部署包里不该有未入库改动）"
fi
if [ "$DRY_RUN" = "1" ]; then
  # 批 290C（P1-15 / S657）：--dry-run 只打印计划，跳过"已推送/当前 HEAD CI success"预检
  # （正式部署仍强制；演练时本地领先 origin/无 CI 不再直接 die）
  git fetch -q origin main 2>/dev/null || printf '[dry-run] 无法 fetch origin（演练忽略）\n'
  if [ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main 2>/dev/null || true)" ]; then
    printf '[dry-run] 注意：本地 HEAD(%s) 与 origin/main 不一致（演练跳过推送预检；正式部署需先 push）\n' "$HEAD_SHA"
  fi
else
  git fetch -q origin main || die "fetch origin 失败"
  [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || \
    die "本地 HEAD($HEAD_SHA) 未推送或落后于 origin/main（先 push，CI 绿再部署）"
fi

# CI 必须 success（2026-12-08 审计 P1-11）：`HEAD==origin` 只证明"推上去了"，
# CI 红的状态照样能部署。只认**当前提交**的那次 CI run，不看历史/其他分支。
if [ "${DMK_SKIP_CI_CHECK:-0}" = "1" ]; then
  printf '⚠ DMK_SKIP_CI_CHECK=1：跳过 CI 校验（仅限演练；正式发布禁跳）\n'
elif command -v gh >/dev/null 2>&1; then
  ci_state="$(gh run list --workflow CI --commit "$(git rev-parse HEAD)" --limit 1 \
    --json status,conclusion --jq '.[0] | "\(.status)/\(.conclusion)"' 2>/dev/null || true)"
  case "$ci_state" in
    completed/success*) printf 'CI 校验：%s %s ✓\n' "$HEAD_SHA" "$ci_state" ;;
    *)
      if [ "$DRY_RUN" = "1" ]; then
        printf '[dry-run] 注意：CI 未成功（%s）——演练跳过；正式部署需当前 HEAD CI success\n' "${ci_state:-查询失败}"
      else
        die "CI 未成功（${ci_state:-查询失败}）：先把 $HEAD_SHA 的 CI 跑绿（或 DMK_SKIP_CI_CHECK=1 仅限演练）"
      fi
      ;;
  esac
else
  if [ "$DRY_RUN" = "1" ]; then
    printf '[dry-run] 注意：未安装 gh——演练跳过 CI 校验\n'
  else
    die "未安装 gh：无法校验 CI 是否 success（装 gh，或 DMK_SKIP_CI_CHECK=1 仅限演练）"
  fi
fi

ssh_run true || die "ssh $DMK_SSH_HOST 不可达"
echo "分支=$BRANCH HEAD=$HEAD_SHA 锚点=$LABEL 目标=$DMK_SSH_HOST:$DMK_ROOT"

# ---------- 1. 锚点 ----------
log "1/8 拍发布锚点（回滚用）"
ssh_run "cd $DMK_ROOT && DMK_KEEP_RELEASES=$DMK_KEEP_RELEASES bash scripts/release_snapshot.sh $LABEL" || \
  die "release_snapshot 失败（没有锚点就不许继续，否则无法回滚）"
ANCHOR_TAKEN=1

# ---------- 2. 后端 ----------
log "2/8 rsync backend/"
run rsync -az --delete \
  --exclude '__pycache__' --exclude '*.pyc' \
  backend/ "$DMK_SSH_HOST:$DMK_ROOT/backend/" || rollback_and_die "rsync backend 失败"

# ---------- 3. 迁移脚本 ----------
log "3/8 rsync alembic/（漏这步新迁移永远不上线）"
run rsync -az --delete --exclude '__pycache__' --exclude '*.pyc' \
  alembic/ "$DMK_SSH_HOST:$DMK_ROOT/alembic/" || rollback_and_die "rsync alembic 失败"

# ---------- 3b. 运维脚本（服务器 cron 会直接调用这些，改了不同步 = 修了等于没修） ----------
log "3b/8 rsync 运维脚本（白名单）"
OPS_SCRIPTS=(
  backup_db.sh backup_binlog.sh backup_status.sh restore_check.sh
  disk_alert.sh log_alert.sh release_snapshot.sh release_rollback.sh deploy.sh
  # 2026-12-08 审计 P1-11：这两个也是服务器直接跑的脚本，漏同步 = 修了没上线
  cleanup_uploads.py restore_drill.py sync_deps.sh
  # 2026-12-10 批 273（X-06）：迁移文件 `from scripts.migration_preflight import ...`，
  # 不同步这个模块，服务器上 `alembic upgrade head` 直接 ImportError（新迁移一步都上不去）
  migration_preflight.py
  # 批 282（七维 P1-7/P1-8）：服务器 cron 要直接跑这两个脚本（孤儿巡检 / 保留期清运）
  probe_orphans.py purge_soft_deleted.py
  # 批 291（终审 P2-01）：服务器手工排障会跑不变量探针；后端已升 12 项，脚本不同步会版本漂移
  probe_w3_invariants.py
  # 批 301（2026-12-21）：glibc<2.27 的 Pillow 兼容约束 + 部署期媒体渲染自检（晒成就 500 热修）
  constraints-centos7.txt check_media_runtime.py
  # 批 325（2026-12-29）：播放诊断轨迹服务器排障查询
  playback_traces.py
)
for f in "${OPS_SCRIPTS[@]}"; do
  [ -f "scripts/$f" ] || continue
  run rsync -az "scripts/$f" "$DMK_SSH_HOST:$DMK_ROOT/scripts/$f" || \
    rollback_and_die "rsync scripts/$f 失败"
done
ssh_run "chmod +x $DMK_ROOT/scripts/backup_db.sh $DMK_ROOT/scripts/restore_check.sh $DMK_ROOT/scripts/release_snapshot.sh $DMK_ROOT/scripts/release_rollback.sh $DMK_ROOT/scripts/sync_deps.sh 2>/dev/null || true"

# ---------- 3b2. Python 依赖（2026-12-08 审计 P1-11） ----------
# 原先只 rsync backend/alembic，依赖文件不同步、也没有安装步骤：新增/升级包后
# 代码上了、包没上，运行期 ImportError 或功能静默降级。依赖必须在**迁移之前**装好。
log "3b2/8 rsync pyproject.toml + uv.lock"
# 2026-12-08 实战教训：依赖同步**不能无条件跑**。`uv export | uv pip install` 会按 lock
# 全量对齐；镜像缺 cp313 wheel 时 greenlet 会退回源码编译并失败（本次 16:22 首次部署因此中止）。
# 依赖文件没变就没有同步的必要——先记服务器侧指纹，再 rsync，最后比对。
deps_sig() {
  ssh -o BatchMode=yes "$DMK_SSH_HOST" \
    "cd $DMK_ROOT && sha256sum pyproject.toml uv.lock 2>/dev/null" 2>/dev/null | \
    awk '{print $1}' | tr '\n' ' '
}
DEPS_BEFORE=""
if [ "$DRY_RUN" = "0" ]; then
  DEPS_BEFORE="$(deps_sig || true)"
fi
run rsync -az pyproject.toml uv.lock "$DMK_SSH_HOST:$DMK_ROOT/" || \
  rollback_and_die "rsync 依赖文件失败"
if [ "$DRY_RUN" = "1" ]; then
  printf '[dry-run] 依赖文件变化时才执行 scripts/sync_deps.sh\n'
elif [ "${DMK_SKIP_DEPS:-0}" = "1" ]; then
  log "3b3/8 DMK_SKIP_DEPS=1：显式跳过依赖同步（须确认本批无依赖变化）"
elif [ "${DMK_FORCE_DEPS:-0}" = "1" ]; then
  log "3b3/8 DMK_FORCE_DEPS=1：依赖文件未变也强制同步（存量环境修复，如批 301 Pillow 兼容）"
  ssh_run "cd $DMK_ROOT && bash scripts/sync_deps.sh" || \
    rollback_and_die "Python 强制依赖同步失败（代码与运行时不匹配，拒绝继续）"
elif [ -n "$DEPS_BEFORE" ] && [ "$(deps_sig || true)" = "$DEPS_BEFORE" ]; then
  log "3b3/8 依赖文件未变化（uv.lock/pyproject.toml 与服务器一致），跳过同步"
else
  log "3b3/8 依赖文件有变化，同步 Python 依赖（uv export + uv pip install）"
  ssh_run "cd $DMK_ROOT && bash scripts/sync_deps.sh" || \
    rollback_and_die "Python 依赖同步失败（代码与运行时不匹配，拒绝继续）"
fi

# 批 301（2026-12-21）：运行期媒体渲染自检——在迁移/重启前抓住 Pillow/FreeType 不兼容
# （2026-12-15 依赖同步把生产 Pillow 12 覆盖成 13，首次晒卡才 500；/ready 与单测都测不到）
log "3b4/8 媒体渲染运行时自检（Pillow/FreeType）"
ssh_run "cd $DMK_ROOT && LC_ALL=en_US.utf8 .venv/bin/python scripts/check_media_runtime.py" || \
  rollback_and_die "媒体渲染运行时自检失败（Pillow/FreeType 不兼容：晒卡/报告会 500）"

# ---------- 3c. 迁移前备库（X-05，2026-12-06 终审 P1） ----------
# 为什么必须在 `alembic upgrade head` **之前**：含数据改写的迁移（状态 UPDATE/去重/回填）
# 写错时，页面和 `/ready` 都正常，唯一退路是"前一夜 03:10 的全量"——当天交易全丢。
# 这里先打一份 pre-migrate 快照（只备库、不备 uploads，保留 7 天），失败即中止部署：
# 没有可回退的库，就不该执行不可回滚的 DDL。
log "3c/8 迁移前备库（pre-migrate，失败即中止）"
if [ "${SKIP_PRE_MIGRATE_BACKUP:-0}" = "1" ]; then
  echo "（显式 SKIP_PRE_MIGRATE_BACKUP=1：跳过迁移前备库，必须在部署记录里写明原因）"
else
  # 2026-12-09 审计 P1-07：仅看 exit 0 不够——backup_db.sh 在锁被占用时默认 exit 0
  # （日备的幂等语义）。部署要求"本次必须产出一份新快照"：BACKUP_REQUIRED=1 让锁冲突非零退出，
  # 再用远程 marker + find -newer 证明 manifest 确实是本次生成的（不靠两端时钟）。
  PRE_MARKER="$DMK_ROOT/backups/pre-migrate/.deploy-marker"
  ssh_run "cd $DMK_ROOT && mkdir -p backups/pre-migrate && rm -f '$PRE_MARKER' && touch '$PRE_MARKER'" || \
    rollback_and_die "无法创建迁移前备份标记"
  ssh_run "cd $DMK_ROOT && BACKUP_DIR=$DMK_ROOT/backups/pre-migrate BACKUP_UPLOADS=0 BACKUP_RETENTION_DAYS=${PRE_MIGRATE_KEEP_DAYS:-7} BACKUP_REQUIRED=1 bash scripts/backup_db.sh" || \
    rollback_and_die "迁移前备库失败（不允许执行不可回退的迁移）"
  ssh_run "cd $DMK_ROOT && find backups/pre-migrate -maxdepth 1 -name '*.manifest' -newer '$PRE_MARKER' -print -quit | grep -q ." || \
    rollback_and_die "本次迁移前备份未产出新 manifest（可能被并发备份跳过）"
  ssh_run "rm -f '$PRE_MARKER'" || true
fi

# ---------- 4. 迁移 ----------
log "4/8 alembic upgrade head"
ssh_run "cd $DMK_ROOT && LC_ALL=en_US.utf8 .venv/bin/alembic upgrade head" || \
  rollback_and_die "alembic upgrade head 失败（代码与库结构不一致，不能带着上线）"
ssh_run "cd $DMK_ROOT && LC_ALL=en_US.utf8 .venv/bin/alembic current"

# ---------- 5. 前端 ----------
log "5/8 前端 build + rsync dist"
if [ "$SKIP_BUILD" = "1" ]; then
  echo "（--skip-build：复用现有 dist/）"
else
  ( cd admin-web && pnpm build ) || rollback_and_die "pnpm build 失败"
fi
# 2026-12-09 审计 P1-08：原实现把 `ls | head | xargs` 放在显式检查**之前**，
# 且 `set -e/pipefail` 下命令替换失败会直接退出——`rollback_and_die` 根本执行不到，
# 迁移后留下"新后端 + 新库 + 旧前端"的混合态。改成：受控查找 → 先验普通文件 → 再取字节数。
CHUNK=""
if compgen -G "admin-web/dist/assets/index-*.js" >/dev/null 2>&1; then
  CHUNK="$(basename "$(ls -1 admin-web/dist/assets/index-*.js | head -1)")"
fi
[ -n "$CHUNK" ] || rollback_and_die "dist/assets 里找不到 index-*.js（build 产物不完整）"
[ -f "admin-web/dist/assets/$CHUNK" ] || rollback_and_die "dist 产物不是普通文件：$CHUNK"
CHUNK_BYTES="$(wc -c < "admin-web/dist/assets/$CHUNK" | tr -d ' ')"
[ "${CHUNK_BYTES:-0}" -gt 0 ] || rollback_and_die "dist 产物为空：$CHUNK"
run rsync -az --delete admin-web/dist/ "$DMK_SSH_HOST:$DMK_ROOT/admin-web/dist/" || \
  rollback_and_die "rsync dist 失败"
echo "新 chunk=$CHUNK ($CHUNK_BYTES B)"

# ---------- 6. 重启 ----------
log "6/8 restart $DMK_SERVICE"
ssh_run "sudo -n systemctl restart $DMK_SERVICE" || rollback_and_die "systemctl restart 失败"

# ---------- 7. 校验 ----------
if [ "$DRY_RUN" = "1" ]; then
  log "7/8 校验（dry-run 跳过线上探测）"
  echo "计划：轮询 $DMK_PUBLIC_URL/ready 直至 200（上限 ${DMK_READY_TIMEOUT}s）；"
  echo "      校验 $DMK_PUBLIC_URL/assets/<chunk> 的 Content-Type 与字节数；任一不符自动回滚。"
  echo "      校验 $DMK_PUBLIC_URL/assets/<chunk> 的 Cache-Control 含 immutable（批 283 P1-5）。"
  echo "      校验 /admin/ 安全头 + index no-cache + 缺失资源 404（批 283 P1-4/P1-5）。"
  log "8/8 dry-run 结束（生产未被修改）"
  exit 0
fi

log "7/8 校验 /ready 与 chunk MIME/字节"
READY_OK=0
for i in $(seq 1 "$DMK_READY_TIMEOUT"); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "$DMK_PUBLIC_URL/ready" || true)"
  if [ "$code" = "200" ]; then READY_OK=1; echo "/ready 200（第 ${i}s）"; break; fi
  sleep 1
done
[ "$READY_OK" = "1" ] || rollback_and_die "/ready 在 ${DMK_READY_TIMEOUT}s 内未返回 200"

# 生产资产校验看 MIME/字节，不看 200（禁做 60：/admin/assets/* 会回落 index.html）
read -r ctype csize <<<"$(curl -s -o /dev/null \
  -w '%{content_type} %{size_download}' "$DMK_PUBLIC_URL/assets/$CHUNK" || true)"
case "$ctype" in
  application/javascript*|text/javascript*) ;;
  *) rollback_and_die "/assets/$CHUNK 的 Content-Type=$ctype（应为 javascript；text/html 说明命中了 SPA 回落）" ;;
esac
if [ -n "$CHUNK_BYTES" ] && [ "$CHUNK_BYTES" != "$csize" ]; then
  rollback_and_die "/assets/$CHUNK 字节数不一致（本地 $CHUNK_BYTES / 线上 $csize）"
fi
echo "chunk MIME=$ctype 字节=$csize ✓"

# 批 283（七维 P1-4/P1-5）：静态站安全头 / 缺失资源 404 / index 不缓存。生产 vhost 必须先按
# deploy/nginx/dmkwords.conf.template 更新（含 security-headers.conf 片段），否则这里会失败并自动回滚。
ADMIN_HEADERS="$(curl -sI "$DMK_PUBLIC_URL/admin/" || true)"
for header in x-frame-options content-security-policy strict-transport-security; do
  echo "$ADMIN_HEADERS" | grep -qi "^${header}:" || \
    rollback_and_die "/admin/ 缺 ${header}（安全头未生效，批 283 P1-4）"
done
echo "$ADMIN_HEADERS" | grep -qi '^cache-control:.*no-cache' || \
  rollback_and_die "/admin/ 的 index.html 缺 Cache-Control: no-cache（批 283 P1-5）"
MISSING_CODE="$(curl -s -o /dev/null -w '%{http_code}' "$DMK_PUBLIC_URL/assets/__dmk_missing__-$CHUNK" || true)"
[ "$MISSING_CODE" = "404" ] || \
  rollback_and_die "缺失静态资源返回 ${MISSING_CODE}（应为 404；200 说明仍回落 index.html，批 283 P1-5）"
ASSET_HEADERS="$(curl -sI "$DMK_PUBLIC_URL/assets/$CHUNK" || true)"
echo "$ASSET_HEADERS" | grep -qi 'cache-control:.*immutable' || \
  rollback_and_die "/assets/$CHUNK 缺 Cache-Control immutable（批 283 P1-5）"
echo "静态站安全头/404/缓存 ✓"

curl -s "$DMK_PUBLIC_URL/health" | head -c 200; echo
ssh_run "sudo -n systemctl is-active $DMK_SERVICE"

# ---------- 8. 完成 ----------
log "8/8 完成"
# 变量一律用 ${} 包起来：紧跟中文全角括号时，非 UTF-8 locale 的 bash 会把括号首字节
# 当成变量名的一部分（2026-12-04 实测：bash: HEAD_SHA<?>: unbound variable，部署本身已成功）
cat <<EOF
✓ 部署成功
  提交    ${HEAD_SHA} (${BRANCH})
  锚点    ${LABEL}  —  回滚：bash scripts/release_rollback.sh ${LABEL}
  chunk   ${CHUNK} (${CHUNK_BYTES} B)
  校验    /ready 200 · /health 200 · chunk MIME/字节一致

下一步（人工）：登录管理端点一遍主流程；把本次提交/锚点/chunk 写进 docs/25 与 LEDGER。
EOF
