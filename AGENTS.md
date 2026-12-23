# AGENTS.md — DmkWords 工作区规则

> 本文件随工作区自动注入每个会话。项目宪法是 `CLAUDE.md`（最高法律）；本文件只管"项目速览 + 开工流程 + 协作纪律 + 记忆衔接"。

## 项目速览

DmkWords 少儿英语分级阅读系统：微信小程序家长端（`miniapp/`，原生 WXML/WXSS/JS）+ 管理后台（`admin-web/`，React 18 + TS + Vite + AntD，三主题令牌见 `docs/32-主题模板复用指南-20261104.md`）+ 后端 API（`backend/`，FastAPI + SQLAlchemy 9 域：admin / identity / catalog / circulation / billing / reading / growth / activity / reading_circle）。测试即规格：`features/`（behave 中文 Gherkin）+ `tests/`（pytest，真实 MySQL 链路）。

常用命令：
- 开发环境：`bash scripts/dev.sh`（MySQL + 后端 :8002 + 管理端 :5173）；`bash scripts/dev.sh status|stop|restart`
- 门禁：`bash scripts/gate.sh quick|smart|impact|full`（独占锁，勿并发；`full` 仅在 C 级/无 CI 时本机跑，推送后 CI 自动跑 full）
- 定向检查：`.venv/bin/ruff check <path>`、`.venv/bin/pytest tests/unit/<file> -q`、`node scripts/miniapp_selftest.js`、`pnpm --dir admin-web test:ui`、`pnpm --dir admin-web build`
- 部署/回滚（仅用户明确授权后）：`bash scripts/deploy.sh <anchor>`、`bash scripts/release_rollback.sh <anchor>`；部署前要求 `HEAD == origin/main` 且 CI 全绿

## 开工必读（每次会话第一步，不可跳过）

1. 读 `docs/项目交接-20260824.md`（最新交接卡 **v217.6.27**：当前状态 / **§接手 5 分钟自检** / 门禁四档 / 环境与常用命令 / **§服务器依赖** / **§数据与证据保护区** / 待办 / 69 条禁做 / 证据）——**恢复口令即指向此文件**；`docs/legacy-attic/` 内全部为历史归档
   - 判断"某份文档还算不算数"时，先看 **`docs/README.md`（文档索引与状态标签：现行 / 历史 / 已取代）**
2. 读 `CLAUDE.md`（项目宪法 v1.5.3，最高法律——**§六「专家审查意见先评估后动手」与 DoD 第 2 条"门禁后现场恢复"为换模型高频翻车点**，细则 `docs/19-门禁后现场恢复手册.md`：gate/pytest 后必须 `dev.sh restart` + 三项核验，禁止单跑 seed）
3. 读 `docs/LEDGER.md`（模块台账，唯一事实源：谁在什么状态）
4. 涉及资金/借阅/状态机的任务：先读 `CLAUDE.md` 对应铁律 + `docs/billing-circulation模式手册.md`
5. **动手前跑一次** `bash scripts/gate.sh quick`（结构/契约/前端类型/文档一致性快检，约 1–2 分钟）：代码+契约+文档三面一致且环境健康；**不绿先修环境**，
   且**quick 不绿不许开 full**（full 耗时长，按 `CLAUDE.md §八` 节奏走）
6. 用户报 bug 时：先读 `error_list/错误记忆库-全项目-*.md` 的 **§零「滚动最新 10 条」**（库内容很大，只读这一节，命中任务再翻对应小节；LEDGER 写着「教训/根因」却未入库会被 `check_error_memory` 判红）

## 协作纪律（用户铁律）

