# 施工附件：音频 Range 链路 nginx 配置核对与 0.1.51 复测（2026-12-30）

> **性质**：外部专家只读审查结论转「按图施工」附件，供开发模型照做；**不含任何生产变更动作本身**，所有生产操作均需甲方另行明确授权。
> **上位文档**：`docs/任务包-20261230-批329-iOS续播重试复用与startTime清理.md`、`docs/施工包-20261229-播放页三端分离与闸口径修正.md`、`docs/项目交接-20260824.md`（v217.6.98）。
> **来源**：2026-12-30 13:25–13:26 实机 `audio-range-diag.log` 取证 + 外部专家 13:32 只读复审；此前"0×206 推出客户端未发 Range""1Mbps 出口"等结论已撤回。
> **状态**：**2026-12-30 13:41 甲方明确授权并已执行**（音频专用 location `proxy_cache off` + Range/If-Range 透传；备份 `.bak.20261230`，`nginx -t` 通过 reload；13:42–13:44 0.1.51 真机 L1–L3 通过；L4：iPhone/Android 甲方确认通过，鸿蒙无机器未实测按甲方同意暂记通过待补测挂账；**§十一 收尾补强已于 2026-12-30 14:08–14:22 执行**：模板固化/测试清单+2=2354/生产诊断日志 3 配置块清理且音频 location 完整/文档口径回填/0.1.52 方案 A 候选未上传（main 含候选、线上 0.1.51）；生产后端 `pre-318` 未改；commit `f10f5da5` 已推送 origin/main，CI full `52694395840` success、Docs `52694396014` success，最终 quick `gate-142312.log` PASS）。
> **v2 修订（2026-12-30 13:37，开发方只读 K1–K4 核对后反馈，专家复核采纳）**：① L2 与 L3 的"按需 Range GET"与"0 条新 `/audio` GET"矛盾 → 统一为「**0 条新增整文件 200 GET；允许/需记录按需 Range 206 请求**」，且 L2 的按需 Range 降级为**期望但非强制**（本地缓冲直接落位亦是成功形态）；② 撤回上轮审查中「`urt≈0.04s` / `rt≈20s` 之差证明缓存填充」的过度归因，附件新增显式禁条；③ `X-Forwarded-Proto` 按生产实际用 `$scheme`（模板写死 `https`，443 server 下等价，非安全差异），nginx 命令用绝对路径；④ L1 改为**诊断日志判定**（无需临时测试短票），`curl` 降级为「甲方提供测试 URL 时可选」。
> **K1–K4 结果（开发方只读核对，专家未见生产快照原文）**：K1 普通前缀 `location /api/`（vhost:42）无 `^~` → 正则可命中；K2 生产 `proxy_pass` 确为 `http://127.0.0.1:8002`、4 条头含 `X-Forwarded-Proto $scheme`、全局无 `proxy_set_header`/`proxy_buffering off`、无 location 级 `access_log off`；K3 `proxy_cache cache_one;` 在 http 级（`nginx -T` 第 214 行）；K4 诊断日志仍写入；nginx 1.30.4、`/usr/bin/nginx` 软链到 `/www/server/nginx/sbin/nginx`。

<!-- docs-code-ignore: nginx -T, nginx -t, nginx -s reload, proxy_cache, cache_one, proxy.conf, audio-range-diag.log, saisynyoo.access.log, audio_range_diag, map $uri $audio_diag, proxy_pass_request_headers, proxy_set_header Range, proxy_set_header If-Range, proxy_buffering off, proxy_read_timeout, ngx_http_proxy_module, <BACKEND_ADDR>, <测试短票>, <sid>, <size>, <offset> -->

## 一、开工指令与硬边界

**一句话指令**：先做 §二 四项**只读**前置核对 → 按 §三 补强片段改**仅音频路径**的 location → `nginx -t` + reload → 用现有 **0.1.51** 真机按 §五 L1–L4 复测 → 按 §七/§八 回填。

