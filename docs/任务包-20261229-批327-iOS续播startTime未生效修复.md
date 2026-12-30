# 批 327：iPhone 0.1.48 所有续播失效修复（iOS startTime 未生效 → 静音等待 + 落位后补 seek + 确认后放音）

> 日期：2026-12-29｜批次：第三百二十七批｜验收关联：S818R（整改后重验）｜基线：`HEAD=8ad89305`（origin/main，0.1.48 已上传存版本未提审）
> 来源：甲方 0.1.48 iPhone 真机实测「所有续播都失效」并附 46s 录屏；录屏逐帧确认多个书目（Violent Weather 1:35/9:44、The Box 27/37 等）点播放后均出现「续播位置未生效，请点重试后重新播放」，且点主键/重试仍复现，不是个别书。
> 状态：**本地修复完成 + 自检 465 项连续 10 次全绿 + 定向 pytest 21 passed + quick PASS `gate-225421.log`；full PASS `gate-230020.log`（2352 passed / 覆盖率 92.28% / BDD 27·252·964；分桶主包 1500KB / reading 252KB / 总计 2063KB；现场自动恢复）；外部复审有条件通过（P0/P1 无；P2-1 onHide 边界、P2-2 补 seek 被吞断言缺口为已知风险暂挂；P2-3 旧 S818R 行已标历史口径；P3 已登记）；`docs/04` 修正后 quick 复检 PASS `gate-232149.log`；**0.1.49 已上传存版本（未提审/未发布；总包 1,838,939 B / 主包 1,444,182 B / reading 177,143 B）**；当前未 commit/未 push（按甲方要求彻底修好后再提交推送），待真机 S818R 复测**

## 一、排查结论（先看证据再改）

1. 录屏帧证据：0.1.48 在 iPhone 上每个有进度书目都进入批 324 的 `starttime-mismatch` 错误态（`reader.js` `onTimeUpdate` 原逻辑：只要 `_iosStartAt>0 && !_iosStartVerified`，首个 tick `cur < target-2` 立即 pause + error）。说明本轮 iPhone / 微信基础库上 `audio.startTime = 续播点` 先于 `audio.src` **不能可靠让 iOS 从续播点开始**（或需要更晚时机才生效）；批 324 的“首拍不对立即报错”把该情况全部暴露为续播失效。
2. 上一版 0.1.47 的旧问题是 iOS 在 `onPlay` 同栈 `seek` 被吞；旧代码立即判失败/守卫冻结。批 324 改为 startTime-before-src 后，iOS 真机并未按 startTime 落位（S819 iOS startTime 实测本来未完成，不能假定生效）。
3. 现有 iOS 切倍速重建路径（批 294/318/320）采用「startTime before src + onPlay 后 `_applyRebuildPosition` 延迟补 seek（120/400/900/1600ms）+ 失败兜底」，长期作为 iOS 重建定位机制；说明在 iOS 上**起播后延迟 seek 并校验 currentTime** 比“仅靠 startTime + 首拍立即判死”更接近可用路径。本次修复把它推广到进页续播，并把“等待 + 确认”做成显式加载态。
4. 附带修复：原 `starttime-mismatch` 错误态把 `_retryResumePos` 设成 0，点击重试会丢失续播目标（录屏中重试后仍失败/从头）；本次错误态保留续播目标，重试走同一等待/落位流程。

## 二、修复方案（iOS 专用，Android/登录/后端零改动）

> **契约版本限定（批 329，2026-12-30）**：本文件出现的「iOS `starttime-mismatch` 重试复用同一 `InnerAudioContext`」属 **0.1.52 候选（未上传）** 行为；线上体验版 0.1.51 仍为「新建 context」。避免 selftest 断言锁候选行为、线上跑旧行为而无留痕。

1. **创建 audio 时**：保留 `audio.startTime = 续播点` 先于 `src`（兼容 Android-like 行为），并在 `audio.src = url` 之后再写一次 `audio.startTime = 续播点`（覆盖“src 重置 startTime/必须在 src 后赋值”的 iOS 差异）；iOS 初始续播（`iosAutoStart > 0`）先把 `audio.volume = 0`，避免未落位前从 0 秒出声。
2. **点播放后（onPlay）**：若 iOS `_iosStartAt>0 && !_iosStartVerified`：
   - 若当前 `currentTime >= target-2`（startTime 已生效或再次赋值生效）：直接确认落位 → `volume=1`、`playing/playState=playing`、`sessionStart=target`、发基线、正常 UI；
   - 若仍在 0 附近：不立刻报错，进入**等待落位态**：保持 `audioLoading:true / playing:false / playState:'loading'`（页面显示“音频加载中…”），audio 以 `volume=0` 静默播放，按 `[150, 450, 900, 1500, 2400]ms` 定点调用 `audio.seek(target)`（只在 `currentTime < target-2` 时 seek），以 `onTimeUpdate/onSeeked` 真实 `currentTime >= target-2` 作为落位判据；最多等待 `5000ms`。
   - 落位确认（`_completeIosResume`）：清定时器、`volume=1`、`playing=true/playState=playing/audioLoading=false`、`sessionStart=Math.floor(target)`、`resumeApplied=true`、`rawCurrent=cur`、`_sendBaseline()`（已有 `_baselineSent` 单飞保护）、记录 `starttime-landed`；UI 从落位真实 `cur` 开始如实跟随。
   - 超时仍未落位（`_failIosResume`）：清定时器、恢复 `volume=1`、暂停 audio、置 `playState:'error'/canRetry:true`、`anomalyMsg:'续播位置未生效，请点重试后重新播放'`；**把 `_retryResumePos` 设为 target（不再置 0）**、`_retryResumePlay=true`，重试时保留同一 target 进入本等待/落位流程（自动重播），不静默从头。**批 329 契约变更（2026-12-30，0.1.52 候选未上传；线上 0.1.51 仍为新建 context）：iOS `starttime-mismatch` 重试改为复用同一 `InnerAudioContext`（不再重建新 context；原“新 context”口径作废，见批 329 任务包）。**
