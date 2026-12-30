# 批 329：iOS 续播重试复用同一 context + startTime 清零验证 + 版本标识（止损批，S818R/S821 续查）

> 日期：2026-12-30｜批次：第三百二十九批｜验收关联：S818R（0.1.52 复测）、S821 续查、S820 轨迹判读｜基线：`HEAD=origin/main=8ad89305`（批 327+328+iOS 修复+P1-1 工作区未提交）
> 状态：**ACCEPTED（2026-12-30 L4 甲方确认：Android 主流程通过；iPhone 补测倍速/切后台/完播拖末尾通过无报错；鸿蒙无机器未实测，按甲方同意暂记通过、待补测挂账；不得写成三端实测）。P0 生产 nginx 音频修复已执行（2026-12-30 13:41 甲方授权；音频专用 location `proxy_cache off` + Range/If-Range 透传，备份 `.bak.20261230`，`nginx -t` 通过 reload）；13:42–13:44 0.1.51 iPhone 复测 L1–L3 通过（Range 206/2B → 按需 Range 206 → book 1390/2312/5 零错误无超时）；`st` 残留不再阻断→startTime 钳制假设被证伪。P1 文档订正完成；P2 本地实现完成（0.1.52 候选，未上传）+ selftest 487 断言×10 = 488 ✓/0 ✗；§六 收尾完成：两模板固化音频 location + 4 处 `X-Forwarded-Proto $scheme`（逐字节一致）、断言同强度替换 + 参数化 2 nodeid（§11.1/11.2）、生产诊断日志 3 配置块清理（§11.5；零引用、音频 location 完整、`/health`/`/ready` 200；磁盘日志暂留待真机确认）、S821/S818R/批 327 口径回填（§11.3/11.4）、**0.1.52 方案 A：不上传候选（main 含 0.1.52 候选，线上体验版 0.1.51）**；quick PASS `gate-140901.log`/`gate-142312.log` + full PASS `gate-141005.log`（2354 passed / 92.28% / BDD 27·252·964；清单/基线 2354）；commit `f10f5da5` 已推送 origin/main；CI full `52694395840` success、Docs `52694396014` success**
> 前置：批 328 任务包 §十三/§13.1、error_list §272、交接卡 v217.6.97、外部专家两轮复审（原文不入仓）

## 一、背景与证据等级（先纠错，再开工）

0.1.51 真机复测（2026-12-30 12:28–12:34，清缓存确认运行）确认三类现象：

1. **book 2312 长书续播 220s**：4 次 `starttime-mismatch`，每次都走 `onRetry → loadDetailAndInit → _initAudio` 重建 context 从 byte 0 重下；5s 内 5 次 `seek(220)` 无效，120s 目标前缀约 1.76MB 到不了；nginx 出现 1.5–2MB/60–95s 多条慢流互相分摊。
2. **book 1390 长书回拖 59/31**：续播 70s 落位后拖 75/101 成功（455ms/~1s），拖 59/31 连续 6 次 5s `seek-timeout`；2,662,652 B 文件 12:28:58 已传完、重试复用同 context、无新 HTTP；**`onSeeked` 实际有回调但为假 seeked（回调到、cur 不动）**，播放头 76→116s。
3. **book 5 短书**：5/5 拖动落位通过。

必须遵守的事实订正（专家两轮复核 + 本地/生产只读取证）：