| 允许 | 禁止 |
|---|---|
| 只新增/修改音频专用 `location ~ ^/api/miniapp/books/[0-9]+/audio$` | 改全局 `/api/` 缓存、`nginx.conf`、`proxy.conf` |
| `proxy_cache off` + Range/If-Range 透传 + 显式 `proxy_pass_request_headers on` | 改 `dmkwords_noquery` 日志格式、记 `$args`/query/ticket |
| 改客户端/后端之前的**根因验证** | 改 `reader.js`、上传新包、commit/push、提审/发布 |
| `nginx -t` 前备份 + `nginx -T` 快照、秒回滚 | 未备份就 reload；未授权就执行 |
| 复测期间保留 `audio-range-diag.log` | 提前撤销诊断日志（取证会断链） |

**版本边界**：本次复测用 **0.1.51**（含已知 iOS 缺陷、仍是 `starttime-mismatch` 重建 context 行为），目的是**只验证 Range 链路**，不是验收客户端修复。0.1.52（批 329 P2 止损批）尚未上传；B 方案/C 方案排期不因本附件改变。

## 二、P0 四项只读前置核对（任一不通过 → 停止，不得改配置）

### 2.1 先备份与取快照（零风险，只读）

```bash
ssh ecs 'sudo /www/server/nginx/sbin/nginx -T > /tmp/nginx-T-before-20261230.txt; sudo cp /www/server/panel/vhost/nginx/saisenyoo.cn.conf /www/server/panel/vhost/nginx/saisenyoo.cn.conf.bak.20261230; sudo /www/server/nginx/sbin/nginx -t'
```

保存两份产物路径到任务包证据节；回滚直接用 `.bak.20261230`。

### 2.2 核对表

| # | 核对命令（在 `nginx -T` 快照上跑，零负载） | 判据 | 不满足时 |
|---|---|---|---|
| **K1** | `grep -n "location \^\~ /api/\|location /api/\|location ~" /tmp/nginx-T-before-20261230.txt` | 最长 `/api/` 前缀**不带 `^~`**；若带 `^~`，正则 location 被跳过 | 改用 `location = ` 精确匹配不可行（book_id 动态）；需在该 `^~ /api/` 内部用 `if` 或嵌套 location，或改为把音频路径提到 `^~` 之外 → **回报甲方重新评估** |
| **K2** | `grep -n "proxy_pass\|proxy_set_header\|proxy_buffering\|proxy_cache\|proxy_pass_request_headers\|access_log" /tmp/nginx-T-before-20261230.txt` | 记录现有 `/api/` 的 `proxy_pass` 地址、header 集合、是否 `proxy_buffering off`、是否有 location 级 `access_log off` | 新 location 必须**逐字沿用** `proxy_pass`；补齐丢失 header；若音频路径继承到 `access_log off`，必须在片段里显式恢复诊断日志 |
| **K3** | `grep -n "proxy_cache\|include.*proxy.conf" /tmp/nginx-T-before-20261230.txt` | 确认 `proxy_cache cache_one;` 的作用域是 http/server 级（可被 location 级 `proxy_cache off` 覆盖） | 若是 location 级且已有更具体匹配，需按 nginx 匹配优先级重新排 location 顺序 |
| **K4** | `sudo tail -3 /www/wwwlogs/audio-range-diag.log` | 诊断日志仍在写、字段含 `range/ifrange/cr/ar/etag/lm/ua/request_id` | 不写则先修诊断日志，否则 L1–L2 无法判读 |

**K2 的关键机制**：nginx 的 `proxy_set_header` 是数组型指令，**子 location 一旦出现任意一条，父级（http/server/`proxy.conf`）的 header 全部继承失效**。所以片段必须自己列全，并显式 `proxy_pass_request_headers on`。

## 三、补强后的音频专用 location（可复制；`proxy_pass` 已按 K2 实测填生产值）

```
location ~ ^/api/miniapp/books/[0-9]+/audio$ {
    proxy_pass http://127.0.0.1:8002;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_pass_request_headers on;
    proxy_set_header Range $http_range;
    proxy_set_header If-Range $http_if_range;
    proxy_read_timeout 120s;
    proxy_cache off;
}
```