3. **重试路径**：`_initAudio` 计算 iosAutoStart 时优先取 `_pendingStartAt` 或 `_retryResumePos>0`，使重建/错误恢复仍走同一初始续播等待流程；原 `_retryResumePos` 分支在 iOS 初始续播场景改为调用新流程，不再落回会静默从 0 播放的旧重建路径。**批 329 起（0.1.52 候选未上传；线上 0.1.51 仍为新建 context）iOS `starttime-mismatch` 重试直接复用当前 audio 同一 context（不重建、不重新下载），`_initAudio` 的 `_retryResumePos` 仅保留给非 iOS/重建路径。**
4. **状态清理**：新增 `_clearIosResumeTimers` / `_cancelIosResumeWait`（清定时器 + 恢复音量）；在 `onUnload`、`_initAudio`、`_rebuildAudio`、`onTogglePlay` 暂停、`onPause`、`onStop`、`onEnded`、`onError`、`_userSeek` 调用，保证无残留定时器、无静音泄漏、无跨页面污染。
5. **诊断**：新增 `ios-resume-wait`（含 target/cur）、`ios-resume-seek`（含 attempt/cur/target）、`resume-starttime`（`beforeSrc:true` 与 `afterSrc:true` 两条）、`starttime-landed`/`starttime-mismatch` 继续保留；`_diagState` 增 `iosResumeWaiting/iosResumeMuted/iosResumeTries` 便于后续真机日志（后端部署后）排障。
6. **canplay 超时/play 异常语义/批 325 诊断/批 326 生命周期**保持不回退；无新表/迁移/接口；不触碰 Android 起播/续播。

## 三、测试与验收

- 更新 `scripts/miniapp_selftest.js` 批 324 原“首拍不对立即报错”断言为“等待落位 → 定时补 seek → 落位成功”断言；补：
  1. iOS 初始续播：创建时 `volume=0`，startTime 先于 src 且 src 后再写；点播后首拍 0.5 不报错、保持 loading；到 150ms 触发 `audio.seek(62)`；`currentTime=62.2` tick 后落位：volume=1、playing、sessionStart=62、UI 跟随、`starttime-landed`；
  2. iOS 等待超时：`_iosResumeSeekDelays=[]`、`_iosResumeTimeoutMs=10`，首拍 0.5 后超时进入 error/canRetry、audio.pause、volume=1、`_retryResumePos=62`；
  3. iOS 重试（批 329 契约变更，0.1.52 候选未上传；线上 0.1.51 仍为新建 context）：error 后点 onRetry，复用同一 audio（不新建 context/无新 `audio-init`），`startTime` 已清 0、volume=0、静音自动播放并进入等待，落位后恢复音量/playing/sessionStart=62；
  4. 暂停/卸载清理等待态：无残留定时器、不恢复播放；
  5. 批 324/320/294/321/322/325/326 既有 iOS 断言全绿（不弱化；仅把“首拍不对立即报错”断言更新为新契约）。
- `node scripts/miniapp_selftest.js` 连续 10 次 exit=0；定向 pytest（含 test_mini_selftest_regressions）；六项检查器；`gate.sh quick` → `gate.sh full`；现场恢复。
- 真机：0.1.49 候选（当前 0.1.48 已上传，需甲方明确授权后再上传）；S818R iPhone 长音频续播（允许短暂加载，加载完必须从续播点播放；失败仅允许明确错误+重试，不允许静默从头）；Android S816/S817 回归；S820 后端轨迹仍依赖生产后端部署（当前 pre-317 未动）。

## 四、红线

- 不改 Android/登录/后端；不改表结构/迁移；不删批 326 已加的诊断与生命周期防护；不静默从头；不宣称 S820 已验证；上传/提审须甲方明确授权。

## 五、本地固化交接状态（2026-12-29 22:56）

