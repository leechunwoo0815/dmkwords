#!/usr/bin/env bash
# scripts/gate.sh — 全量质量门禁（宪法第八节）
# 用法：bash scripts/gate.sh full   退出码 0 才算完成
set -uo pipefail
cd "$(dirname "$0")/.."

# venv 注入（uv 标准 .venv）
if [ -d ".venv/bin" ]; then
  export PATH="$PWD/.venv/bin:$PATH"
fi

# --- v13 mkdir 教训终结（E-20260901-04）：日志自动归档，外部 mkdir/tee 从此不存在 ---
# 用法不变：bash scripts/gate.sh full；可选 GATE_LOG_NAME=批次名 自定义日志文件名
# （开发模型多次忘建目录 tee 白跑，提示词约束无效——流程性纪律一律进脚本，防呆设计）
GATE_LOG_DIR="gate-runs/$(date +%Y-%m-%d)"
GATE_LOG_FILE="${GATE_LOG_DIR}/gate-${GATE_LOG_NAME:-$(date +%H%M%S)}.log"
mkdir -p "$GATE_LOG_DIR"
exec > >(tee -a "$GATE_LOG_FILE") 2>&1
echo "[gate] 本轮日志自动归档: ${GATE_LOG_FILE}"

FAILED=0
step() {
  echo ""
  echo "===== [$1] $2 ====="
}

run() {
  if ! "$@"; then
    echo "✗ 门禁失败: $*"
    FAILED=1
  fi
}

skip() {
  echo "（跳过：$1）"
}

# 2026-10-12 审查 P2：缺件类问题必须判红（原先是静默 skip，删个目录就能让红线无声消失）
fail() {
  echo "✗ 门禁失败: $1"
  FAILED=1
}

# ---------------------------------------------------------------- 档位（2026-12-01）
# 为什么分档：全量门禁 ≈35–40 分钟（其中 pytest 单测 33 分钟），而 lint/架构关/检查器/
# 迁移一致性/前端 tsc/契约快照/交付完整性合计只需 **2–3 分钟**——今天实测两轮全量门禁
# 就是为了"811 行超红线""文档悬空""ruff format"这类 2 秒级问题各赔了 33 分钟。
#
#   bash scripts/gate.sh quick    # ≈60–90 秒：结构/契约/前端类型 + 治理快检（鉴权/响应模型/审计标签/死配置键）
#   bash scripts/gate.sh smart    # quick + 按改动选测试（import 反向索引 + 域映射 + 上次失败，≈1–5 分钟）
#   bash scripts/gate.sh impact   # quick + 显式域映射（历史档，smart 的超集兜底）
#   bash scripts/gate.sh full     # 九步全量（C 级改动 / 无 CI 时的收口）
#
# 纪律（2026-12-03 改造）：
#   ① 日常 = quick →（有后端行为变化）smart；
#   ② **推送由 CI 在云端跑 full（同一套脚本），部署以 CI 全绿为准**——本机不必背 33 分钟；
#   ③ 本机 full 只在 C 级（models/迁移/共享层/契约）或 CI 不可用时跑；
#   ④ full 启动前 quick 必须绿（33 分钟之前先把秒级问题杀掉）。
# 245 自检教训（2026-12-05）：门禁是**独占资源**——两个 full 叠跑会共用 `dmkwords_bdd`
# 互相清库，产出"11 scenarios failed"的假故障。这里用 flock 让第二个实例直接退出（退出码 75）。
LOCK_FILE=".gate.lock"
exec 9>"$LOCK_FILE"
if ! python3 -c "import fcntl; fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)" 2>/dev/null; then
  echo "✗ 已有另一个门禁在运行（$LOCK_FILE 被占用）——门禁是独占资源，等它结束再跑" >&2
  exit 75
fi

MODE="${1:-full}"
case "$MODE" in
  quick)  ENABLED="1 4 5 6 7 8 9" ;;
  smart)  ENABLED="1 4 5 6 7 8 9" ;;
  impact) ENABLED="1 4 5 6 7 8 9" ;;
  full)   ENABLED="1 2 3 4 5 6 7 7b 8 9" ;;
  *)
    echo "用法: bash scripts/gate.sh {quick|smart|impact|full}   （默认 full）"
    exit 2
    ;;
esac
enabled() { case " $ENABLED " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }
echo "[gate] 档位 = ${MODE}（启用步骤: ${ENABLED}）"