- **0×206 不能推出“客户端不发 Range”**：生产 access log 当前 `/audio` 696 条 = 681×200、15×401、0×206；但每个 context 伴随 `200 64,233 B` / `80,617 B`（约 8.03s/10.08s 音频）短响应和完整/部分长响应，需 `$http_range`/`$http_if_range` 取证才能判断 Range/If-Range 行为。生产 Starlette 1.6.0 `FileResponse` 支持 Range/206 已核实，但 12:30:25–28 `seek(220)` 期间没有任何新 HTTP 请求，修 206 是否让 iOS 在 seek 时发 Range 仍为假设。
- **服务器出口 1Mbps 未证且被反证**：同日同一客户端单流实测 329KB/s（299–337KB/s）、158KB/s、172KB/s，随后掉到 21–27KB/s；所有并发流来自同一 iPhone 4G，不能把 70–135KB/s 合计归因于服务器出口。带宽/并发容量结论撤回；不做带宽升级/CDN 决策。
- **`audio.startTime` 残留只是强相关假设，不是确定性根因**：轨迹显示 `st=70` 一直在；但 12:28:22 `canplay` 时 `cur=0, st=70`，真正落位靠 12:28:24 的 `seek(70)`——同一实例上 `startTime` 对初始起播就没生效；`st` 只是 `Number(a.startTime)` JS 属性回读；`dur/buffered` 全程 0。替代解释（初始 seek 70 后 iOS 渐进式播放器丢弃/不保留 0–70 缓冲且客户端不发 Range 重取）未排除。
- **`_mp3_frame` 不存在**：`file_storage.py` 只有 `_mp3_duration`（432–481 行，扫首帧/Xing/Info + CBR 估算），无任意帧偏移解析；服务端偏移流方案复杂度高且不是“客户端零改动”，降为 P2 后置研究方向。
- **12s 超时/验收自相矛盾**：72KB/s 下 220s 前缀需 24.4s、21KB/s 需 84s，12s 既当报错上限又当验收阈值不成立。本批**不锁死等待策略**，保留现有 `IOS_RESUME_TIMEOUT_MS=5000` / `SEEK_LANDING_TIMEOUT_MS=5000`；等待策略为 P3，待 P0 取证后由甲方拍板（长等待 vs 分发改造）。
- **`dur/buffered=0` + 假 `seeked`**：客户端没有可测量的“缓冲在追 vs seek 被拒”判据，撤回“K=3 拒收”启发式；客户端只能补 seek 到超时报错，不提前判拒收。

## 二、本批范围（P0/P1/P2；明确排除项）

### P0（已完成，甲方授权）：生产 nginx 音频诊断日志