| 参数 | 作用 |
|---|---|
| `location ~ ^/api/miniapp/books/[0-9]+/audio$` | 正则只圈音频端点；`$uri` 不含 query，短票不进匹配 |
| `proxy_cache off;` | **核心**：该路径不进 `cache_one`，nginx 不再为填充缓存剥离 Range |
| `proxy_pass_request_headers on;` | 显式放行客户端请求头，防止全局 `proxy.conf` 关掉 |
| `proxy_set_header Range $http_range;` | nginx 官方给的透传正解；客户端无 Range 时 `$http_range` 为空，nginx 不会发空头 |
| `proxy_set_header If-Range $http_if_range;` | 同上，避免后续条件 Range 再被吞（Starlette 的 `_should_use_range` 依赖此头） |
| `proxy_set_header X-Forwarded-Proto $scheme;` | **逐字沿用生产现有 `/api/`（K2 实测）**；模板 `deploy/nginx/dmkwords.conf.template:72` 写死 `https`，443 server 下 `$scheme=https` 等价，**不是安全差异**；采用 `$scheme` 是为遵守"逐字沿用生产"而非防漏洞。此差异本身是"模板 ≠ 生产"的第二个实例，见 §七 |
| `proxy_read_timeout 120s;` | 与 server 级 `:47` 一致；是"两次读间隔"而非总时长，慢网持续有数据不会触发 |
| `proxy_http_version 1.1;` | 与既有 `/api/` 一致 |

**为什么必须带 `Range`/`If-Range` 两行**：nginx 官方邮件列表（Maxim Dounin, 2010-04-05）明确"nginx removes Range header (as well as several other headers) before passing request to upstream to make sure full response will be cached"，给出的正解即 `proxy_cache_key` 含 `$http_range` + `proxy_set_header Range $http_range;`。本方案用 `proxy_cache off` 消除剥头动机，再额外透传做双保险。

**"缓存纯负收益"的口径订正（v2）**：上轮审查曾以"URL 带 `?ticket=`、默认 `proxy_cache_key` 含 `$request_uri` → 每次 key 不同 → 缓存永不命中"作为主论据。开发方补充成立：上游 `Cache-Control: private, no-store`（`backend/middleware/media_cache.py:66-70`）本身就会阻止 nginx 存储该响应，**结论"纯负收益"成立，但不必依赖 ticket-key 这一点**，且不应把 ticket-key 当作唯一机制写进交接卡。

## 四、执行顺序与回滚

```bash
# 1) 改 vhost（仅新增上面的 location，其余内容一字不动）
# 2) 语法检查，不通过立即回滚（绝对路径，避免 PATH 差异；/usr/bin/nginx 为软链）
ssh ecs 'sudo /www/server/nginx/sbin/nginx -t'
# 3) 平滑 reload（已有连接不中断）
ssh ecs 'sudo /www/server/nginx/sbin/nginx -s reload'
# 4) 留存变更后快照，供回滚比对
ssh ecs 'sudo /www/server/nginx/sbin/nginx -T > /tmp/nginx-T-after-20261230.txt'
# 5) 秒回滚（出现任何异常即执行，再回报甲方）
ssh ecs 'sudo cp /www/server/panel/vhost/nginx/saisenyoo.cn.conf.bak.20261230 /www/server/panel/vhost/nginx/saisenyoo.cn.conf; sudo /www/server/nginx/sbin/nginx -t && sudo /www/server/nginx/sbin/nginx -s reload'
```

**回滚触发条件**：`/health` 异常、`/api/` 非音频端点报错、音频端点 5xx/502、诊断日志断流、K2 中任一 header 丢失导致鉴权失败。

## 五、L1–L4 判读表与命令

### 5.1 L1 链路（**诊断日志判定为主，无需任何凭证**）

**主判据**：用现有 0.1.51 真机播一次 book 1390 / book 2312，直接读 `audio-range-diag.log`，不构造测试 URL、不从日志/DB/环境挖短票（项目红线：不读令牌/凭证）。

```bash
ssh ecs 'sudo tail -20 /www/wwwlogs/audio-range-diag.log'
```

| 判据 | 通过 | 不通过 |
|---|---|---|
| 开场探测 | `range="bytes=0-1"` 且 `status=206` | 仍 200 → 配置未生效，回到 K1/K2/K3 |
| `cr` | 非空、`bytes 0-1/<size>` | 缺失 → 上游仍未收到 Range |
| `body_bytes_sent` | **≈2**（诊断格式含该字段） | 全文件大小 → 与修复前 64,233/80,617 B 同形 |
| 诊断日志 | 字段完整、持续写入 | 断流 → K4 |

**可选**：仅当甲方主动提供**临时测试 URL/短票**时，才做受控 `curl -H 'Range: bytes=0-1'` 对照，额外核 `Content-Length: 2`；不提供则 L1 以上表判定，效果等价（诊断格式已含 `status`/`cr`/`$body_bytes_sent`）。