if enabled 1; then
step 1 "lint (ruff)"
run ruff check backend/ tests/ features/ scripts/
# W8-D15（2026-10-28 B4）：alembic/versions 是历史文件（147 条风格问题），全量 lint 不现实，
# 但**语法/未定义名/失效断言**这类"导入即炸"的错误必须拦——本批实测 0 条，可持续守住。
run ruff check alembic/versions/ --select E9,F63,F7,F82
run ruff format --check .

fi  # end step 1
# 2g 治理快检（2026-12-03）：这批判据都是秒级，却在 2026-12-03 两轮 full 的最后才暴露
#（鉴权白名单/响应模型基线/审计标签/死配置键）——前置到 quick，不再赔 33 分钟。
# full 档跳过（它的 pytest 已覆盖）；这些用例都标了 `no_db`，跳过 clean_db 的 TRUNCATE。
if [ "$MODE" != "full" ]; then
step 2g "治理快检（鉴权白名单 / 响应模型 / 审计标签 / 死配置键；秒级）"
run python -m pytest \
  tests/unit/test_admin_auth_coverage_20261031.py \
  tests/unit/test_b5_8b_admin_response_models_20261130.py \
  tests/unit/test_audit8_p3_admin_labels_20261022.py \
  tests/unit/test_review11_r11d2_20261026.py \
  "tests/unit/test_audit9_d_batch_20261024.py::test_every_seeded_config_key_has_a_reader" \
  -q --no-cov -p no:cacheprovider
fi

if enabled 2; then
step 2 "单测 + 覆盖率（真实 MySQL 同构环境，单次跑全量）"
# 2026-09-02 优化裁定（用户）：原 [2] 纯单测 + [7] 带覆盖率跑同一批测试两遍，
# 占门禁总时长 96%（550s+712s）且双轮内存高峰——合并为单次（-42% 总时长）；
# cov-fail-under 照常拦截；-x 快速失败语义随合并取消（门禁本就要看全貌）。
# --durations=20：输出 top 慢测试清单（纯观测，为后续并行化铺路）
# R11-e S3（2026-10-26）：单测数量基线守卫。原先只有 cov-fail-under（实测 91%），
# 删掉一批测试也照样绿。现在解析本次**收集数**（passed + skipped）并与
# scripts/gate_baseline.json 的下限比对：低于下限 = 测试被删/未被收集
# （如属预期删测，同步下调基线并在提交信息说明）。
# 2026-10-27 CI 实证：`test_media_health` 按运行机本地时钟在 UTC 凌晨走 skip 分支，
# 只数 `passed` 会让同一份代码在 CI 比本地少 1 → 必须用收集数（skip 也是被收集的）。
PYTEST_TMP=$(mktemp -t dmkwords-pytest-XXXXXX)
# B5-2（2026-11-27）：**并行跑**（pytest-xdist）。前置已由 `tests/db_env.py` 保证隔离——
# 每个 worker 一个独立测试库（`dmkwords_test_gwN`）+ 独立锁名后缀（`DMK_LOCK_SUFFIX=-gwN`，
# 因为 MySQL 命名锁是服务器级、不随库变）。实测 4 worker：全量 24 分钟（串行带覆盖率 88 分钟）。
# 可用 `PYTEST_WORKERS=8 scripts/gate.sh full` 临时调高；机器核少时调低（不影响正确性，只影响耗时）。
PYTEST_WORKERS=${PYTEST_WORKERS:-4}
# B5-6（2026-11-27）：**分支覆盖率开关**（默认关）。行覆盖率 91% 是既有基线，# 开分支是换口径（同一份代码会显得更低），不能直接替换门禁阈值；# 需要看"行走到了但分支没走"的死角时：`COVERAGE_BRANCH=1 bash scripts/gate.sh full`。
COV_BRANCH_FLAG=""
if [ "${COVERAGE_BRANCH:-0}" = "1" ]; then
  COV_BRANCH_FLAG="--cov-branch"
  echo "（B5-6：已开启分支覆盖率统计——口径与平时不同，仅用于诊断，不替代既有基线）"
fi
if ! python -m pytest tests/ -q --tb=short -rs -n "$PYTEST_WORKERS" --dist load $COV_BRANCH_FLAG \
  --cov=backend --cov-fail-under=90 \
  --cov-report=term-missing:skip-covered --durations=20 2>&1 | tee "$PYTEST_TMP"; then
  echo "✗ 门禁失败: pytest tests/"
  FAILED=1
