# docs/18 — API 答题规范（2026-09-03，T28/S2）

> **定位**：前后端对 API 的"答题规范"——状态码怎么映射、错误长什么样、字段怎么命名、
> 改接口走什么流程。全部内容从代码实测提取（源文件标注），禁止凭记忆写。
> 配套：T27 契约快照（docs/api/openapi.json + gate [8] diff 检查）。

---

## 一、状态码映射表（源：backend/common/exceptions.py 全 9 类，实测）

| 异常类 | HTTP | 语义 |
|---|---|---|
| `UnauthorizedError` | 401 | 未认证（token 缺失/无效/过期） |
| `ForbiddenError` | 403 | 权限不足（RBAC 拒绝；可带 error_code） |
| `OwnershipError` | 403 | 归属权校验失败（数据不属于当前家长，P0-F1 体系） |
| `NotFoundError` | 404 | 资源不存在 |
| `PaymentError` | 402 | 支付相关错误 |
| `BadRequestError` | 400 | 请求参数错误（通用） |
| `ConflictError` | 409 | 数据冲突（重复创建 / 状态机非法跳转 / 唯一约束） |
| `ValidationError` | 422 | **业务层**参数校验失败（区别于 Pydantic 校验，见 §二） |
| `RateLimitError` | 429 | 请求频率超限（T8 限流接线） |

**强制链路**（物理强制，不靠自觉）：
- Service 层只抛 `BusinessException` 体系异常，自带状态码语义；
- 全局处理器 `business_exception_handler` 于 `backend/main.py:114` 注册〔**2026-10-27 订正**：原写 `:42`（2026-10-22 改 `:108`）——该行随批次继续下移，引用时以 `grep -n business_exception_handler backend/main.py` 为准〕
  （`app.add_exception_handler(BusinessException, ...)`），统一转换 JSON 响应；
- **Router 层禁 try/except、禁 raise HTTPException、禁直接操作 ORM**
  ——`scripts/verify_architecture.py` 机械执法（T6 后含 miniapp_router）。

**唯一例外：外部回调端点**（2026-10-08 WM12-A 起，`/api/pay/wechat/notify`）。
它的状态码不是给自家前端看的，而是给**微信的重试策略**看的——微信只认 `200`（停止重试），
4xx/5xx 都会触发重试（最长 24 小时）。所以该端点：

| 情况 | HTTP | 响应体 |
|---|---|---|
| 入账成功 / 幂等重复 / 乱序忽略 / 非成功状态 / 迟到支付（已留痕待人工） | 200 | `{"code":"SUCCESS","message":"..."}` |
| 验签不通过 / 验签不可用（缺平台证书） | 401 | `{"code":"FAIL",...}` |
| 报文无法解析 / 解密失败 / 金额不符 | 400 | `{"code":"FAIL",...}` |
| 订单不存在 | 404 | `{"code":"FAIL",...}` |
| 支付单号已被别的订单占用 | 409 | `{"code":"FAIL",...}` |
| 线上支付未开启 | 503 | `{"code":"FAIL",...}` |

判定逻辑全在 `backend/domain/identity/payment_service.py`（`handle_notify` 返回 `(状态码, 响应体)`），
Router 只照搬——**回调必须永远有明确应答**，抛异常等于让微信无限重试（旧项目 L2-008 教训）。

**同一入口也收退款结果通知**（WM12-B，2026-10-08）：按报文 `event_type` 分派 `REFUND.*`——
`REFUND.SUCCESS` 落"已退款"、`REFUND.CLOSED/ABNORMAL` 记失败、`PROCESSING` 保持执行中；
按 `out_refund_no` 反解退款单，**已退款的重复或迟到失败通知一律 200 忽略**（乱序守卫 F-031）。
微信商户平台把支付与退款两个通知地址都配到 `/api/pay/wechat/notify` 即可。

**退款通知的两条加固**（WM12-C 整改，2026-10-08 审查 P1-7/P2-14）：

| 情况 | HTTP | 行为 |
|---|---|---|
| `REFUND.SUCCESS` 携带的退款金额 ≠ 退款单申请金额 | 400 + `payment.anomaly` 审计 | **不落终态**（钱数不符必须人工核对；照抄微信回调金额会把整单误标已退） |
| 退款单当前状态不可推进（如 `pending`/`rejected`/`cancelled` 收到退款通知） | 200 忽略 + 审计 | 本地状态问题重试不会自愈——抛错只会让微信重发 24h（旧项目 L2-008 教训） |