> **禁止判据（v2 新增）**：**不得用 `urt` 与 `rt` 的差值证明"缓存已关/缓存填充"**。`proxy_buffering` 默认 `on` 时，即使 `proxy_cache off`，nginx 仍会快速从本机上游读完响应、再按客户端速度慢发，`urt≈0.04s` / `rt≈20s` 的形态修复后可能原样存在。判定只能用 `status=206` + `cr` 非空 + `body_bytes_sent=2`。上轮审查中"该形状证明缓存填充"的归因已撤回。

本地源码依据：`starlette 1.6.0` 的 `FileResponse._parse_range_header('bytes=0-1', 2662652)` → `[(0,2)]`；`_handle_single_range` 构造 `status:206` + `content-range` + `content-length: 2`。

### 5.2 L2 核心（真机；探测 206 不等于修好）

**日志时间口径（必读）**：`dmkwords_noquery` 与诊断格式的 `$time_local` 是**请求结束时间**，开始 = 行时间 − `rt`。13:26:52 的 `rt=60.016s` → 开始约 13:25:52（会话起点），13:27:02 的 `rt=69.2s` → 约 13:25:53，13:25:37 的 `rt=20.369s` → 约 13:25:17（探测时刻）。**不按此反推会误判"请求在会话之外"。**

```bash
# 只读判读：列出测试时窗内所有音频请求的关键字段（诊断格式本身不含 query/ticket）
ssh ecs 'sudo awk "$0 ~ /\/api\/miniapp\/books\/[0-9]+\/audio/ {print}" /www/wwwlogs/audio-range-diag.log | tail -40'
```

| 判据 | 通过 | 不通过 |
|---|---|---|
| 开场探测 | `range="bytes=0-1"` → **206**、`cr="bytes 0-1/<size>"`、body≈2B | 见 L1 |
| **按需 Range（期望但非强制）** | 形态 A：`seek(220)` / 回拖 59、31 时刻出现 **`range="bytes=<offset>-"`** 且返回 206 → 记录偏移与返回字节；形态 B：**无任何新请求**、靠已缓冲数据直接落位 → 亦为成功，记为"本地缓冲落位" | 既无按需 Range、也无落位，仍只有 `range="-"` 全量 GET → 转 §六 分支 |
| 全量下载 | **0 条新增整文件 200 GET**（修复前 1,047,273/4,045,545 B、`rt>60s` 并发形态消失） | 仍出现整文件 200 全量流 → 根因未消除 |

> **v2 口径统一**：L2 允许/需记录按需 Range 206 请求，L3 因此**不再要求"0 条新 `/audio` GET"**，只要求"0 条新增整文件 200 GET"。两者不再冲突。

### 5.3 L3 行为（轨迹 + 日志）

```bash
ssh ecs 'cd /opt/dmkwords && .venv/bin/python scripts/playback_traces.py --sessions --limit 20'
ssh ecs 'cd /opt/dmkwords && .venv/bin/python scripts/playback_traces.py --session-id <sid> --json'
```

| 场景 | 判据 |
|---|---|
| book 2312 续播 220s | 无 `starttime-mismatch`；不出现 4 次 `retry-tap` 重建 context；落位时间可用 |
| book 1390 续播后回拖 59/31 | ≤1.5s 落位；**0 条新增整文件 200 GET**；允许/需记录按需 Range 206 请求（若有，按 L2 判读偏移与字节数，不判为不达标）；`seek-loading → seek-landed`、`cur≈target` |
| 探测与下载字节 | 不再出现 64,233 / 80,617 B 的"200 全量 + 客户端读窗口即断"形态；开场探测为 206/2B |

### 5.4 L4 边界回归

book 5 短书拖动、六档倍速（含 iOS 1.25x/1.5x/2x 的 10001）、拖动中切后台/锁屏/来电、完播拖末尾、退出重进；Android 与鸿蒙各跑一次主流程，确认音频路径配置变更无跨端副作用。

## 六、停止条件与分支决策