- 生产 vhost `/www/server/panel/vhost/nginx/saisenyoo.cn.conf` 加入 `map $uri $audio_diag` + `log_format audio_range_diag` + 独立 `access_log /www/wwwlogs/audio-range-diag.log audio_range_diag if=$audio_diag;`；只匹配 `/api/miniapp/books/[0-9]+/audio`；**绝不记录 `$args`/`$request`/query/ticket/cookie**。
- 记录字段：`$request_id $time_iso8601 $uri $status $body_bytes_sent rt=$request_time urt=$upstream_response_time range=$http_range ifrange=$http_if_range cr=$sent_http_content_range ar=$sent_http_accept_ranges etag=$sent_http_etag lm=$sent_http_last_modified ua=$http_user_agent`。
- 备份 `/tmp/saisenyoo.cn.conf.bak-20261230-p0`；`nginx -t` 通过并 reload；日志 `www:www` 0600；取证结束撤销配置并 reload（配置可秒回滚）。
- **取证方法**：甲方用现有 **0.1.51** 真机播一次 book 2312（含 220s 续播/重试）与 book 1390（续播 70s 后拖 59/31），记录北京时间窗口；只读分析该日志 + `playback_traces.py`。
- **真机取证结果（2026-12-30 13:25–13:26，甲方 0.1.51；会话 `mmy9oyb774-hsr9108v` / `mmy9oz2mz5-7dbmhqyj`）**：
  - book 1390：13:25:17 `range="bytes=0-1"` → **200** `64233` `rt=0.080` `urt=0.044`；13:25:37 `range="-"` → **200** `2662652` `rt=20.369` `urt=0.043`。
  - book 2312：13:26:04 `range="bytes=0-1"` → **200** `64233` `rt=0.050` `urt=0.050`；13:26:52 `range="bytes=0-1"` → **200** `80617` `rt=60.016` `urt=0.126`；13:27:02/13:27:12 `range="-"` → 200 1047273/4045545 `rt=69.173/67.602` `urt=0.123/0.120`。
  - 所有记录 `ifrange="-"`（nginx 日志中 `-` 表示请求头缺失）、`ar="bytes"`、ETag/Last-Modified 正常，**无 206/Content-Range**。→ **客户端确实发送 Range（探测 `bytes=0-1`）**；此前“0×206 推出客户端未发 Range”被真机反证。
  - **根因定位**：生产全局 `/www/server/nginx/conf/proxy.conf:12` 配置 `proxy_cache cache_one;`（`nginx.conf:27 include proxy.conf`），vhost `/api/` 未覆盖 `proxy_cache off;`。Nginx 文档明确：启用缓存时，原请求的 `Range`/`If-Range` 不会转发给上游 → FastAPI 收不到 Range 返回 200 全量；本地已证 Starlette 1.6.0 `FileResponse` 对 `Range: bytes=0-1` 返回 **206 / 2B / Content-Range**。因此真正的 Range 断点是 nginx 全局缓存，而不是客户端或后端。
  - **执行结果（2026-12-30 13:41，甲方明确授权）**：已按 `docs/施工附件-20261230-音频Range链路nginx配置核对与复测.md` v2 执行；vhost 仅新增音频专用 `location ~ ^/api/miniapp/books/[0-9]+/audio$`（`proxy_cache off;`、`proxy_pass_request_headers on`、`Range`/`If-Range` 透传、生产 4 头含 `X-Forwarded-Proto $scheme`、`proxy_read_timeout 120s`）；备份 `/www/server/panel/vhost/nginx/saisenyoo.cn.conf.bak.20261230`，快照 `/tmp/nginx-T-before-20261230.txt` / `/tmp/nginx-T-after-20261230.txt`；`nginx -t` 通过后 reload；`/health`、`/ready` 200，非音频接口无异常。
  - **L1–L3 真机复测（0.1.51，13:42–13:44，iPhone）**：
    - **L1 链路通过**：book 1390 13:42:59 `range="bytes=0-1"` → **206 / 2 B / `cr="bytes 0-1/2662652"`**；book 2312 13:43:35 → **206 / 2 B / `bytes 0-1/9257212`**；book 5 13:44:12 → **206 / 2 B / `bytes 0-1/193558`**。
    - **L2 按需 Range 通过**：book 1390 13:43:03 `bytes=1015808-2662651`（206 / 1,646,844 B）、13:43:09 `bytes=868352-1015807`、13:43:15 `bytes=409600-868351`、13:43:21 `bytes=229376-409599`；book 2312 13:43:56 `bytes=1703936-9257211`（206 / 5,946,030 B）、13:43:58 `bytes=589824-1703935`、13:44:02 `bytes=7535278-9257211`；无新增整文件 200 流。
    - **L3 行为通过**：会话 `mmy9pl38g1-c0xo4yhr`（book1390，72 events，resume 128s 直接落位，`dur=332.8`；拖 109/52/30 分别约 0.53s/0.74s/0.25s 落位）；`mmy9plux52-vdf8lr28`（book2312，65 events，resume 220s `starttime-landed`，`dur=1157.12`，无 mismatch；拖 74 约 0.65s 落位）；`mmy9pmnkh3-01e46ovj`（book5，46 events，正常播放/暂停/继续）；**三会话 0 次 `starttime-mismatch` / `seek-timeout`**；用户反馈「这次没报错」。`st=128/220` 仍残留但不再阻断——**证明此前 59/31 失败的主因是 Range 被剥，而非 startTime 钳制**。
    - **L4 待补**：Android/鸿蒙主流程、六档倍速、拖动中切后台/锁屏/来电、完播拖末尾等边界本轮未逐项复测；`audio-range-diag.log` 暂保留供后续取证。
  - **0.1.52 结论**：核心问题已由服务端 nginx 配置修复；0.1.52 本地止损批（同 context 重试 + 清 startTime + `st`/`BUILD_TAG`/`mpVersion`）暂不宣称必需，待 L4/S821 与甲方拍板是否仍上传；不得据此直接 commit/push/提审。
- **判读（修正版）**：必须看该会话里**实际发出的全部 `/audio` GET**（开场 64,233/80,617 B 探测请求 + 主下载 GET + 重试 GET），不能只看“seek 时段”（12:30:25–28 没有新 HTTP）：
  - 任一 GET 带 `range` 且返回 200 + `ifrange` 与 `etag/lm` 不匹配 → 查 If-Range/服务端 206 链路，可客户端零改动修服务端；
  - 任一 GET 带 `range` 且返回 200 无 `ifrange` → range 解析/中间层降级，查 `accept_ranges`/nginx；
  - 所有 GET 均无 `range` → “修 206 解决 220s 续播”证伪，转 P3 等待/分发改造；
  - 出现 206 或 `cr` 非空 → 先复核日志格式/时间窗。