## 二、错误响应形状（显式声明——F-M2 `[object Object]` 事故的根因规范）

**形状 A：BusinessException（业务异常）**

```text
{"detail": "<中文消息>", "error_code"?: "<结构化码>"}
```

**形状 B：Pydantic 参数校验失败（FastAPI 框架默认，422）**

```text
{"detail": [ {"loc": ["body", "field"], "msg": "<英文消息>", "type": "<类型>"}, ... ]}
```

⚠️ **detail 有两种形状：字符串（形状 A）或数组（形状 B）——前端处理 422 必须兼容
两者**（数组取首条 `msg`）。F-M2 事故根因即形状 B 从未被声明，小程序 toast 渲染
`[object Object]`。双端规范：
- admin-web：`src/api/client.ts` 已修（FormData Content-Type + 422 detail 数组取首条）
- miniapp：`utils/request.js` 已修（同款，T26/F-M2）

**新增校验的原则**：能用业务语义表达的一律在 Service 层抛 `ValidationError`（形状 A，
中文消息家长/馆员可直接阅读）；形状 B 是 Pydantic 类型层的兜底，消息为英文，不面向用户展示。

## 三、error_code 结构化码机制

- 通道：`BusinessException(message, code, error_code=...)` → 响应多一个 `error_code` 字段，
  前端据此触发专用交互（区别于纯文案 toast）。
- **现状实测（2026-10-24，第九轮 E 批订正）**：机制就绪，**已有生产方**——
  `backend/domain/identity/guards.py::check_audio`（经 `require_member_action` 调用；音频错误码在 `guards.py:167` 抛）在 403 时抛
  `error_code=f"audio.{reason}"`（`audio.off_shelf` 等），小程序在
  `miniapp/utils/request.js` 按 `error_code` 分流（带码的 403 交给调用方做 UX、不弹通用 toast）；
  第九轮 A 批的 `check_event_contract` 同族对账亦覆盖该面。
  **历史沿革**：原写「全库零实际 raise 点」是 2026-09-03 的实测，2026-10-15 大审查 P1 #12 接线后该表述已过期。
- 预定码：`consent_required`（隐私协议未同意场景）仍未接线（FEAT-006 挂账）。
- **纪律：新增结构化码必须先在本节登记**（码名 + 触发场景 + 前端预期行为），
  禁止直接裸写——错误码是前后端契约，登记即生效。

## 四、命名与路径约定（实测提取）

- 字段命名：`snake_case`（Pydantic model → JSON 全链一致；schema.d.ts 生成同款）。
- 路径前缀：`/api/admin/*`（管理端，`require_perm`/`require_super_admin` 声明式鉴权）
  vs `/api/miniapp/*`（家长端，`get_current_parent` / query token 传图/音频组件）。
- 分页参数统一口径（实测：admin/billing、admin、catalog router 均为）：

```text
page: int = Query(1, ge=1); page_size: int = Query(20, ge=1, le=100)
响应：PaginatedResponse{items, total, page, page_size}
```

  ✅ **miniapp 侧已全部清偿（2026-10-27 复核）**：`identity/miniapp_router.py:182`、
  `reading_circle/miniapp_router.py:46`、`reading/miniapp_router.py:63`（原写 :58，T29 sweep 已改）
  均为 `Query(1, ge=1)`，无裸默认值残留。
  **另注（2026-09-20，2026-10-27 订正行号）**：`GET /activities/past` 用的是
  `limit/offset` 轻分页（`activity/miniapp_router.py:38-39`，已钉 `Query(30, ge=1, le=100)` /
  `Query(0, ge=0, le=10000)`，2026-10-22 原写 :34-35、原写 :27-28），既不是 `page/page_size` 也无裸默认——
  它刻意沿用"列表取一段"的轻分页（往期回顾只需前 30 条），**不是笔误**；要统一口径时一并改它。
- 媒体流（音频/封面/报告图）：query token 传鉴权（`?token=`），组件无法带
  Authorization 头的历史约束；归属校验见 P0-F1/T25。