| 观测 | 结论 / 下一步 |
|---|---|
| L1 不通过 | 配置未生效 → 回到 K1/K2/K3，不叠参数 |
| **L1 通过、L2 无按需 Range、L3 落位成功** | 记为**形态 B（本地缓冲落位）**，视为通过；不得因"没出现 Range GET"判不达标 |
| **L1 通过、L2 无按需 Range、L3 仍失败** | 不再叠加 nginx 参数；转"服务端分片/HLS/偏移流"独立评估，**不得宣称根因修复** |
| L1 通过但仍有整文件 200 GET | 配置链路已生效但客户端未改用 Range → 结合 L3 判读，不叠加参数 |
| L2 通过、L3 仍失败 | `startTime`/缓冲区间假设由 0.1.52 的 B 方案裁定；B 失败再 0.1.53 做 C |
| L2/L3 通过 | 先回填证据，再谈是否仍需 0.1.52；**不据单次复测直接 commit/push/提审** |
| 任一端回归 | 立即回滚，回报甲方 |

## 七、治理教训回填（必须，不是可选项）

`docs/审查报告-全量-2026-10-12.md:33`（#14）当时已把「受保护媒体 `immutable` 缓存 → 取决于部署层是否有共享缓存（当前 nginx 模板无 proxy_cache）→ 归 C 组部署机核对」挂账；`docs/审查报告-全量-2026-10-15.md:64` 复核写「仍未动（nginx 无 proxy_cache，风险低；"归 C 组核对"无留痕）」。**两个月后正是这个未留痕的部署机核对项剥掉了 Range。**

要求：
1. 在 `error_list/错误记忆库-全项目-20260831.md` §273 补记或新开 §274，教训写成「**部署层实际生效配置（`nginx -T` / `proxy.conf` / vhost）必须纳入交接卡自检与门禁核对；模板无某指令不能推出生产无；C 组"部署机核对"挂账必须有留痕与关闭判据**」；
2. 把 `docs/审查报告-全量-2026-10-12.md` #14 标为**由本次事故闭环**（保留原文，加 banner）；
3. 交接卡「环境/接口关键点」补一行「生产 `proxy_cache` 由全局 `proxy.conf` 引入，音频路径已/未覆盖；`nginx -T` 快照路径」；
4. **补记"模板 ≠ 生产"的第二个实例**：`deploy/nginx/dmkwords.conf.template:72` 写死 `X-Forwarded-Proto https`，而生产实际是 `X-Forwarded-Proto $scheme`（K2 实测）。与 `proxy_cache` 一样属于部署层差异，进一步支撑"交接自检必须读 `nginx -T`/vhost，不得由模板推断"。

## 八、文档/台账回填清单与验证链

复测完成后按项目「文档先行」回填：任务包 329（新增取证结果与 L1–L4 结论）、`docs/25`、`docs/LEDGER.md`、`docs/README.md`、`docs/项目交接-20260824.md`、`error_list`（§七）、必要时 `docs/04` S818R/S821 备注。

本地侧验证（不改生产、不跑 dev 现场门禁）：
```bash
.venv/bin/python scripts/check_docs_code_alignment.py
.venv/bin/python scripts/check_error_memory.py
.venv/bin/python scripts/check_fake_assertions.py
git diff --check
```
生产配置变更本身**不影响**本地门禁；本附件落盘后上述检查必须全绿。`nginx -t` 输出、L1 curl 头、L2 日志片段、L3 轨迹 JSON 摘要贴进任务包证据节，**不得只写"已验证"**。

## 九、反例清单（出现即判执行不合格）

1. 改全局 `/api/` 或 `proxy.conf` 的 `proxy_cache`。
2. 诊断格式记 `$args`/`$request`/完整 query 或回显短票。
3. 未备份 vhost / 未取 `nginx -T` 就 reload。
4. `proxy_pass` 直接写 `127.0.0.1:8002`（本地 dev 端口），未与生产 `/api/` 核对。
5. 子 location 漏 `proxy_pass_request_headers on` 或漏继承 header，且未做 K2 比对。
6. 只看到"探测 206"就宣称"续播/回拖已修好"。
7. 把 L2 的日志行时间当请求开始时间（未减 `rt`）。
8. 复测期间改 `reader.js`、上传 0.1.52、commit/push/提审/发布。
9. 提前撤销 `audio-range-diag.log` 导致 L2 无法判读。
10. 把"未验证"写成"已解决"，或把推断写成实测。

## 十、证据索引