fi
PASSED_COUNT=$(grep -oE '[0-9]+ passed' "$PYTEST_TMP" | tail -1 | grep -oE '[0-9]+' || true)
SKIPPED_COUNT=$(grep -oE '[0-9]+ skipped' "$PYTEST_TMP" | tail -1 | grep -oE '[0-9]+' || true)
SKIPPED_COUNT=${SKIPPED_COUNT:-0}
MIN_PASSED=$(python -c "import json;print(json.load(open('scripts/gate_baseline.json'))['min_passed'])" 2>/dev/null || true)
if [ -z "$MIN_PASSED" ]; then
  fail "单测数量基线读取失败（scripts/gate_baseline.json 缺失或格式错）"
elif [ -z "$PASSED_COUNT" ]; then
  fail "pytest 输出没有 passed 计数——无法核对单测数量基线"
else
  COLLECTED_COUNT=$((PASSED_COUNT + SKIPPED_COUNT))
  if [ "$COLLECTED_COUNT" -lt "$MIN_PASSED" ]; then
    fail "单测数量 ${COLLECTED_COUNT}（passed ${PASSED_COUNT} + skipped ${SKIPPED_COUNT}）< 基线 ${MIN_PASSED}（测试被删/未被收集；确属预期删测时同步下调基线并写明理由）"
  else
    echo "单测数量基线 OK：${COLLECTED_COUNT}（passed ${PASSED_COUNT} + skipped ${SKIPPED_COUNT}）>= ${MIN_PASSED}"
    # B5-1（2026-11-27）：**自动回写**基线（只升不降 + 相等不落盘）。
    # 手工维护让基线与实际收集数长期漂移（实测 1337 vs 1455 = 118 个空档，删 118 个测试照样绿）；
    # CI 侧 `git diff --exit-code -- scripts/gate_baseline.json` 保证基线只能来自一次真实门禁。
    run python scripts/gate_baseline_update.py "$COLLECTED_COUNT"
  fi
fi
# W8-D11（2026-10-28 B4）：skip 本身也要受约束——收集数不变时把用例改成 skip 不会红。
# 每个被跳过的文件必须在 gate_baseline.json 的 allowed_skips 登记理由。
run python scripts/gate_skip_audit.py "$PYTEST_TMP"
rm -f "$PYTEST_TMP"

fi  # end step 2
if enabled 3; then
step 3 "BDD (behave)"
run python -m behave features/ --no-capture -q

fi  # end step 3
if enabled 4; then
step 4 "架构关（含自证）"
# 第八轮审查 P1-10：先跑 `--self-test`（注入违例必须报得出来）再跑主流程——
# 原先只跑主流程，实测把 sqlite 禁令关掉后照样打印 `架构关 PASS`。
run python -m scripts.verify_architecture --self-test
run python -m scripts.verify_architecture