- **媒体消费点纪律（2026-09-09 增补，封面三断链教训）**：新增媒体字段（cover_url 类）
  的全部消费端（管理端 `<img>`/小程序 `<image>` 各页面）必须逐一接 token 拼 URL——
  miniapp 走 `media.fullUrl()`（utils/media.js），admin-web 走对应 `xxxUrl()` helper 拼
  query token。交付时附消费点清单（错误记忆库锚定）。
  **破缓存**：媒体 URL 现自带 `?v=<文件名片段>`（`backend/common/file_utils.py` 的
  `media_version`/`book_cover_url`/`activity_cover_url`）——`<image>` 按 URL 缓存，换图后
  不带 v 用户永远看旧图；消费端新增小程序 `miniapp/libs/qrcode.js`、`miniapp/libs/code128.js`、
  `miniapp/utils/ticket-code.js`。
- **两条 token 渠道，别混用（2026-09-20 实缺陷教训）**：小程序 `<image>` 必须走
  `media.fullUrl(url, true)`——**第二参 true 才是"绝对 URL + token"**，漏了它拿到相对路径 → 图全裂；
  管理端 `<img>` 走 query token 渠道 `authorize_media`（`xxxUrl()` helper 拼 `?token=`），
  **且必须用 admin 自己的端点**：拿家长 token 的 miniapp 端点去喂管理员 token 会 **401**（两类 token 不通用）。
  活动图文配图正好两条渠道各一份，翻车就翻在这里（错误记忆库 §八十五）。
- **2026-09 增补端点族**（契约快照执法，改动必须走 contract-change 两步显形）：
  `GET /api/miniapp/books/{id}/audio-permission`（播放入口预检，与 audio 流共享 guards
  判定）；`GET /api/miniapp/quiz/status-batch`（书架角标批量，IN 查询禁 N+1）；
  `GET /api/miniapp/activities/carousel`（首页轮播，有封面优先）；
  admin 活动 CRUD 扩展（detail/update/cover 上传——activity_type 禁改、名额下限 422）。
- **2026-10-21 增补（业务口径下发）**：`GET /api/miniapp/configs`（**公开端点**，无鉴权——
  登录页验证码倒计时要用）下发小程序**展示口径**：`reservation_hours` / `audio_finish_threshold_percent` /
  `observation_period_days` / `transfer_review_timeout_hours` / `renew_limit` / `renew_days` /
  `sms_send_interval_seconds` / `quiz_questions_per_book` / `quiz_max_attempts` /
  `activity_refund_cutoff_hours`（值来自配置中心同一份数据，60 秒 TTL 缓存）。
  纪律：**只下发展示口径，不下发服务端判据**——前端拿到的数字只是文案依据，
  动作发生时仍由服务端判定（口径清单唯一来源：`identity/miniapp_router.py` 的
  `MINIAPP_CONFIG_KEYS`，加口径只改那一处 + schema）。
- **2026-09-20 增补（活动图文详情 + 往期回顾）**：
  `PUT /api/admin/activities/{id}/detail-blocks`（图文全量覆盖写；**活动开始后/结束后仍可编辑**——纯展示字段，
  与 `PUT /activities/{id}` 的守卫刻意分开）·
  `POST /api/admin/activities/{id}/detail-images`（配图上传，口径 `activity_detail` = 长边 ≤1200 JPEG）·
  `GET /api/admin/activities/{id}/detail-image?name=&token=`（**管理端编辑器预览**，query token 渠道走
  `authorize_media`；路径校验与小程序端点同源 `detail_blocks.resolve_image_file`）·
  `GET /api/miniapp/activities/past`（往期活动回顾，**按"开始已过 24h"取数**，见 `service.PAST_AFTER_HOURS`）·
  `GET /api/miniapp/activities/{id}/detail-image?name=`（配图出图，**只接受 basename**，目录服务端写死 +
  文件名前缀必须等于活动 id → 路径穿越与越权同时封死；家长 token 渠道，query token 或 Authorization 头均可）。
  注：`PUT …/detail-blocks` 的响应是**原始块**（图片为相对路径），不是渲染视图——要让前端展示时须自己拼 URL。
- **2026-09-21 增补（仪表盘图形区）**：`GET /api/admin/dashboard/charts?days=&top=`
  （近 N 天借还趋势「连续日期序列、缺日补 0」+ 近 30 天热门书 TOP + 会员构成聚合；与 `/dashboard` 分开是为了让**图形区独立刷新**——投屏场景 60 秒轮询，不必连带拉待办与配置变更）。