- 中文回复；代码/标识符/提交信息英文；直接给结论不奉承
- **诚实第一**：不编造、不美化、未验证就明说；测试失败如实报，禁止弱化断言/删测绕过
- **模块交付制**：每模块 = 后端 + 前端 + `bash scripts/gate.sh` exit 0（贴原始输出）+ 手册步骤（`docs/04`）+ LEDGER 更新；用户手动验收通过才算交付
- 完整性排查：先枚举全量再逐项比对，不准遗漏
- 最小改动；不顺便重构；需求模糊先问
- 不主动 commit/push；破坏性操作先说明影响等确认
- 环境：macOS/zsh，Node 用 pnpm，Python 用 uv（.venv 已就绪），MySQL 走 OrbStack 容器 dmkwords-mysql:3306
- **文档先行（宪法 v1.5.2，甲方强制令）**：功能/缺陷/口径变更一律"先改文档（PRD/任务包/docs/features）→ 再动代码"；判据 = 本批 diff 里代码改动必须伴随文档改动（纯样式/文案微调除外，且须在简报里明说）
- 改完代码先用**分档门禁**：`bash scripts/gate.sh quick`（结构/契约/前端类型/交付完整性 + **治理快检**）→ 必绿；有后端行为变化再 `bash scripts/gate.sh smart`（按改动选测试，口径 `scripts/test_impact.json`；命中全量红线会拒跑并要求 full）。**推送后由 CI 在云端跑 full（同一套 gate.sh），部署以 CI 全绿为准**；本机 full 只在 C 级/无 CI 时跑，且启动前 quick 必须绿。低配机器 `PYTEST_WORKERS=2`。跑不了明说"未验证"
- **门禁分级一律以 `CLAUDE.md §八` 现行文本为准**（不在本文件复述细则——复述必漂移：D 级「攒批合并推」已于 2026-11-06 改为「可单独推，CI 只跑 docs 轻量检查」）。改代码按 A/B/C 级走定向判据；全量 `gate.sh` 按簇末节奏，不要每次小改都跑
- 用脚本批量改文件后必须 grep 验证落盘（历史事故：脚本中途断言失败导致端点丢失两天）

## 关键约束与坑

- **架构边界**：后端按 9 域分层，跨层/导入规则由门禁 `scripts/verify_architecture.py` 把关；资金/借阅/状态机改动前先读 `CLAUDE.md` 铁律与 `docs/billing-circulation模式手册.md`
- **门禁独占**：`gate.sh` 用 `flock` 互斥，禁止并发跑；gate/pytest 后按 `docs/19-门禁后现场恢复手册.md` 恢复现场（`dev.sh restart` + 核验，禁止单跑 seed）
- **生产 CentOS 7 兼容**：glibc 2.17 / FreeType 2.8；`scripts/constraints-centos7.txt` 锁定 `pillow==12.0.0`，`scripts/sync_deps.sh` 在 glibc<2.27 时自动加 `--overrides`/`--only-binary pillow`，勿删除或绕过；部署期 `scripts/check_media_runtime.py` 自检真实字体渲染
- **小程序**：改动后跑 `node scripts/miniapp_selftest.js`；打包/上传/提审/发布必须用户明确授权；新页面/组件注意 `app.json` 与 `scripts/check_miniapp_wiring.py` 绑定检查
- **敏感数据**：不读/不打印 `.env`、私钥、令牌；外部专家审查报告原文不入仓；生产密码/口令/私钥不得入库
- **红线条目**：X-01 保持 OPEN（禁止写已关闭）；支付通道关闭；正式运营前清空演示数据；不弱化断言/删测绕过；禁 `git push --force`、`git reset --hard`、`rm -rf` 除非用户逐字明确要求

## 记忆衔接

- 跨会话记忆 = `docs/项目交接-20260824.md`（事实源）+ `docs/LEDGER.md`（进度）+ `error_list`（教训）+ git log
- **接手自检**：读完上面四份 → `dev.sh status` → `gate.sh quick` 全绿 = 接对了；任一步红先修环境再动业务
- 重大节点（模块交付/事故修复/方向变更）要更新交接卡或 LEDGER，让下一个会话零成本恢复
- 手动验收状态在 LEDGER：MANUAL_TEST = 等用户测；ACCEPTED = 用户已确认