fi  # end step 4
if enabled 5; then
step 5 "契约与反假绿（**含检查器自证**）"
# W8-D10（2026-10-28 B4）：原有两个 `if [ -f scripts/verify_api_contract.py ]` /
# `check_model_consistency.py` 死分支——两个文件都不存在，每次门禁只打印 skip，
# 步骤名却宣称"契约"。能力已由 [6] `alembic check`（模型↔迁移一致）与 [8] 契约快照两检
# （OpenAPI + schema.d.ts）覆盖，故删除死分支，不在门禁里保留"永不启用"的名字。
# ---------------------------------------------------------------------------
# 检查器清单（**唯一来源**）：每个检查器都先跑 `--self-test` 再跑主流程。
# 第八轮审查 P1-10：原先只跑主流程，注释里写着"含 S1 注入自检"而**实际没传 --self-test**——
# 实测把 `?v=` 改坏 / 关掉 sqlite 禁令 / 让 R14 永远返回 [] / 把文档"文件存在性"改成
# `if False and ...`，gate 全部照样 PASS（"改了检查器没人知道"是本项目最贵的失败模式）。
# 本清单由 `scripts/check_gate_selftest.py` 机械校验：仓库里的检查器**要么在清单里、
# 要么在它的 NOT_IN_GATE 白名单里写明理由**——新增检查器忘了接进 gate 同样判红。
# ---------------------------------------------------------------------------
# 测试卫生两条：A 假绿断言（assert True/False 必须带注释）/ B 时间炸弹（测试里写死的近期未来绝对时间——
# 2026-09-20 实测 4 连红「开始时间必须在未来」，测试自己到期了；改相对时间或 ≥2050 远期哨兵）
# E-20260912-01 防复发：小程序数据面断链（wxml 读的顶层变量必须真的进过 data）
# A1-11（2026-10-09）：小程序**接线**两条——W1 `bind*/catch*` 指向的 handler 必须存在
# （P0-2 退款死按钮的漏网形状：wxml 有 bindtap、js 无该方法 → 点了毫无反应）；
# W2 插值类名必须能解析到样式（`banner-{{index % 3}}` 三变体从未定义 → 底色静默失效）。
# E-20260912-05 防复发：文档引用悬空（文件路径/接口/配置键/表名/函数名必须真实存在）
# E-20260912-09：RBAC 三方一致对账（宪法 §五.2 承诺项——声明/后端引用/前端引用）
# P1 #10（2026-10-15 大审查）：仪表盘待办卡的行**必须覆盖后端 admin_total 全部求和项**——
# 两侧各改各的就会假绿：卡片绿色「全部处理完毕」而同屏侧边栏徽标 >0（被掩盖的常是资金异常）。
# E-20260913：小程序风格基准（**R1–R16** 规则 + S1–S3 自证；含 R12 悬空类名 / R13 图标槽位 emoji/资产 /
# R14 WXML 注释与标签结构——注释写成 */ 会吞掉半页模板且报错行指向别处，IDE 才看得见。不能替代目视截图）
# fix44 R4（Q8 机化）：媒体纪律三条——M1 落盘单出口（只有 file_storage / Canvas.finish / save_jpeg
# 可写媒体文件）/ M2 破缓存单出口（`?v=` 只许出现在 file_utils.media_version）/ M3 清理脚本默认 dry-run。
# G6（docs/09）+ docs/15 §21.3：**文案 emoji 口径扩到管理端与后端导出**（R13d）——
# ① admin-web/src/**/*.{ts,tsx} 去注释后零 emoji；② backend/**/*.py 字符串字面量零 emoji
# （AST 判定、docstring 跳过）。排版字形（✓ ✕ ★ ☆ 等）白名单放行。
# 第九轮 D 批 N-6（2026-10-24）：**管理端「失败不许伪装成空/0」对等检查器**——
# 小程序侧早有 check_miniapp_wiring 的 W4，管理端一直没人管；本批首轮扫出 5 处只有 toast 的列表页。
# 第八轮审查 P2-69（2026-10-21）：**BDD 挂起基线守卫**——behave.ini 的 `~@draft` 让一行标签
# 就能把场景摘出门禁；本检查器把"哪些文件/场景被挂起 + 为什么"钉成基线（features/bdd_baseline.json），
# 挂起集合或活动面（features/scenarios/steps）与基线不一致即判红。
# 167 批（P2-1）：**主题令牌对账**——cssVars() 定义集 ↔ CSS/TSX `var()` 使用集；
# 零消费（图表色板契约除外）或使用未定义均判红，防止"注入了但没人用"。
CHECKER_CMDS=(
  "python -m scripts.check_fake_assertions"
  "python -m scripts.check_bdd_baseline"
  "python scripts/check_miniapp_bindings.py"
  "python scripts/check_miniapp_wiring.py"
  "python -m scripts.check_docs_code_alignment"
  "python -m scripts.check_rbac_consistency"
  "python scripts/check_admin_todo_rows.py"
  "python scripts/check_miniapp_style.py"
  "python scripts/check_media_discipline.py"
  "python scripts/check_copy_emoji.py"
  "python scripts/check_admin_failure_states.py"
  "python scripts/check_theme_tokens.py"
  "python -m scripts.check_gate_selftest"
  # B5-9（2026-11-27）：错误记忆库「滚动最新 10 条」恒等式 + LEDGER 教训行必须入库
  "python scripts/check_error_memory.py"
  # B5-3（2026-11-27）：前端行数检查（>800 判红、>700 预警；排除自动生成的 schema.d.ts）
  "python scripts/check_frontend_size.py"
  # R11（2026-11-30）：测试清单按 nodeid 判缺——「删 3 条 + 下调基线」这条绕过路径的封口
  "python scripts/check_test_inventory.py"
  # 2026-12-08 审计 P1-01/P1-02：identity 域锁序守卫
  # （直接 with_for_update 只许减少；下游锁必须在 Child 之后）
  "python scripts/check_lock_order.py"
  # S3（2026-12-01）：退款发起按钮必须走「操作列门禁矩阵」（押金单已退仍可点退款的复发面）
  "python scripts/check_refund_action_gate.py"
  # B-37（2026-12-05 复审批）：列表响应头必须进契约（15 处 stamp_list_meta 与 OpenAPI 双向对账）
  "python scripts/check_list_meta_contract.py"
  # X-01（2026-12-06 终审 P0）：仓库里不许再出现已泄露口令；.env/私钥不得被跟踪
  "python scripts/check_secret_leaks.py"
  # B5-8b（2026-11-30）：管理端 `/api/admin/**` 的 200 响应必须是真形状模型（二进制端点进豁免清单）
  "python scripts/check_admin_response_models.py"
  # 第两百批（2026-11-30）：小程序**主包体积**闸——重烤头像/勋章后忘瘦身会把主包顶过 2048KB
  # （E-20260915 已犯过一次；第两百批又犯过一次，故入闸）
  "python scripts/optimize_miniapp_icons.py"
)
for checker_cmd in "${CHECKER_CMDS[@]}"; do
  run $checker_cmd --self-test
  run $checker_cmd