- **2026-09-21 增补（借阅台扫码闭环，任务包 A–D 批）**：
  `GET /api/admin/circulation/children/by-code/{member_code}/card`（扫会员码取卡片；**必须声明在 `/{child_id}/card` 之前**——
  否则 `by-code` 会被当成 int 路径参数解析；码不合法 422 与查无此人 404 **分开报**，馆员分得清"扫错码"还是"没建档"）·
  `POST /api/admin/circulation/scan`（**扫码统一判定**：`member` 扫到会员码 / `borrow` / `return` / `checkout` 自己的预约自动核销；
  **不能办的情况一律走 409/422 异常**（别人借出/别人预约锁定/维护/遗失），不新增第二套错误协议）·
  `GET /api/admin/circulation/records`（借还记录：分页 + 关键词/状态/时间段，含**借出与归还操作人**）·
  `GET /api/admin/circulation/records/export`（xlsx，**按当前筛选**导出，非全量）·
  小程序 `children` 载荷（`identity/auth.py` 单一序列化出口）新增 **`member_code`**（会员码：M+8 位随机+校验位，客户端只展示不派生）。
- **2026-09-12 增补端点族（WM15-A/B + fix33，路径与参数均为代码实取）**：
  `GET /api/miniapp/circle/posts`（`child_id` 必传 → `liked_by_me` 随当前孩子；`likers[].level`；
  帖 1 的 `likers` 含**合成的馆长条目** `{child_id:0, level:"GM", is_admin:true}`）；
  `POST|DELETE /api/miniapp/circle/posts/{post_id}/like`（**破坏性变更**：`child_id` 必传，
  缺失 → 422「请先选择孩子」，Pydantic 层 `child_required`；唯一索引 `(post_id, child_id)`，兄弟可各赞各的）；
  `GET /api/miniapp/circle/children/{child_id}/profile`（孩子名片页，隐私红线：无中文名/家长名/手机号/生日，
  只回 `is_birthday` 布尔）；`GET /api/miniapp/circle/children/{child_id}/poster`（分享海报，
  **`image/jpeg`**，PNG 723KB → JPEG ~57KB，覆盖写并清旧 `.png`）；
  `GET /api/miniapp/circle/posts/{post_id}/thumb|image`（双规格媒体，走 `?token=` 拼装）；
  `PUT /api/miniapp/children/{child_id}/avatar`（内置头像白名单 = `art_avatar.ITEMS` ∪ `art.AVATAR_IDS`，空串=清空回默认；
  馆方专属 `gm_*` 资产**不在**白名单）；
  `GET /api/miniapp/notifications?scene=circle.liked`（场景过滤 + 深链数据面 `ref_type`/`ref_id`/`actor_name`；
  `ref_type=circle_admin` 标识馆长亲赞）。
- **其他已上线端点（2026-09-12 补充，均在契约快照 openapi.json 内）**：
  `GET /api/miniapp/growth/passed-books`（书架「已通过」页签，`child_id` 必传；源
  `backend/domain/growth/miniapp_router.py:76`（2026-10-22 订正，原写 :75），服务 `passed_books_service.py`）；
  `GET /api/miniapp/withdrawals/{request_id}/settlement`（退会审核通过后家长查看可退明细，
  `child_id` 必传；源 `backend/domain/identity/miniapp_router.py:263`（2026-10-22 订正，原写 :172））。
- **2026-09-16 增补**：`GET /api/miniapp/children`（家长名下孩子列表，供小程序刷新本地缓存；
  **与登录载荷同源** = `identity.auth.children_payload`，字段 id/name/english_name/member_status/
  member_start/member_expire/avatar/level）。
  存在理由：小程序把登录返回的孩子列表缓存在本地，而点赞墙/阅读圈/排行榜走服务端实时数据——
  后台改了孩子头像后两处不一致（用户报障「点赞的头像跟我的页面的头像不匹配」）。
  **纪律：这份载荷只有 `children_payload` 一个出口**，新增字段必须两处同时可见（防字段漂移）。

### 4.9 2026-11-24 增补：管理端服务器资源监控（FEAT-091）

> 权限统一 `config.view`；只读，不写业务数据；响应只含聚合指标与进程名，**不含命令行/env/密钥/公网 IP**。
> 采集与页面口径见 `docs/legacy-attic/old-task-packages/任务包-20261124-服务器资源监控页.md`。