| 证据 | 位置 |
|---|---|
| 实机 Range 探测与 200 全量 | `/www/wwwlogs/audio-range-diag.log`，13:25:17（book 1390）/13:26:04（book 2312）；会话 `mmy9oyb774-hsr9108v` / `mmy9oz2mz5-7dbmhqyj` |
| 生产日志路径与 vhost | `docs/项目交接-20260824.md:15-16`、`docs/legacy-attic/old-audits/审查送审包-20261126.md:65` |
| nginx 模板 `/api/` location（普通前缀、无 `^~`） | `deploy/nginx/dmkwords.conf.template:66-73`；server 级 `:47` `proxy_read_timeout 120s`、`:50` access_log、`:72` X-Forwarded-Proto |
| 剥 Range 的官方依据 | nginx 官方邮件列表 2010-04-05（Maxim Dounin）https://nginx.org/pipermail/nginx/2010-April/019664.html ；iPhone `range 0-1` 同款现象 2012-04-26 https://nginx.org/pipermail/nginx/2012-April/033522.html |
| Starlette Range 能力 | 本地 `.venv` `starlette 1.6.0` `FileResponse._parse_range_header` / `_handle_single_range` 源码实证 |
| 音频端点与响应头 | `backend/domain/reading/miniapp_router.py:379`（`FileResponse`）；`backend/middleware/media_cache.py:66-70`（audio 200/206 `private, no-store`） |
| 历史挂账未闭环 | `docs/审查报告-全量-2026-10-12.md:33`、`docs/审查报告-全量-2026-10-15.md:64` |
| 当前批次状态 | `docs/任务包-20261230-批329-iOS续播重试复用与startTime清理.md`、`docs/25-体验版部署记录-20261029.md:1899`、交接卡 v217.6.98 |

## 十一、收尾补强（2026-12-30 14:00，外部专家第二轮复核）

> **性质**：本段是「生产修复已应用、L1–L3 已通过」之后的**收尾施工依据**（模板固化 / 诊断日志清理 / 口径回填 / 提交流程）。不含生产变更动作本身；**§11.5 的生产清理仍需甲方单独一句明确授权**，§11.6 第 ⑦ 步 commit/push 亦单独授权。
> **来源**：开发方 13:54 收尾计划 + 专家 13:54「有条件认可，先补 5 项」+ 开发方 13:58 逐条反馈 + 专家 14:00 复核的 4 处补强。

### 11.1 改断言的合规判据（防触碰「不弱化断言」红线）

`tests/unit/test_prod_skeleton.py:203` 现为 `assert "proxy_set_header X-Forwarded-Proto https;" in body`；生产 `/api/` 实际为 `$scheme`（K2 实测），模板 `/api/` 仍为 `https`。**选定方案：两份模板 `/api/` 与新增音频 location 统一为 `$scheme`，同步改该断言。** 这是同强度口径同步，不是弱化，但必须能自证：

| 必须 | 禁止 |
|---|---|
| 只把字面值 `https` → `$scheme`，保留 `in body` 结构 | 改成 `assert "X-Forwarded-Proto" in body` 之类弱断言 |
| 同函数其余 6 条断言一条不删（`:199/201/204/205/206/208`） | 删行、注释掉、加 `pytest.skip` |
| docstring 保持「覆盖式 XFF + 花括号配平 + 与 TRUSTED_PROXY_COUNT=1 成对」语义 | 放宽 `body.count("{") == body.count("}")` 配平 |
| diff 里附 `nginx -T` 快照证据行，注明「与生产 K2 实测一致」 | 静默改断言不留证据 |

**验收判据**：改后 `test_prod_skeleton.py::test_nginx_template_overrides_xff` 与 `test_batch283_nginx_static_20261214.py` 全绿；`git diff -- tests/unit/test_prod_skeleton.py` 中该文件变更**只有那一行字面值**。

**同时必须满足 1-A**：两份模板逐字节一致（`diff -u deploy/nginx/dmkwords.conf.template nginx/nginx/dmkwords.conf.template` 无输出），已有 `test_two_templates_are_identical` 断言 → 只改一份必红。

### 11.2 清单 +2 必须由一次真实收集产生