### P1（本批文档订正）

- 修正交接卡、LEDGER、error_list §零/§272、docs/25、任务包 318/328 中“0×206 推出无 Range”“无 seeked 回调”“服务器低带宽 1Mbps”“startTime 确定性根因”等错误/过度表述，统一为上述证据等级。
- 新建本任务包并登记 docs/README。
- 同步批 327 重试契约：`onRetry` 对 iOS `starttime-mismatch` 由“新 context”改为“复用同一 context”（任务包 327 §二/验收 + docs/04 S818R 口径同步），断言改为加强而非弱化。

### P2（本批代码，仅 `reader.js` + selftest）

1. **iOS `starttime-mismatch` 重试复用同一 `InnerAudioContext`**：
   - `onRetry` 在 `IS_IOS && audio && _retryResumePos > 0 && _iosRetryAutoPlay`（`_failIosResume` 保留目标路径）不调用 `loadDetailAndInit({retry:true})` / 不重建 context；
   - 清等待/落位定时器、rebuild 状态、`_seekLandingRetryTarget`、`_audioAutoRetries`/`_ticketRetrying`；保留 `_retryResumePos=target`、`_retryResumePlay=true`；
   - 设 `volume=0`、`_iosResumeMuted=true`、`_wantPlay=true`，若 paused 则静音续播（`_playWhenBaselineReady`，复用已有未完成主 GET，不重启下载、不重复发基线），再 `_beginIosResumeWait(audio, target)` 重入等待（`_iosStartAt=target`、`_iosStartVerified=false`、`_iosResumeTries=0`、loading UI）；
   - 落位后照原路径恢复音量/发基线一次；错误态不静默从头；
   - 批 327 原“重试新建 context”断言改为断言**同一 context 对象**、无新增 `audio-init`、目标仍 62、volume=0/等待态、`playCalls` 增加、清 `startTime`；其余批 327 断言保留。
2. **iOS 清 `audio.startTime = 0`（B 实验路径，待真机判定）**：
   - `_completeIosResume` 落位后 `try { audio.startTime = 0 } catch {}`（在 `starttime-landed` 日志之后，保留日志中的 st 现场）；
   - `_failIosResume` 报错清理时同样清零；
   - `_userSeek` 对 iOS 也清零（移除 `!IS_IOS` 限制，所有平台兜底）；
   - 仅此**假设 B**，不宣称根因已证；若真机 B 失败，下一批做 C（不设 startTime + 完整下载后 seek(70) → 拖 31）；C 失败即强证伪 startTime 根因。
3. **诊断可观测性**：
   - `_diagState`：`audio` 存在时始终输出 `st`（`startTime<=0` 写 `0`，不再省略字段），供 B 实验判读 `st=0`；无 audio 保持原样；
   - 新增顶部常量 `BUILD_TAG = '0.1.52'`（每次上传同步更新）；`_diagEnv` 的 `device` detail 增加 `buildTag` 与 `mpVersion`（`wx.getAccountInfoSync().miniProgram.version || ''`，低版本/体验版空字符串兜底）；保留现有 `version`（微信客户端版本）与 `envVersion`；不改后端 `extra=forbid` 契约（detail 自由 dict）。
4. **不做**：不改 5s 超时常量、不加“拒收”判定、不改 `_beginSeekLanding`/`deferSeek` 既有逻辑、不动 Android/鸿蒙播放路径、不动后端/迁移/nginx 响应行为、不上传/不 commit/push。

## 三、验收与测试