| 方法 | 路径 | 参数 | 说明 |
|---|---|---|---|
| GET | `/api/admin/system/live` | 无 | 实时快照；服务端缓存 3 秒 |
| GET | `/api/admin/system/history` | `hours`（默认 24，1–24） | 回看历史；聚合粒度按时长自适应（见下）；缓存 60 秒 |

`/live` 响应形状（字段名 snake_case，数值单位写在字段名里）：

```json
{
  "server_time": "2026-11-24T10:00:00",
  "host": {"hostname": "...", "os": "...", "kernel": "...", "uptime_seconds": 0, "cpu_count": 2},
  "cpu": {"percent": 2.1, "per_core": [2.0, 2.2], "load1": 0.01, "load5": 0.02, "load15": 0.05},
  "memory": {"total_mb": 1756, "used_mb": 886, "available_mb": 717, "cached_mb": 768, "swap_total_mb": 1024, "swap_used_mb": 0},
  "disk": {"total_gb": 40.0, "used_gb": 15.0, "free_gb": 24.0, "percent": 38.0, "inode_percent": 5.0, "read_kbps": 0.4, "write_kbps": 26.0},
  "network": {"rx_kbps": 2.6, "tx_kbps": 44.7},
  "process_count": 314,
  "processes": {"top_cpu": [{"pid": 1, "name": "systemd", "cpu_percent": 0.1, "rss_mb": 12.0}], "top_memory": []},
  "mysql": {"status": "ok", "connections": 12, "running": 2, "qps": 0.4, "slow_queries": 0},
  "services": {"backend": "ok", "mysql": "ok", "nginx": "ok", "scheduler": {"enabled": true, "running": true, "has_lock_conn": true, "watchdog": false}},
  "app": {"requests_1m": 3, "errors_4xx_1m": 0, "errors_5xx_1m": 0, "p95_ms_1m": 45, "window_seconds": 42.1, "requests_today": 120, "errors_today": 2}
}
```

`/history` 响应：`{"hours": 24, "step_seconds": 300, "points": [{"at": "...", "cpu_percent": 2.1, "load1": 0.01, "load5": 0.02, "load15": 0.05, "mem_used_mb": 886, "mem_total_mb": 1756, "mem_cached_mb": 768, "disk_percent": 38.0, "net_rx_kbps": 2.6, "net_tx_kbps": 44.7, "disk_read_kbps": 0.4, "disk_write_kbps": 26.0, "app_requests": 12, "app_4xx": 0, "app_5xx": 0, "app_p95_ms": 45}]}`。

### 4.10 2026-11-26 增补：运维探针 `/ready`（B2-1 双审查整改）

> 无权限要求（仅供本机/监控平台内网调用，不返回任何业务数据）；**不计入应用指标**（与 `/health` 同口径）。
> 语义分工：`/health` = 进程活着（**恒 200**，不查依赖）；`/ready` = **能不能受理业务**（任一判据不过 → 503）。

| 方法 | 路径 | 参数 | 说明 |
|---|---|---|---|
| GET | `/ready` | 无 | 就绪探针：`db`（`SELECT 1`）+ `scheduler`（在跑且握锁，`SCHEDULER_ENABLED=false` 时不判）+ `sampler`（`system_metrics` 最近一行 ≤ 300 秒） |

响应形状（200 = ready / 503 = not_ready，`checks` 里写明哪项不过、为什么）：

```json
{
  "status": "ready",
  "checks": {
    "db": {"ok": true},
    "scheduler": {"ok": true, "enabled": true, "running": true, "has_lock_conn": true, "watchdog": true},
    "sampler": {"ok": true, "age_seconds": 42.0}
  }
}
```

失败示例（调度器没起来）：`{"status": "not_ready", "checks": {"db": {"ok": true}, "scheduler": {"ok": false, "error": "调度器未运行或未持有锁连接（定时任务不会执行）"}, "sampler": {...}}}`。
外部探针（UptimeRobot 等）应改测 `/ready` 并断言 `status == "ready"`——只测 `/health` 会漏掉"进程活着、库连不上、定时任务全停"的半死状态（`docs/任务书-20261126-双审查合并整改.md` B2-1）。

