<!-- docs-code-ignore: createInnerAudioContext(), play(), getDeviceInfo() -->
# 批 324：iOS 长音频续播换思路修复（startTime before src + 加载等待 + 失败明确报错）

> 日期：2026-12-29｜批次：第三百二十四批｜验收号：**S818 续修**｜基线：`HEAD=77ff4a00`
> 来源：甲方 0.1.47 真机仍复现「进度条卡续播点 + 从头播」+ 甲方口径「续播点…如果点播放我可以忍受转圈加载，但加载完必须正确续播」+ 方案 §十一 / 施工包 §四.2 第 5 条
> 状态：**本地 checkpoint `537dea3d` 已提交（未 push / 未上传）；selftest 448 ✓ / 0 ✗；六项检查器 PASS；S818 续修待真机验收（0.1.48 候选）**

## 一、为什么不再补 seek/守卫

- 0.1.46 批 322 只改 `!_lastResumeSeekAt` 分支；真机 `onPlay` 会再调 `_applyResume` 写入 `_lastResumeSeekAt`，旧守卫继续冻结 2.5s。
- 0.1.47 后又发现 `onPlay` 同步栈内 `audio.seek()` 会被 iOS 吞；seek 失败后多轮补丁只会叠守卫/宽限期/giveup，出现「为等续播落点而冻结进度条」。
- 按新口径换思路：**续播点进页就拿到，建播放器时直接用 `audio.startTime = 续播点`（先于 `audio.src`），不再事后 seek 追位置**；等就绪期间允许转圈；起播后首个 `currentTime` 明显不等于续播点则明确报错+可重试，不静默从头播。

## 二、实现（仅 `reader.js` iOS 路径 + selftest；Android/登录/后端零改动）

1. **等就绪再建 iOS 播放器**：`loadDetailAndInit` 在详情/票据就绪但进度未 settled 时，iOS 不立即 `_initAudio`，置 `_iosWaitingProgressForInit=true` 并显示加载态；`_markProgressSettled` 收到进度结果（含失败/无进度）后再 `_initAudio`。进度先回则详情就绪后直接 `_initAudio`。
2. **加载等待 + `canplay → play()`**：iOS `onLoad` 即进入 `audioLoading:true`/`playState:'loading'`（页面显示「音频加载中…」）直到 `onCanplay`；点播放若音频尚未 `canplay`（`_audioCanPlay=false`），`_startAudioPlay` 只记 `_iosWaitCanplay=true` 排队，待 `onCanplay` 到达再 `audio.play()`（不提前 play，避免 startTime 未生效）；若 tap 时已 canplay 则同栈 `play()`，不等待基线网络（基线并行发送，失败仍暂停报错）；用户加载中提前 tap 走 `_pendingTapPlay`，就绪后自动起播。
3. **`startTime` 先于 `src`**：`_initAudio` 对 iOS 初始加载（非 rebuild/retry、`_sessionStart==null`、`!finished`）从 `data.lastPosition` 计算续播起点（近结尾 `>=dur-3` 不续播），在 `audio.src = url` 前写 `audio.startTime = start`；记录 `_iosStartAt=start`。`_applyResume` 在 `_iosStartAt>0` 时只同步 UI 展示，不再 seek/不设守卫目标（旧 seek/guard 代码保留未删，供其他路径/批 B 统一时再清理，符合施工包「S819 结论前不得删既有守卫」）。
4. **基线/起点**：`onPlay` 的 `_sessionStart` 优先取 `_iosStartAt`；`_playWhenBaselineReady` / `_finishRebuildSettle` / `_applyPendingStart` 的基线起点在 `_iosStartAt>0` 时取续播点（不误发 0 基线）。
5. **首拍校验**：起播后首个 `onTimeUpdate`：`cur >= 续播点-2` → 落位成功（`_iosStartVerified=true`、清 `_iosStartAt`，后续 UI 按真实 `cur` 更新）；`cur < 续播点-2` → 明确报错态：暂停、`playState='error'`、`canRetry=true`、`anomalyMsg='续播位置未生效，请点重试后重新播放'`、清 `_wantPlay`/`_sessionStart`、记 `_iosRetryAutoPlay=true`；错误态 tick 不再改写 UI（不静默从头播）。起播前早到 tick/假 `seeked(0)` 在 `_iosStartAt` 待验时忽略。
6. **重试**：`onRetry` 带 `_iosRetryAutoPlay` 意图重载；新 context 仍以 `startTime=续播点` 建立并自动重播（不 seek）；错误态点主键现统一走 `onRetry`（原仅 Android）。
7. **`_userSeek`** 清 `_iosStartAt`/`_iosStartVerified`，避免干扰用户手动拖动。

## 三、测试与验证（本地）

- `node scripts/miniapp_selftest.js`：**448 ✓ / 0 ✗**。重写旧 iOS 续播 seek/deferSeek 断言为新时序（进度未回→转圈等待；进度回→startTime=62 先于 src/不 seek/首击起播；首拍≈62 落位；startTime 失效→明确报错+重试仍 startTime=62；新书 startTime=0；短音频 startTime=30；长音频 400s 落位与不虚报覆盖）。
- 六项检查器 PASS；`optimize_miniapp_icons.py` 分桶：主包 1493KB→1492KB / reading 237KB / member-pkg 119KB / order 102KB / activity 88KB / 总计 2041KB→2040KB（≤2048KB/≤10240KB）。
- `docs_code_alignment` / `error_memory` / `fake_assertions` / `git diff --check` PASS；`gate.sh quick` PASS（`gate-runs/2026-12-29/gate-190835.log`）、`gate.sh smart` PASS（`gate-190931.log`），现场已恢复。
- **真机未验证**：`startTime` before src 在 iOS 当前微信/基础库是否生效以真机为准；若失效，新流程会明确报错可重试（不再静默从头播）。

## 四、真机复测（S818 续修）

iPhone 长音频（≥5 分钟、有进度，如 6:40）→ 点播放（可短暂转圈等待）：
- 期望：直接从续播点开始播放（6:40），进度条随之推进；不再出现「进度条卡续播点、音频从头播」。
- 若 startTime 未生效：出现「续播位置未生效，请点重试后重新播放」错误态；点重试应重新从续播点尝试；不应静默从头播放。
- 回归：新书无进度从 0 播、短音频续播、暂停/继续、拖回、六档倍速、完播重听、退出重进；Android S816/S817 主路径不受影响。

## 五、版本与边界

- 本批仅 iOS 初始续播路径；Android 完全未改（原路径/断言保留）；登录三文件、后端、R-151 口径未动。
- 0.1.48 候选；若占 0.1.48，登录边角顺延 0.1.49；S819 三端 `startTime` 实测（含 Android/鸿蒙）仍待补充，批 B 简化时序等 S819 结论与甲方放行。