- `node scripts/miniapp_selftest.js` 连续 10 次全绿（断言总数按实际回填）；
- 新增/修改断言：同 context 重试、无新 `audio-init`、`startTime` 清零（落位/失败/用户 seek）、`st===0` 输出、`device` 含 `buildTag`/`mpVersion`、批 327 原断言迁移；
- `bash scripts/gate.sh quick` PASS（现场自动恢复）；若按 C 级流程需 full，则在实现后按既定节奏执行；
- 真机（0.1.52 上传需甲方另行授权）：book 1390 续播 70 后拖 59/31（≤1.5s、0 条新 `/audio` GET）；book 2312 续播 220s（本批为止损：5s 仍可能报错但重试复用 context、无旧流并发；P3 等待策略另行决定）；book 5 短书无回归；重试 3 次 nginx 活跃主 GET ≤1、无 `rt>60s` 堆积。
- **明确预期管理**：0.1.52 为 P2 止损批；book 2312 220s 续播在慢网 5s 内到不了目标的现象不会因本批消失，需 P0 取证后确定 Range 修复或 P3 等待/分发改造。

## 四、风险与回滚

- 同 context 重试若 `audio.pause()` 后下载停止，需依赖静音续播保持拉流；若真机出现重复 `onPlay`/基线重复，按 `_playInvokeSeq`/`_baselineSent` 守卫回滚到原重建路径（保留 0.1.51 回退版本）。
- 清 `startTime` 若在 iOS 上导致跳 0/重启（B 实验观测 `cur` 与 `play`/`seeked`），立即放弃该子项，记录证据，0.1.52 只保留同 context 重试 + 诊断。
- `BUILD_TAG` 需与上传版本同步；若 `mpVersion` 为空，以 `buildTag` 为准。

## 五、本地实现与验证记录（2026-12-30）

- **`reader.js`**：
  - 顶部新增 `BUILD_TAG = '0.1.52'`；`_diagEnv` 的 `device` detail 增加 `buildTag`、`mpVersion`（读 `wx.getAccountInfoSync().miniProgram.version`，缺失/异常为空串）；
  - `_diagState`：audio 存在时始终输出 `st`（`startTime<=0` 输出 `0`，不再省略字段）；
  - `_completeIosResume` 落位后、`_failIosResume` 报错后、`_userSeek` 全平台兜底：Android 原逻辑不变，iOS 同步执行 `try { audio.startTime = 0 } catch {}`；
  - `onRetry` 新增 iOS `starttime-mismatch` 同 context 复用分支（条件 `IS_IOS && audio && _iosRetryAutoPlay && _retryResumePos>0`）：清等待/重建/落地目标/auto retry，保留 target，重置 `_iosStartAt/_iosStartVerified/_iosResumeWaiting/_iosResumeTries`，静音 `volume=0` 后 `_beginIosResumeWait(audio,target)` + `_playWhenBaselineReady(audio,target)` 同一 context 静音续播进入等待；记录 `ios-retry-reuse`；不调用 `loadDetailAndInit`/`_initAudio`，不新建 context；落位后走原 `_completeIosResume` 恢复音量/基线单飞；5s 超时常量未动。
- **`scripts/miniapp_selftest.js`**：批 327 原“重试新建 context”断言更新为“复用同一 context、无新 context/未销毁、startTime 清 0、playCalls=2、目标 62 等待”；`[LOCK]` 短音频对照更新为“src 前 startTime=30 建立、落位后清 0”；新增 4 条断言：落位后清 startTime/st=0、超时后清 startTime/st=0、iOS `_userSeek` 清 startTime、`device` 带 buildTag/mpVersion。总断言 483→**487**；连续 10 次全部 **488 ✓ / 0 ✗**（487 断言 + PASS 行）。
- **门禁**：`bash scripts/gate.sh quick` PASS `gate-runs/2026-12-30/gate-131306.log`；`bash scripts/gate.sh full` PASS `gate-runs/2026-12-30/gate-131408.log`（**2352 passed / 覆盖率 92.28% / BDD 27 features·252 scenarios·964 steps**；分桶估算主包 1500KB / reading 271KB / 总计 2079KB；现场自动恢复）。
- **文档同步**：`docs/项目交接`（v217.6.98）、`docs/LEDGER.md`（批 328 更正 + 批 329 行）、`docs/README.md`、`docs/04` S818R 重试契约、`docs/25`、`error_list` §零行/§272/§273、任务包 318/327/328 证据等级与契约订正；外部审查原文不入仓。
- **用户后续验收补充（2026-12-30）**：甲方反馈 **Android 已测通过**；**iPhone 补测六档倍速 / 拖动中切后台 / 完播拖末尾均通过、无报错**；**鸿蒙暂无机器，甲方表示「就先当可以吧」**（未实测，按甲方同意暂记通过，待有机器补测挂账）。L4 口径与 `docs/04` S821/S818R、LEDGER `ACCEPTED` 状态尚未按专家意见修正（见交接卡 v217.7.0）；不得写成三端全部实测。
- **待办/挂账**：鸿蒙补测（有机器时按 S821 补测，当前按甲方同意暂记通过不改写实测）；清理后真机已于 2026-12-30 14:43–14:47 确认：iPhone book 2312 全 206（含 2B 探测）、续播/回拖落位，Android 正常，诊断日志 mtime 13:51:07 未再增长（磁盘日志保留待另授权删除）；0.1.52 上传待甲方另行授权（上传前同步 BUILD_TAG）；不改全局 `/api/` cache 的专项评估另外留档；本批 P2 排除项/后续完善阶段另批。