- **代码**：仅改 `miniapp/pages/reading-pkg/reader/reader.js`（iOS 初始续播流程）与 `scripts/miniapp_selftest.js`（批 324 旧断言更新 + 批 327 新断言）；Android/登录/后端/迁移零改动。
- **验证**：`node scripts/miniapp_selftest.js` **465 项断言连续 10 次 exit=0（0 ✗）**；定向 pytest（test_batch303/test_audit8_p3/test_batch290b）**21 passed**；`gate.sh quick` **PASS**（`gate-runs/2026-12-29/gate-225421.log`）；`gate.sh full` **PASS**（`gate-runs/2026-12-29/gate-230020.log`：**2352 passed / 覆盖率 92.28% / BDD 27 features·252 scenarios·964 steps**；分桶主包 1500KB / reading 252KB / 总计 2063KB；现场自动恢复、演示基线 PASS）；已核验 MySQL healthy / 后端 :8002 / 前端 :5173。
- **工作区**：`HEAD=origin/main=8ad89305`（批 326 已推/CI 绿/0.1.48 已上传）；批 327 改动**未提交**：`miniapp/pages/reading-pkg/reader/reader.js`、`scripts/miniapp_selftest.js`、`docs/任务包-20261229-批327-iOS续播startTime未生效修复.md`（新）、`docs/README.md`、`docs/LEDGER.md`、`docs/04-...md`、`error_list/...md`；**未 push**。
- **下一步（严格按序）**：① ~~将 `git diff HEAD` 交外部专家只读复审~~（已完成：有条件通过，见 §六）；② ~~外部专家通过后直接上传 0.1.49 体验版~~（已完成，见 §六）；③ 甲方 iPhone 真机按 `docs/04` S818R 复测（已反馈「基本解决」；切后台/锁屏/来电回前台也测过正常）；④ 真机确认彻底修好后，再 commit/push→CI full，并回填 `docs/25`/`LEDGER`/`README`/交接卡；⑤ 生产后端已于 2026-12-29 部署 `pre-318`（含批 325/326 迁移 `c5f3a8d2e6b1`），S820 轨迹可开始落库验证。
- **红线不变**：不静默从头播；不删既有续播/诊断防护；不碰 Android/后端/登录；不 push 远端 CI（按甲方当前指令）；外部审查原文不入仓；上传/提审授权遵循甲方最新指令。

## 六、外部复审与 0.1.49 上传记录（2026-12-29）

- **外部复审结论**：**有条件通过 —— 允许直接上传 0.1.49 体验版（仅体验版、不 commit/push）**。全程只读；10 次自检 **466 ✓ / 0 ✗**、跑后工作区未变、代码 mtime 早于 full 启动；复核 `git diff HEAD` 仅 `reader.js` + `miniapp_selftest.js` 两个代码文件，Android/登录/后端/迁移/契约零改动；批 324/325/326 无回退；P0/P1 无。
- **已知风险/挂账（外部复审条件）**：
  - P2-1：`onHide` 未纳入 `_cancelIosResumeWait` 清理链（若 iOS 切后台不触发 `onPause`，等待定时器回前台可能集中触发）；**2026-12-29 甲方真机反馈切后台/锁屏/来电回前台测过正常**（观察通过，代码未改）；如后续大规模测试复现再按成对方案（onHide 清定时器保留 target、回前台重入或明确 paused）修复并补断言。
  - P2-2：selftest 缺「5 次定时 seek 全被吞 → 5s 超时 + 保留 target + 音量恢复 + 定时器清空」断言（桩件支持 `dropSeek/seekAsync/seekedAt` 未用）；随真机结果补齐；另补 `_iosResumeSeekTimers.length===0 && _iosResumeDeadlineTimer===null` 直接断言。
  - P2-3（已改）：`docs/04` 旧 S818R 行已标注「历史：批 324/0.1.48，已被 0.1.49 取代」，与 0.1.49 新行口径不再冲突。
  - P3（已登记）：`gate-232149.log` 为 `docs/04` 修正后 quick 复检；`_iosResumeTries` 未在 `_cancelIosResumeWait` 复位（诊断字段残留）留待后续。
- **上传执行（2026-12-29）**：`/Applications/wechatwebdevtools.app/Contents/MacOS/cli upload --project /Users/litianyu/cc-projects/dmkwords/miniapp -v 0.1.49 -d "批327 iPhone 0.1.48所有续播失效修复：iOS初始续播静音等待+startTime前后+定时补seek+真实currentTime落位确认+5s超时保留目标重试（外部复审有条件通过；full gate-230020绿）"` 成功（存版本、**未提审/未发布**）：总包 **1,838,939 B** / 主包 **1,444,182 B** / activity 57,772 / member 85,913 / order 73,929 / reading **177,143 B**；0.1.48（总包 1,833,457 B）可回退。0.1.48 是续播失效旧版本，不得再作为续播验收版本。
- **当前状态**：**未 commit / 未 push**（按甲方要求待真机确认彻底修好后提交推送）；甲方反馈 0.1.49 真机「基本解决了」，且**切后台/锁屏/来电回前台也测过正常**；**生产后端已于 2026-12-29 部署 `pre-318`（含批 325/326 迁移 `c5f3a8d2e6b1` 与 `play-traces` 接口/脚本）**，此前 404 不再出现，后续大规模测试可直接用后端轨迹；S820 待真机复测后验证轨迹落库；P2-1 真机观察通过（代码未改），P2-2 断言缺口留待补；若真机还有问题先取录屏/错误文案，不宣称彻底修复。