新增断言建议放 `tests/unit/test_batch283_nginx_static_20261214.py`（已有 `TEMPLATES` 列表与 `re.search(location … body)` 范式），用 `@pytest.mark.parametrize("path", TEMPLATES)` → 产生 **2 个新 nodeid**。至少断言：音频 location 存在、`proxy_cache off`、`Range`/`If-Range` 透传、`proxy_pass_request_headers on`、4 条头齐全。

```bash
# 加完断言后：由真实收集产生清单，不要手改 JSON 数字
.venv/bin/python scripts/check_test_inventory.py --write
grep -n '"count"' tests/test_inventory.json          # 期望 2354
grep -n 'min_passed' scripts/gate_baseline.json      # 同步抬到 2354
.venv/bin/python scripts/check_test_inventory.py
```

`scripts/check_test_inventory.py:117-132` 的 `--write` 规则是「老清单 ∪ 本次收集 − 已声明豁免」，CI 侧 `git diff --exit-code -- tests/test_inventory.json` 保证清单只能来自一次真实收集；抬 `min_passed` 属**新增用例合规抬基线**，须在简报明说「+2 来自参数化的 2 个 nodeid」。

### 11.3 S821 两列一起改（不能只改预期列）

`docs/04-模块交付顺序与手动验收手册.md:4138` 当前**操作列**写「三端（iPhone/Android/鸿蒙/开发者工具）真机：…」、**预期列**写「三端一致」。按甲方口径：

- 操作列：把鸿蒙/开发者工具标为「**待补测（无机器）**」，保留 iPhone/Android 已执行项；
- 预期列：改为「**iPhone/Android 甲方确认通过；鸿蒙无机器未实测，按甲方同意记通过，待补测挂账**」，删/改写「三端一致」；
- 同文件 `:4128` S818R（0.1.49）行的「**0.1.52 起 iOS 重试复用同一播放器 context**」补标「**候选未上传**」；
- LEDGER 用既有 `ACCEPTED` + 备注（`:11` 只有 `MANUAL_TEST/ACCEPTED/OPEN/DEFERRED`，**不造新状态词**），不写成三端全部实测；
- 审查报告 #14 闭环 banner **已落盘**（`docs/审查报告-全量-2026-10-12.md` 顶部注记、`10-15.md:64` 划掉改更正），**不要重复改**。

### 11.4 批 327 任务包补「0.1.52 候选」标注

`docs/任务包-20261229-批327-iOS续播startTime未生效修复.md:21/22/32` 已按批 329 同步成「复用同一 `InnerAudioContext`，原『新 context』口径作废」，但**没有标注该契约对应未上传的 0.1.52**（文件里只有 `:36` 的 0.1.49 候选历史表述），线上 0.1.51 仍是新建 context。

**必须补一行**：「本契约随 0.1.52 候选落地、未上传；线上体验版 0.1.51 仍为新建 context」。否则在"测试即规格"的项目里会出现 **selftest 断言锁候选行为、线上跑旧行为**的口径错位且无留痕。与 §11.6 第 ⑤ 步的「main 含未上传候选」标注同源。

### 11.5 第 2 步生产清理防呆（需甲方单独授权）

在 §四 的 `nginx -t`/reload 流程之外，追加三条：

```bash
# ① 先定位三行实际所在文件；若 map/log_format 不在 vhost，按定位文件删
sudo /www/server/nginx/sbin/nginx -T | grep -n 'audio_diag\|audio_range_diag\|audio-range-diag'
# ② 删除后零引用再语法检查
sudo /www/server/nginx/sbin/nginx -T | grep -n 'audio_diag\|audio_range_diag\|audio-range-diag'   # 期望无输出
sudo /www/server/nginx/sbin/nginx -t
# ③ reload 后确认音频 location 未被误删（8 项完整）
sudo /www/server/nginx/sbin/nginx -T | grep -A12 'location ~ ^/api/miniapp/books/'
```