## 六、收尾施工（2026-12-30，专家 §十一 收尾补强；本轮执行）

- **模板固化**：两份 nginx 模板同步新增音频专用 `location ~ ^/api/miniapp/books/[0-9]+/audio$`（`proxy_cache off`、`proxy_pass_request_headers on`、`Range`/`If-Range` 透传、4 头含 `X-Forwarded-Proto $scheme`、`proxy_read_timeout 120s`）；两份模板 4 处 `X-Forwarded-Proto` 统一 `$scheme` 与生产对齐（`/api/` + `/health` + `/ready` + admin 音频上传，443 server 下语义等价）；注释说明模板自身无 `proxy_cache`，`off` 为防御性冗余、部署前以 `nginx -T` 为准。模板逐字节一致由 `test_two_templates_are_identical` 守住。
- **测试**：`tests/unit/test_prod_skeleton.py` 仅把 `X-Forwarded-Proto https;` 字面值改为 `$scheme;`（保留 `in body`，同函数其余断言不删）；`tests/unit/test_batch283_nginx_static_20261214.py` 新增参数化测试锁音频 location（2 个新 nodeid）；`tests/test_inventory.json` 由真实收集更新为 2354、`scripts/gate_baseline.json` `min_passed` 2354。
- **文档口径**：`docs/04` S821 操作/预期两列改「iPhone/Android 甲方确认通过；鸿蒙无机器未实测，按甲方同意记通过，待补测挂账；开发者工具未实测」；S818R 标 0.1.52 候选未上传（线上 0.1.51 仍为新建 context）并改 selftest 487 项；本文件与交接卡、docs/25、error_list §273、LEDGER 按 `ACCEPTED`+备注回填；`docs/20` 示例同步 `$scheme` 与音频 location 说明。
- **0.1.52 方案 A**：不上传 0.1.52；main 含未上传 0.1.52 候选（同 context 重试/清 startTime/st 输出/BUILD_TAG/mpVersion），线上体验版仍为 0.1.51；下次上传前同步 `BUILD_TAG`。
- **生产临时诊断日志清理**：按 §11.5 防呆执行（定位作用域 → 分区备份 → 删 map/log_format/access_log 三配置块 → `nginx -t` → reload → 零引用 → 音频 location 完整 → 不删磁盘日志文件）；结果与快照记录于交接卡/docs/25/§273。
- **收尾执行结果（2026-12-30）**：门禁 quick PASS `gate-140901.log`/`gate-142312.log`；full PASS `gate-141005.log`（2354 passed / 92.28% / BDD 27·252·964；分桶主包 1500KB/reading 271KB；基线 2352→2354）；docs/19 现场恢复 restart+双 seed+三项核验通过（书目 35/家长 3/孩子 12/活动 4；后端新进程/health ok/5173 200）；生产清理备份 `.bak-pre-cleanup-20261230`/`.bak-clean-20261230`、快照 `/tmp/nginx-T-pre-cleanup-20261230.txt`/`/tmp/nginx-T-post-cleanup-20261230.txt`；磁盘日志 25,207 B/71 行保留未删，清理后暂无新音频请求，待甲方真机播一次确认主日志 206 且诊断日志停写；commit `f10f5da5` 已推送 origin/main（CI full `52694395840` success、Docs `52694396014` success）；最终 quick `gate-142312.log` PASS。
