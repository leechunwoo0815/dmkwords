#!/usr/bin/env bash
# ============================================================
# DmkWords 当前状态一条命令打印（X-13，2026-12-06 终审 P1）
#
# 为什么需要：终审发现交接卡里"生产版本/迁移头/回滚锚点"三处互相矛盾
# （L9 `pre-243` vs L21 `pre-247`；§常用命令仍写 `pre-235`/`d2f4a6c8e0b1`），
# 照卡回滚会把旧代码放到新库上（`operation_slots` 已建）→ 二次事故。
# 现在"当前是什么版本"不再靠人抄文档，跑这一条命令即可。
#
# 用法:
#   bash scripts/print_state.sh          # 本地 + 仓库状态
#   bash scripts/print_state.sh --prod   # 追加查生产（ssh ecs；只读命令）
# ============================================================

set -Eeuo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

DMK_SSH_HOST="${DMK_SSH_HOST:-ecs}"
DMK_ROOT="${DMK_ROOT:-/opt/dmkwords}"
PROD=0
[ "${1:-}" = "--prod" ] && PROD=1

line() { printf '%-22s %s\n' "$1" "$2"; }

line "本地分支" "$(git rev-parse --abbrev-ref HEAD)"
line "本地 HEAD" "$(git rev-parse --short HEAD) $(git log -1 --format=%s)"
line "工作树" "$(if [ -z "$(git status --porcelain)" ]; then echo '干净'; else echo "有 $(git status --porcelain | wc -l | tr -d ' ') 处未提交改动"; fi)"
if git rev-parse --verify -q origin/main >/dev/null; then
  line "origin/main" "$(git rev-parse --short origin/main) $(git log -1 --format=%s origin/main)"
  if [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ]; then
    line "与远程" "一致"
  else
    line "与远程" "不一致（未推送或落后：部署脚本会拒跑）"
  fi
fi

# 迁移头：以 Alembic 的 heads 为准（唯一事实源），不抄文档
if [ -x ".venv/bin/alembic" ]; then
  line "迁移头" "$(.venv/bin/alembic heads 2>/dev/null | sed -E 's/ \(head\)//' | tr '\n' ' ')"
else
  line "迁移头" "（.venv/bin/alembic 不存在）"
fi
line "最新迁移文件" "$(ls -1t alembic/versions/*.py 2>/dev/null | head -1 | xargs -r basename)"

if [ -f tests/test_inventory.json ]; then
  line "用例清单" "$(python3 -c 'import json;print(json.load(open("tests/test_inventory.json"))["count"])' 2>/dev/null || echo '读不出') 条"
fi
if [ -f scripts/gate_baseline.json ]; then
  line "门禁基线 min_passed" "$(python3 -c 'import json;print(json.load(open("scripts/gate_baseline.json")).get("min_passed"))' 2>/dev/null || echo '读不出')"
fi

if [ "$PROD" = "1" ]; then
  echo
  echo "===== 生产（${DMK_SSH_HOST}:${DMK_ROOT}；只读）====="
  ssh -o BatchMode=yes "$DMK_SSH_HOST" "
    set -e
    cd $DMK_ROOT
    printf '%-22s %s\n' '生产 HEAD' \"\$(git rev-parse --short HEAD 2>/dev/null || echo '(非 git 工作树)') \$(git log -1 --format=%s 2>/dev/null || true)\"
    printf '%-22s %s\n' '生产迁移头' \"\$(LC_ALL=en_US.utf8 .venv/bin/alembic heads 2>/dev/null | sed -E 's/ \\(head\\)//' | tr '\n' ' ')\"
    printf '%-22s %s\n' '发布锚点（最近 5）' \"\$(ls -1dt backups/releases/*/ 2>/dev/null | head -5 | xargs -r -n1 basename | tr '\n' ' ')\"
    printf '%-22s %s\n' '前端 chunk' \"\$(ls -1 admin-web/dist/assets/index-*.js 2>/dev/null | head -1 | xargs -r basename)\"
    printf '%-22s %s\n' 'pre-migrate 备份' \"\$(ls -1t backups/pre-migrate/*.sql.gz 2>/dev/null | head -1 | xargs -r basename || echo '(无)')\"
  "
fi