| 防呆点 | 判据 |
|---|---|
| 定位作用域 | `map`/`log_format` 只能在 http 上下文；宝塔可能放在独立 conf。**不得假定三行都在 vhost** |
| 防误删相邻行 | `grep -A12` 输出含 `proxy_cache off`、4 头、`Range`/`If-Range`、`proxy_pass_request_headers on`、`proxy_read_timeout 120s` |
| 旧 worker 句柄 | reload 平滑，旧 worker 短期仍持有诊断日志句柄；**不能立即判"日志断流失败"**，设等待窗口 |
| 206 验证不得挖凭证 | 用现有 0.1.51 真机播一次，看主日志 `/www/wwwlogs/saisenyoo.access.log` 出现 206、诊断日志不再增长；401 可用无凭证请求，206 需要有效短票 |
| 磁盘日志文件 | `/www/wwwlogs/audio-range-diag.log` 是取证证据，**删除需另行授权**，不要顺手 `rm` |
| 备份命名 | 清理前备份 = "音频修复 + 有诊断日志"；清理后备份 = "音频修复 + 无诊断日志"，**两份区分命名**，回滚目标是后者 |

### 11.6 七步执行顺序（与甲方 13:58 确认一致）

| 步 | 动作 | 护栏 / 授权 |
|---|---|---|
| ① | 定 `X-Forwarded-Proto` 口径：两模板 `/api/` + 新音频 location 统一 `$scheme`，改 `test_prod_skeleton.py:203` | §11.1 判据 + 1-A 两模板同步；**本地可开工** |
| ② | 两模板加音频 location（8 项）+ 模板注释写明「模板自身无 proxy_cache，此 `off` 为防御性冗余」「模板没有的指令不代表生产没有，部署前查 `nginx -T`/全局 `proxy.conf`」 + 参数化 pytest + 清单/基线 +2 | §11.2；**本地可开工** |
| ③ | 备份 → `nginx -T` 定位 → 清理诊断日志三行 → `nginx -t` → reload → 真机确认主日志 206 且诊断日志停写 → 清理后备份/快照 | §11.5；**生产配置变更，需甲方单独授权** |
| ④ | **先改** S821 两列 / S818R 候选标注，**再回填** LEDGER（ACCEPTED+备注）、交接卡、`docs/25`、`error_list` §273、L4 边界结果 | §11.3；banner 不重复改 |
| ⑤ | 方案 A：标注「**main 含未上传 0.1.52 候选；线上体验版是 0.1.51**」，挂「下次上传前同步 `BUILD_TAG`」；**先不上传 0.1.52** | §11.4；**明确否决选项 B**（`reader.js`/selftest 累积批 327/328/329，行级剔除风险高） |
| ⑥ | `gate.sh quick` 必绿 → 按 `CLAUDE.md §八` 判级决定是否本机 `full`（独占锁、勿并发）→ 按 `docs/19-门禁后现场恢复手册.md` 做 `dev.sh restart` + 三项核验 | 最终以推送后 CI full 为准 |
| ⑦ | 甲方明确授权后 `commit → push`，CI full 绿 | **不改生产后端、不重新部署**；后续另批评估全局 `proxy_cache` 对其它 `/api/` 的影响与 0.1.52 上传计划 |

### 11.7 反例补充（§九 之后追加，出现即判不合格）

11. 把 `test_prod_skeleton.py` 断言改成宽泛匹配或删行（触碰「不弱化断言」红线）。
12. 手改 `tests/test_inventory.json` / `gate_baseline.json` 的数字而非由 `--write` 真实收集产生。
13. 只改 S821 预期列、操作列仍要求"三端真机"，或把鸿蒙写成"已实测"。
14. 批 327 任务包未标「0.1.52 候选未上传」，导致文档/断言与线上行为错位无留痕。
15. 假定 `map`/`log_format` 都在 vhost 里、删后不核零引用、不核音频 location 完整性，或顺手 `rm` 诊断日志文件。
16. 未授权就执行第 ③ 步生产清理，或第 ⑦ 步 commit/push。

### 11.8 本段验证链

```bash
diff -u deploy/nginx/dmkwords.conf.template nginx/nginx/dmkwords.conf.template   # 无输出
.venv/bin/python scripts/check_test_inventory.py
.venv/bin/python scripts/check_docs_code_alignment.py
.venv/bin/python scripts/check_error_memory.py
.venv/bin/python scripts/check_fake_assertions.py
git diff --check
```

回填任务包/交接卡若出现 `proxy.conf`、`nginx -T` 等词被 `check_docs_code_alignment` 的 `PATH_RE` 判悬空，按检查器自身规则用 `<!-- docs-code-ignore: … -->` 豁免（本附件头部已示范）。

---

> 微信官方组件/基础库相关规则以官方文档最新为准；本附件所有生产操作均待甲方明确授权，作者未执行任何生产变更。