- **应用计数窗口（2026-11-26 订正）**：`requests_1m/errors_*_1m` 是「距上次采样轮转以来的原始计数」，窗口长度由 `window_seconds`（0–60）给出；页面按 `count / window_seconds * 60` 折算成「次/分」再展示，**不要直接把原始计数当次/分**（轮转刚过会低估甚至显示 0）。`p95_ms_1m` 同属本窗口。
- **内存口径（2026-11-26 订正）**：`memory.total_mb` 是**内核可见总量**（`MemTotal`），不是云厂商标称值——2 GB 实例实测 **1756 MiB**（`crashkernel=auto` 预留 161 MiB + 内核/硬件保留约 130 MiB），属正常。Linux `used_mb` = `free` 的 used（total − free − buff/cache），`cached_mb` = buff/cache；macOS `used_mb` = total − available、`cached_mb` = 0。三者（used + cached + free）合计 100%，堆叠图不会溢出。
- **聚合粒度自适应**（2026-11-25 起，页面 30 分钟–24 小时区间共用本端点）：
  采样本身 60 秒一行，`step_seconds` 取 `60 / 120 / 300` 中「点数不超过 300」的最小值——
  `hours=1 → 60`（60 点）、`hours=6 → 120`（180 点）、`hours=12/24 → 300`（144/288 点）。
  `points[].at` 为桶起点（按 `step_seconds` 对齐）。`app_requests/app_4xx/app_5xx` 是桶内求和，
  页面按 `step_seconds/60` 折算成「次/分」；`app_p95_ms` 取桶内最大值。
- **排除面**：应用指标中间件只统计 `/api/` 路径，排除 `/health` 与 `/api/admin/system/*`（监控页自身 10 秒轮询不计入）。
- **断连不计 5xx**（2026-11-26）：客户端在响应头发出前断开/取消 → 不记录；handler 真抛异常 → 计 500。避免“用户关页面”把错误率刷高。
- **采样**：服务端每 60 秒写一行 `system_metrics`，保留 24h（上限 1440 行/天）；页面刷新不影响采样。
- **页面数据源**：10 分钟视图 = **进入页面先用 `/history?hours=1` 回填最近 10 分钟**（60 秒采样，约 10 点），再由 `/live` **每 10 秒追加实时点**（浏览器内滚动窗口，最多 60 点）；从长区间切回 10 分钟会再次回填，离开期间不留缺口；
  30 分钟/1 小时/6 小时/12 小时/24 小时视图用 `/history`（页面每 60 秒续一次，切回 10 分钟即停）。

## 五、契约工作流（改接口三步链，缺一步 gate 红或前端断）

1. **改后端**（schema/端点/响应模型）；
2. `python scripts/export_openapi.py`（更新契约快照，**单独 commit**，message 带
   `contract-change:` 前缀 + 变更端点列表）→ `cd admin-web && pnpm gen:api`
   （由**快照**重生成 `src/api/schema.d.ts`，前端类型同步）；
3. 前端适配调用点 + tsc 绿。

漏第 2 步 → gate [8] 红：**两步都在门禁里，各自有独立检查项**
（`export_openapi.py --check` 管后端快照；`pnpm gen:api --check` 管前端类型产物）；
漏第 3 步 → tsc 红。破坏性变更（删字段/改类型/删端点）在两步 commit 里显形，审查一眼可见。

> ⚠️ **口径更正（2026-09-20，fix44 R2）**：本条原先写"漏 `pnpm gen:api` → gate[8] diff 红（T27）"，
> **当时是错的**——T27 只比 `docs/api/openapi.json`，**全文不涉及 `schema.d.ts`**，前端类型漂移
> 门禁根本发现不了（实测 `schema.d.ts` 曾漂移 4 天）。现已补上第 [8] 步的第二条检查：
> `pnpm gen:api --check` 由快照生成临时文件与提交版**逐字节**比对，不一致即红。
>
> **契约源已统一为快照**（不再直连 `http://localhost:8002`）：直连要求先起后端，
> 检查进不了 CI；且本地会静默读到"当时起着的那个服务"的契约。
> 链路：**代码 →（gate[8]）→ `docs/api/openapi.json` →（gate[8]）→ `src/api/schema.d.ts`**。
> 生成顺序因此不能颠倒：先 `export_openapi.py` 再 `pnpm gen:api`，否则前端类型会照着旧快照生成。
>

---

*源实测文件：backend/common/exceptions.py、backend/main.py:114（2026-10-27 订正；原写 :42 / :108）、backend/domain/{billing,admin,catalog}/router.py、
backend/domain/reading/miniapp_router.py；实测日期 2026-09-03（行号 2026-10-27 复核）。*