done

fi  # end step 5
if enabled 6; then
step 6 "数据库迁移一致性"
if ls alembic/versions/*.py >/dev/null 2>&1; then
  run alembic upgrade head
  run alembic check
  # 批 282（七维 P1-7）：孤儿巡检入闸——只读、阈值 0。没有外键的库，跨表完整性只能靠
  # 写入口 + 巡检；不进门禁就等于"孤儿静默累积"（dev 实测曾有 5 条）。
  run python scripts/probe_orphans.py
else
  # 第八轮审查 P1-10 ④：**空目录判红**。原先是静默 skip——删掉迁移文件就能让
  # "迁移一致性"这条红线无声消失（本项目已有 37 个迁移，空目录只可能是事故）。
  fail "alembic/versions 为空——迁移目录缺失或被清空（不许静默跳过）"
fi

fi  # end step 6
if enabled 7; then
step 7 "前端类型检查与单测（tsc + node:test）"
if [ -f "admin-web/node_modules/.bin/tsc" ]; then
  run bash -c "cd admin-web && pnpm exec tsc --noEmit"
  # 170 批：前端纯函数判据（Gauge 阈值 / 动态页面标题）用 Node 内置 test + 类型剥离，
  # 零新依赖；随 gate 与 CI 一起跑，避免"单测只在我机器上跑过"。
  run bash -c "cd admin-web && pnpm test:ui"
elif [ -n "${CI:-}" ]; then
  fail "CI 环境缺 admin-web 依赖（node_modules/.bin/tsc 不存在）——pnpm install 后重跑"
else
  # 2026-10-12 审查 P2：**本地缺件也判红**。原先是静默 skip——删掉 node_modules 或契约快照
  # 就能让"tsc 0 错误 / API 类型禁手写"两条红线无声消失（而 CI 装着依赖照样绿，正好掩盖本地这次跳过）。
  # 逃生口是显式的：`SKIP_FRONTEND_CHECKS=1`（须在门禁日志里留痕）。
  if [ "${SKIP_FRONTEND_CHECKS:-0}" = "1" ]; then
    skip "显式 SKIP_FRONTEND_CHECKS=1（本地临时跳过 tsc，不得用于交付）"
  else
    fail "admin-web 未安装依赖（node_modules/.bin/tsc 不存在）——请 pnpm install；如确需临时跳过：SKIP_FRONTEND_CHECKS=1"
  fi
fi

fi  # end step 7
if enabled 7b; then
step 7b "前端生产构建（vite build；S2：产物与源码不许漂移）"
# R11-e S2（2026-10-26）：门禁与 CI 原先都只跑 tsc、**不跑生产构建**——源码改了而 dist 未重建
# 也能全绿（第十一轮实测 dist 落后 37 个源文件）。CI 走同一个 gate.sh，故此处一处收口两处生效。
if [ -f "admin-web/node_modules/.bin/vite" ]; then
  run bash -c "cd admin-web && pnpm build"
elif [ -n "${CI:-}" ]; then
  fail "CI 环境缺 admin-web 依赖（node_modules/.bin/vite 不存在）——pnpm install 后重跑"
elif [ "${SKIP_FRONTEND_CHECKS:-0}" = "1" ]; then
  skip "显式 SKIP_FRONTEND_CHECKS=1（本地临时跳过 vite build，不得用于交付）"
else
  fail "admin-web 未安装依赖（node_modules/.bin/vite 不存在）——请 pnpm install"
fi

fi  # end step 7b
if enabled 8; then
step 8 "契约快照检查（T27：破坏性变更必须改代码+更新快照两步显形）"
if [ -f "docs/api/openapi.json" ]; then
  run python scripts/export_openapi.py --check
  # fix44 R2（Q10 治根）：T27 原先只管后端快照，**不管前端类型产物** src/api/schema.d.ts
  # （docs/18 §五 曾写"漏 pnpm gen:api → gate[8] diff 红"，实际不红——职责空白已补）。
  # 契约源统一为快照（不再直连 8002），逐字节比对，无服务也能进 CI。
  if [ -f "admin-web/node_modules/.bin/openapi-typescript" ]; then
    run bash -c "cd admin-web && pnpm gen:api --check"
  elif [ -n "${CI:-}" ]; then
    # P3 门禁族（2026-10-22 第一百一十四批）：[7] 步有 CI 硬失败分支、[8] 步原先**没有**——
    # CI 里缺依赖会走逃生口静默 skip（前端类型产物比对凭空消失，与 [7] 步同一红线）。
    fail "CI 环境缺 admin-web 依赖（node_modules/.bin/openapi-typescript 不存在）——pnpm install 后重跑"
  elif [ "${SKIP_FRONTEND_CHECKS:-0}" = "1" ]; then
    skip "显式 SKIP_FRONTEND_CHECKS=1（本地临时跳过前端类型产物比对）"
  else
    fail "admin-web 未安装依赖（node_modules/.bin/openapi-typescript 不存在）——请 pnpm install"
  fi
else
  fail "契约快照未导出（docs/api/openapi.json 不存在）——请 python -m scripts.export_openapi"
fi

fi  # end step 8
if enabled 9; then
step 9 "交付完整性检查（E-20260903-03 起源；G1 起扩为全仓 untracked 判红）"
# 仅本地有效（CI checkout 工作区天然干净）；工作区出现 untracked 文件 = 文件本体没入库，
# 硬失败（机械可判定，防呆原则）。**2026-09-23（G1）扩面**：原只扫 外部专家意见/docs/error_list，
# 于是漏掉了 scripts/gen_demo_progress_report.py——它是 seed_wm11_demo 的 **import 依赖**
# （别人 clone 后 dev.sh restart 会抛 ImportError），却因为不在那三个目录而一路绿灯。
# 现在改为：**任何 untracked 都判红**，白名单只有工具产物 .zcodeignore。
# quotepath 假阴性防呆：git 默认对中文路径输出八进制转义（E-20260903-03 同款坑，
# 专家三批复核时实测中招）——关闭 quotepath 转义后中文路径才可匹配
# P3 门禁族（2026-10-22 第一百一十四批）：**git 不可用必须判红**——
# 原先 `git status | grep ... || true` 把"git 报错"和"没有 untracked"压成同一种结果
# （都得到空串 → 照印 PASS），交付完整性会在 git 坏掉时静默失效。
if ! git rev-parse --is-inside-work-tree > /dev/null 2>&1; then
  echo "✗ 交付完整性无法执行：当前不是 git 工作树（或 git 不可用）——不许静默 PASS"
  FAILED=1
else
  GIT_STATUS_OUT=$(git -c core.quotepath=false status --porcelain 2>&1) || {
    echo "✗ git status 执行失败（交付完整性检查无法完成）："
    echo "$GIT_STATUS_OUT"
    FAILED=1
    GIT_STATUS_OUT=""
  }
  UNTRACKED_OTHERS=$(printf '%s\n' "$GIT_STATUS_OUT" | grep '^??' | grep -vE '^\?\? \.zcodeignore$' || true)
  # W8-D17（2026-10-28 B4）：`git status --porcelain` 看不见被 .gitignore 命中的文件——
  # E-20260903-03 的变体（把"运行时必需的文件"写进 ignore，clone 后跑不起来但门禁照绿）。
  # 判据：源码目录内**被忽略**的文件必须为空；工具产物与微信开发者工具的本机私有配置除外。
  IGNORED_SRC=$(git -c core.quotepath=false status --porcelain --ignored 2>/dev/null \
    | grep '^!!' | sed 's/^!! //' \
    | grep -E '^(backend|miniapp|admin-web/src|scripts|alembic|features|tests)/' \
    | grep -vE '(__pycache__|\.pytest_cache|\.DS_Store|\.pyc$|node_modules|/dist/|/uploads/|\.dev-logs|project\.private\.config\.json)' \
    || true)
  if [ -n "$IGNORED_SRC" ]; then
    echo "✗ 源码目录内有被 .gitignore 命中的文件（clone 后缺失 → 门禁/运行会坏）："
    echo "$IGNORED_SRC"
    echo "  确属工具产物请加进本步白名单并说明理由；源码/种子依赖必须入库"
    FAILED=1
  fi
  if [ -n "$UNTRACKED_OTHERS" ]; then
    echo "✗ 工作区存在未入库文件（先 git add 或显式忽略；seed 依赖/文档引用的文件尤其不能留）："
    echo "$UNTRACKED_OTHERS"
    FAILED=1
  elif [ "$FAILED" -eq 0 ]; then
    echo "交付完整性 PASS：工作区零 untracked（白名单 .zcodeignore）+ 源码目录零 ignored ✓"
  fi
fi

sleep 0.3  # E-20260901-04：等 tee 落盘再退出（防日志末行截断）
echo ""
# E-20260903-04 三犯史：①漏恢复 ②加提醒行 ③提醒行仍漏（2026-09-05）——
# 证明"靠人记得"必败，裁量修正为全自动：检测到本地 dev 环境存活（8002 健康
# 或 .dev-logs 存在）即自动 dev.sh restart（重启加载最新代码+双 seed 恢复）；
# CI/无 dev 环境自动跳过，gate 纯验收语义保持。含后端改动批次由 restart 兜住
# （E-20260905-01：start 幂等跳过=旧代码继续跑）
#
# ---------------------------------------------------------------- impact 档：受影响域定向测试
# 选择口径：**显式文件映射表**（不用 `-k` 关键词——实测 "order or refund ..." 会命中 1/4 套件，
# 等于半个全量，既不快也不可预测）。表里每个域 5–9 个文件，是**该域主链与回归**的稳定落点；
# strictly 说 impact ≠ full：批次末/推送前仍必须 full。
if [ "$MODE" = "impact" ]; then
  step i "受影响域定向测试（显式域→测试文件映射；不覆盖率门槛）"
  CHANGED="$( { git diff --name-only HEAD 2>/dev/null; git ls-files --others --exclude-standard 2>/dev/null; } | sort -u )"
  FILES=""
  SHARED=0
  for f in $CHANGED; do
    case "$f" in
      backend/domain/identity/*)
        FILES="$FILES tests/unit/test_wm10_state_machines.py tests/unit/test_wm10_transfer_refund.py"
        FILES="$FILES tests/unit/test_p0_t7_refund_order.py tests/unit/test_p0_money_20261009.py"
        FILES="$FILES tests/unit/test_s1_refund_center_count_source_20261201.py"
        FILES="$FILES tests/unit/test_s2_order_actions_timeline_20261201.py"
        FILES="$FILES tests/unit/test_e2e_chains_20261201.py" ;;
      backend/domain/billing/*)
        FILES="$FILES tests/unit/test_p0_money_20261009.py tests/unit/test_wm4_deposit.py tests/unit/test_p0b2_t12_deposit_guard.py" ;;
      backend/domain/circulation/*)
        FILES="$FILES tests/unit/test_audit4_fix3_20261017.py tests/unit/test_audit4_p2_batch3_20261017.py" ;;
      backend/domain/activity/*)
        FILES="$FILES tests/unit/test_wm9_activity.py" ;;
      backend/domain/admin/*)
        FILES="$FILES tests/unit/test_wm13_admin_inbox.py tests/unit/test_p0_fix20_c.py" ;;
      backend/domain/catalog/*)
        FILES="$FILES tests/unit/test_import_isbn_normalize_20261130.py tests/unit/test_ops_efficiency_20261130.py" ;;
      backend/domain/growth/*)
        FILES="$FILES tests/unit/test_wm7_growth.py" ;;
      backend/domain/reading*)
        FILES="$FILES tests/unit/test_card_render_determinism_20261130.py tests/unit/test_avatar_library_20261130.py" ;;
      backend/*|alembic/*|scripts/*) SHARED=1 ;;
      *) ;;
    esac
  done
  if [ "$SHARED" = "1" ]; then
    echo "⚠ 改动含共享层（backend/ 根、alembic、scripts）：本档**不**自动退回全量（那会把 5 分钟变成 40 分钟）；"
    echo "   共享层改动请在批次末用 \`bash scripts/gate.sh full\` 收口。"
  fi
  # 去重
  FILES=$(printf '%s\n' $FILES | sort -u | tr '\n' ' ')
  if [ -z "${FILES// /}" ]; then
    echo "（未命中任何域的测试映射：改动可能只在文档/前端/门禁自身，quick 部分已覆盖）"
  else
    echo "受影响测试文件:"
    for tf in $FILES; do
      if [ ! -f "$tf" ]; then
        fail "域映射里的测试文件不存在：$tf（映射表悬空）"
      fi
    done
    printf '  %s\n' $FILES
    run python -m pytest $FILES -q --tb=short -rs -n "${PYTEST_WORKERS:-4}" --dist load --no-cov
  fi
fi

# ---------------------------------------------------------------- smart 档：按改动选测试（2026-12-03）
# 选择口径见 scripts/select_tests.py + scripts/test_impact.json：
#   import 反向索引（距离≤2）+ 域显式映射 + 上次失败；共享层命中"全量红线"直接要求 full。
# 这是**快**的一档：不替代 full；推送后 CI 跑 full，部署以 CI 绿为准。
if [ "$MODE" = "smart" ]; then
  step s "smart 选择（import 图 + 域映射 + 上次失败；不覆盖率）"
  SMART_JSON=$(mktemp -t dmkwords-smart-XXXXXX)
  python scripts/select_tests.py --json > "$SMART_JSON"
  SEL_MODE=$(python -c "import json,sys;print(json.load(open('$SMART_JSON'))['mode'])" 2>/dev/null || echo error)
  if [ "$SEL_MODE" = "full" ]; then
    fail "改动命中全量红线（models/迁移/共享层/契约等）——请跑 full，或推送交给 CI"
  elif [ "$SEL_MODE" = "error" ]; then
    fail "smart 选择器执行失败（见上）"
  elif [ "$SEL_MODE" = "none" ]; then
    echo "（没有匹配到单测：文档/前端样式类改动，quick 已覆盖）"
  else
    python -c "
import json
d = json.load(open('$SMART_JSON'))
print(f\"选中 {d['tests']}/{d['total_test_files']} 个测试文件：\")
for f in d['files']:
    print('  ' + f)
if d.get('last_failed_files'):
    print('  上次失败：' + ', '.join(d['last_failed_files']))
"
    run python scripts/select_tests.py --run
    BDD_FILES=$(python -c "import json;print(' '.join(json.load(open('$SMART_JSON')).get('bdd', [])))")
    if [ -n "${BDD_FILES// /}" ]; then
      echo "受影响 BDD: $BDD_FILES"
      run python -m behave $BDD_FILES --no-capture -q
    fi
  fi
  rm -f "$SMART_JSON"
fi

# R11-e S4（2026-10-26）：恢复后**必须跑 check_demo_baseline**。原先只看 restart 退出码，
# 于是"现场已自动恢复 ✓"可能在库被清空/seed 未回填时照印（docs/19 记录过同族事故）。
if curl -sf -m 2 http://localhost:8002/health > /dev/null 2>&1 || [ -d ".dev-logs" ]; then
  echo "----- 检测到本地 dev 环境，自动恢复现场（dev.sh restart：重启后端+双 seed） -----"
  if bash scripts/dev.sh restart >> "$GATE_LOG_FILE" 2>&1; then
    if python scripts/check_demo_baseline.py >> "$GATE_LOG_FILE" 2>&1; then
      echo "----- 现场已自动恢复 ✓（演示基线 PASS） -----"
    else
      echo "✗ 现场已恢复但演示基线 FAIL——见 $GATE_LOG_FILE 的 check_demo_baseline 段"
      FAILED=1
    fi
  else
    # B8（2026-10-28）：恢复失败必须判红——原先只 warning，门禁可在"现场没恢复"时照印 PASS。
    echo "✗ 自动恢复失败（dev.sh restart 退出非 0）——请手动执行: bash scripts/dev.sh restart"
    FAILED=1
  fi
else
  echo "⚠ 业务表已被门禁清空——如需演示/目视请执行: bash scripts/dev.sh restart （重启加载最新代码+双 seed 恢复）"
fi

sleep 0.3
echo ""
if [ "$FAILED" -eq 0 ]; then
  echo "===== 门禁 PASS（档位 ${MODE}，退出码 0） ====="
  exit 0
else
  echo "===== 门禁 FAIL（档位 ${MODE}） ====="
  exit 1
fi

fi  # end step 9