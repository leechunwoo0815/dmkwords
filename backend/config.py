# backend/config.py — DmkWords 配置（MySQL-only，Pydantic Settings）
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def sms_sdk_available(provider: str) -> bool:
    """短信 SDK 是否可导入（P0-3，2026-10-09）。

    与网关的 fail-closed 判据同一件事：凭据齐但 SDK 没装时，旧网关会静默"假成功"
    （验证码只进日志、家长收不到、看板全绿）。生产启动校验据此拒启。
    """
    name = (provider or "").strip().lower()
    try:
        if name == "aliyun":
            import alibabacloud_dysmsapi20170525  # noqa: F401
        elif name == "tencent":
            import tencentcloud.sms.v20210111  # noqa: F401
        else:
            return False
    except ImportError:
        return False
    return True


#: `validate_production` 允许"本机/测试环境"跳过的环境名（P2 #23，2026-10-16）——
#: 用**白名单**而不是"不等于 production"：拼错的环境名不该静默关掉生产红线。
_DEV_ENVS = ("dev", "development", "local", "test")


def is_production_env(app_env: str | None) -> bool:
    """`APP_ENV` 是否**生产态**——**判据唯一来源**（第八轮审查 P2-15）。

    口径 = "不在开发/测试白名单里"（fail-closed）：`prod` / `prduction` / 拼错 / 空串
    一律按生产处理。原先三处各写一份，其中两处写死 `== "production"`：
    `APP_ENV=prod` 时 **`/docs` 全开**（接口清单公开）且**默认弱口令超管照样播种**。
    """
    return (app_env or "").strip().lower() not in _DEV_ENVS


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # 隐私政策版本号（FEAT-006 / B4-3，2026-11-29）：**单一事实源**在服务端。
    # 小程序不再各自写死 `v2`：登录时把服务端下发的版本号连同同意动作一起留痕；
    # 改政策文案 ⇒ 这里加一版 ⇒ 老用户下次启动走 `upgrade` 留痕。
    # v3 = 2026-11-29 起把「剪贴板仅写入不读取及用途」写进政策页（见 docs/22 §八）。
    PRIVACY_POLICY_VERSION: str = "v3"

    # 应用
    APP_NAME: str = "DmkWords API"
    APP_VERSION: str = "1.0.0"
    # APP_ENV：**生产判定开关**（dev / production）。2026-10-08 WM12-C（审查 P1-6）：
    # 原先 `DEBUG=true` 一个变量就能整体跳过 validate_production（含支付 mock 通道、
    # 空凭证、LOGIN_DEV_CODE 全部红线）——现在生产校验只看 APP_ENV，DEBUG 只管日志/开发态行为。
    APP_ENV: str = "dev"
    DEBUG: bool = False
    # P0-F2：开发期固定验证码（.env 可覆盖）；生产必须置空（validate_production 硬校验），
    # 置空后 login 对任何 code 全拒（fail-closed），倒逼 WM12 接微信 code2session/SMS
    LOGIN_DEV_CODE: str = "1234"
    ENABLE_TEST_TOKEN: bool = False
    # 只读「演示体验」入口（2026-11-12，微信审核：审核员没有本店账号也要能体验核心功能）。
    # 填**演示家长手机号** = 开启；空 = 关闭（登录页不显示按钮，端点直接 422）。
    # 签发的 token 带 `demo:true`，`get_current_parent` 对其一切写请求返回 403（见 identity/auth.py）。
    DEMO_LOGIN_PHONE: str = ""
    # X-02（2026-12-06 终审 P0）：演示登录必须**显式开启**，默认 false。
    # 原先"填了手机号 = 开启"：生产 `.env` 里留着演示家长手机号，任何人都能无凭据拿到
    # token（演示脱敏又没覆盖阅读圈名片）→ 儿童资料匿名可读。现在两道开关都要亮：
    # `DEMO_LOGIN_ENABLED=true` **且** `DEMO_LOGIN_PHONE` 非空，缺一即关。
    DEMO_LOGIN_ENABLED: bool = False

    # X-01（2026-12-06 终审 P0）：后台账号种子口令**只能来自环境变量**。
    # 仓库里不再出现任何默认口令字面量（旧默认值已随公开仓库泄露，生产必须轮换）。
    # 空 = 开发态用 `dmkwords-dev-only`（仅本地/测试；生产态 seed 直接拒跑）。
    SEED_ADMIN_PASSWORD: str = ""
    # X-10（2026-12-06 终审 P1）：写操作前必须"当前政策版本已同意"。
    # 生产态自动强制（`is_production_env`）；开发/CI 默认不拦（夹具家长没有同意留痕），
    # 置 true 可在本地验证拦截行为（用例用它）。
    CONSENT_ENFORCE: bool = False
    #: 应急关闭（X-10）：生产态默认强制同意前置；若上线后发现误拦，置 true 立即放行所有写操作
    #: （不需要改代码/回滚）。这是"安全默认 + 可观测故障"的一人运维取舍。
    CONSENT_DISABLE: bool = False

    # 数据库（MySQL 8.0 only，单一数据库铁律）
    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 3306
    DB_USER: str = "root"
    DB_PASSWORD: str = ""
    DB_NAME: str = "dmkwords"

    # B-05（2026-12-05）：连接层超时与任务并发上限。
    # 原先只建池不设超时：一条被锁的 UPDATE 可挂满服务器默认 50s，任务与请求共用池 →
    # 管理端随后全线 500。这里给"建连 / 读 / 写 / 等连接 / 行锁等待"五条边界，
    # 调度器侧再用 TASK_WORKERS 限住任务最多占用几条连接（见 tasks/registry.py）。
    DB_CONNECT_TIMEOUT: int = 10
    DB_READ_TIMEOUT: int = 60
    DB_WRITE_TIMEOUT: int = 30
    DB_POOL_TIMEOUT: int = 10
    # 本应用连接的行锁等待（秒）：只 SET SESSION，不动服务器全局（不升配不迁移）
    DB_LOCK_WAIT_TIMEOUT: int = 10
    #: 调度器线程数 = 任务最多同时占用的连接数（池共 30，余量留给请求）
    TASK_WORKERS: int = 4
    # B-32（2026-12-05）：任务执行日志保留期（天）。成功/跳过按 KEEP_DAYS，失败按 KEEP_FAILED_DAYS
    # ——失败是排障证据，不能和成功同寿；单轮删除量由 task_log_retention.MAX_BATCHES 封顶。
    TASK_LOG_KEEP_DAYS: int = 30
    TASK_LOG_KEEP_FAILED_DAYS: int = 90

    # JWT
    SECRET_KEY: str = "change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 120
    # 2026-11-03 甲方裁定：后台登录 30 天（内部 1–2 人使用，多设备同时在线不互踢）。
    # 配置中心同名键优先（见 AuthService._token_expire_hours）；此处只作回落默认。
    ADMIN_TOKEN_EXPIRE_HOURS: int = 720

    # Q9（2026-12-05）：登录失败告警的企业微信机器人 webhook。
    # 空 = 不推送（告警中心页面仍按同一阈值展示，绝不假装通道可用）。
    LOGIN_ALERT_WEBHOOK: str = ""

    # 微信开放平台
    WECHAT_APP_ID: str = ""
    WECHAT_APP_SECRET: str = ""

    # 微信订阅消息（WM11 通知双通道：站内必达 + 订阅尽力）
    WECHAT_SUBSCRIBE_ENABLED: bool = False
    # B-21（2026-12-05）：模板 ID 从代码常量挪到 .env —— 微信后台申请/换模板不该改代码发版。
    # 空 = 该模板未配置（推送前置判定如实记 skipped「模板未配置」，不假装发送失败）。
    # 名称与 `integrations/wechat/config.py::SubscribeTemplate` 的属性一一对应（那边留作兜底）。
    WECHAT_TPL_BORROW_SUCCESS: str = ""
    WECHAT_TPL_RETURN_REMIND: str = ""
    WECHAT_TPL_OVERDUE_REMIND: str = ""
    WECHAT_TPL_LEVEL_UP: str = ""
    WECHAT_TPL_ORDER_SUCCESS: str = ""
    WECHAT_TPL_ACTIVITY_REMIND: str = ""
    WECHAT_TPL_RESERVATION_READY: str = ""
    WECHAT_TPL_RESERVATION_EXPIRING: str = ""
    WECHAT_TPL_MEMBER_EXPIRE_REMIND: str = ""
    WECHAT_TPL_REFUND_RESULT: str = ""

    # 定时任务调度器（WM11/F5：验收期与排障可经 .env 置 false 关闭，进程内任务不自动跑）
    SCHEDULER_ENABLED: bool = True

    # 短信网关（2026-10-08 接线：登录绑定的兜底通道 + 换手机号）
    # mock = 只打日志不发真短信（开发/测试）；生产必须 aliyun / tencent（validate_production 把关）
    SMS_ENABLED: bool = True
    SMS_PROVIDER: str = "mock"
    SMS_APP_ID: str = ""  # 阿里云 AccessKeyId / 腾讯云 SecretId
    SMS_APP_KEY: str = ""  # 阿里云 AccessKeySecret / 腾讯云 SecretKey
    SMS_SIGN_NAME: str = ""  # 已报备的短信签名
    SMS_TEMPLATE_CODE: str = ""  # 已报备的验证码模板 ID

    # 微信支付 V3
    WECHAT_MCH_ID: str = ""
    WECHAT_API_KEY_V3: str = ""
    WECHAT_CERT_SERIAL_NO: str = ""
    WECHAT_PRIVATE_KEY_PATH: str = ""
    WECHAT_PLATFORM_CERT_PATH: str = ""
    WECHAT_PAY_NOTIFY_URL: str = ""
    WECHAT_REFUND_NOTIFY_URL: str = ""

    # 线上支付（WM12-A 2026-10-08）：收款侧闭环的开关与通道选择
    # - PAYMENT_ENABLED=false → 小程序不出现支付入口（上线版本"纯人工收款"分支，审查 P0-2）
    # - PAYMENT_PROVIDER=mock（开发/演示，下单即时到账）/ wechat（生产 V3 真实通道）
    #   生产禁 mock：mock 的验签永远放行，等于任何订单都能被伪回调置为已支付（validate_production 拒启）
    PAYMENT_ENABLED: bool = True
    PAYMENT_PROVIDER: str = "mock"

    # 服务器
    BACKEND_PORT: int = 8002
    UPLOADS_DIR: str = "uploads"

    # 管理端跨域白名单（逗号分隔；空 = 不发跨域头，适合同域反代部署）
    # 2026-10-08：原为 main.py 硬编码 localhost:5173（审查 P2-1）——生产必须改成正式域名
    CORS_ORIGINS: str = "http://localhost:5173"

    # 反向代理层数（限流取真实客户端 IP 用）。2026-10-08 WM12-C（审查 P1-5）：
    # 0（默认）= 不读 X-Forwarded-For，直接用 transport 层 IP——伪造 XFF 无法换限流桶；
    # >0 = 明确声明"我前面有 N 层可信代理"，取 XFF 右起第 N 段（左侧段客户端可伪造，一律不信）。
    # 生产反代部署：nginx 用 `proxy_set_header X-Forwarded-For $remote_addr;` 覆盖 + 这里设 1（成对）。
    TRUSTED_PROXY_COUNT: int = 0

    # 全局写限流预算（第七轮 P2-6，2026-10-18）：**每分钟 / 每身份 / 每路径类**的写请求上限
    # （写方法 POST/PUT/PATCH/DELETE；批量导入与上传类另有代码内置更紧值；`/health` 与
    # `/api/pay/` 微信回调豁免——回调微信会重试，限流会丢单）。0 = 关闭（仅压测/排障，生产禁）。
    RATE_LIMIT_WRITE_PER_MINUTE: int = 60

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def database_url(self):
        """DSN（SQLAlchemy URL 对象）。

        2026-12-08 审计 P3-3：原先手工拼字符串——密码里出现 `@`、`:`、`/` 或 `#`
        时 DSN 会被解析错位（连错库/鉴权失败，且报错看不出是密码字符导致的）。
        `URL.create` 负责转义，`create_engine` 原生接受 URL 对象。
        """
        from sqlalchemy.engine import URL

        return URL.create(
            drivername="mysql+pymysql",
            username=self.DB_USER,
            password=self.DB_PASSWORD,
            host=self.DB_HOST,
            port=int(self.DB_PORT),
            database=self.DB_NAME,
            query={"charset": "utf8mb4"},
        )

    def validate_production(self) -> None:
        """生产环境硬校验（宪法红线）：违规直接启动失败。

        WM12-C（审查 P1-6）：判据是 **`APP_ENV=production`**，不再看 `DEBUG`——
        `APP_ENV=production` 时即使 `DEBUG=true` 也全量校验（DEBUG 只该影响日志与开发态行为，
        不该能一句话关掉支付 mock 拒启、空凭证、LOGIN_DEV_CODE 全部红线）。
        """
        # P2 #23（2026-10-16，第三轮大审查）：跳过条件改成**明确的本机/测试环境白名单**。
        # 原先写"不等于 production 且 DEBUG"——`APP_ENV` 拼错（prod / prduction）+ `DEBUG=true`
        # 会把整段红线**静默跳过**（支付 mock 拒启、空凭证、固定验证码、CORS localhost 全不查），
        # 正是"生产实为 mock 通道"那类事故的形状。
        # 第八轮审查 P2-15：三处生产判定收敛到 `is_production_env`（唯一来源）。
        # 本方法比它**更严**：开发/测试环境也只在 `DEBUG=true` 时才跳过校验
        # （`APP_ENV=dev` + `DEBUG=false` 视为"声明了非调试态"，照样全量校验）——
        # 松紧可以不一致，但只能是"更严"，不能更松。
        if not is_production_env(self.APP_ENV) and self.DEBUG:
            return
        problems: list[str] = []
        # P2 #23：空串/弱密钥原先放行（只比一个默认字面量）——换成"长度下限"判定
        if (
            not self.SECRET_KEY
            or self.SECRET_KEY == "change-in-production"
            or len(self.SECRET_KEY) < 32
        ):
            problems.append("SECRET_KEY 未更换或过弱（生产要求 ≥32 位随机串）")
        if not self.DB_PASSWORD:
            problems.append("DB_PASSWORD 为空")
        if not self.WECHAT_APP_ID or not self.WECHAT_APP_SECRET:
            problems.append("微信配置缺失")
        if self.LOGIN_DEV_CODE:
            problems.append("生产环境 LOGIN_DEV_CODE 必须置空（禁用固定验证码）")
        if any("localhost" in o for o in self.cors_origins):
            problems.append("生产环境 CORS_ORIGINS 不得含 localhost（改成正式管理端域名）")
        # A-1（2026-10-31 第一百五十六批，docs/27 §六）：`*` 放任意第三方站的 JS 读取全部
        # 非凭证 API 响应（allow_credentials 未启用所以无组合风险，但暴露面不应存在）。
        if "*" in self.cors_origins:
            problems.append("生产环境 CORS_ORIGINS 不得为通配符 *（逐个列出正式域名）")
        # 2026-10-29 甲方裁定：**短信退役**（全部微信一键登录），允许生产关闭。
        # 关闭时 `/sms/send` 与 `SmsCodeService.verify` 一律 fail-closed（不会走 mock 假成功）；
        # 首次登录改由微信手机号快速验证绑定（`/api/miniapp/login/wechat/phone`）。
        if self.SMS_ENABLED and self.SMS_PROVIDER.strip().lower() == "mock":
            problems.append(
                "生产环境 SMS_PROVIDER 不能是 mock（短信发不出去）——请配置真实短信网关凭据"
                "（SMS_PROVIDER=aliyun/tencent + SMS_APP_ID/SMS_APP_KEY/SMS_SIGN_NAME）"
            )
        if self.SMS_ENABLED and self.SMS_PROVIDER.strip().lower() in ("aliyun", "tencent"):
            if not (self.SMS_APP_ID and self.SMS_APP_KEY and self.SMS_SIGN_NAME):
                problems.append("短信网关凭据缺失（SMS_APP_ID/SMS_APP_KEY/SMS_SIGN_NAME）")
            elif not sms_sdk_available(self.SMS_PROVIDER):
                # P0-3（2026-10-09）：**SDK 可导入性也是拒启条件**——原先只查凭据非空；
                # 凭据齐但 SDK 没装时旧网关会静默"假成功"（码只进日志、家长收不到）。
                problems.append(
                    f"短信 SDK 未安装（{self.SMS_PROVIDER}）——缺 SDK 时网关 fail-closed 拒发，"
                    "请安装可选依赖：uv sync --extra sms-aliyun（或 --extra sms-tencent）"
                )
        # 第八轮审查 P2-13：这两个开关都能**一句话静默废掉一整条防线**，而 `/health` 恒 200
        # （进程活着就 ok）→ 没有任何信号。生产一律拒启。
        if self.RATE_LIMIT_WRITE_PER_MINUTE <= 0:
            problems.append(
                "全局写限流已关闭（RATE_LIMIT_WRITE_PER_MINUTE<=0）：生产不允许关闸"
                "（该值只用于压测/排障）"
            )
        if not self.SCHEDULER_ENABLED:
            problems.append(
                "定时任务调度器已关闭（SCHEDULER_ENABLED=false）：生产不允许——逾期标记/超时取消/"
                "对账/提醒/证书轮换全靠它，关掉后无任何告警"
            )
        problems.extend(self._payment_problems())
        if problems:
            raise RuntimeError(f"生产环境配置校验失败: {'; '.join(problems)}")

    def _payment_problems(self) -> list[str]:
        """微信支付四件套校验（2026-10-08 WM12-A；上线前审查 P2-5）。

        判据：线上支付开着就必须是真通道且凭据齐备——mock 的验签永远放行，
        在生产等于"任何订单都能被伪造回调置为已支付"。
        平台证书**允许首刷补齐**（部署后手动触发一次轮换任务即可），故只校验路径已配置。
        """
        if not self.PAYMENT_ENABLED:
            return []
        provider = self.PAYMENT_PROVIDER.strip().lower()
        if provider == "mock":
            return [
                "生产环境 PAYMENT_PROVIDER 不能是 mock（验签永远放行；纯人工收款版本请置 "
                "PAYMENT_ENABLED=false）"
            ]
        if provider != "wechat":
            return [f"未知的 PAYMENT_PROVIDER: {provider}（可选 mock/wechat）"]
        out: list[str] = []
        required = (
            "WECHAT_MCH_ID",
            "WECHAT_API_KEY_V3",
            "WECHAT_CERT_SERIAL_NO",
            "WECHAT_PRIVATE_KEY_PATH",
            "WECHAT_PLATFORM_CERT_PATH",
            "WECHAT_PAY_NOTIFY_URL",
            "WECHAT_REFUND_NOTIFY_URL",  # WM12-B：退款结果通知（原路退款靠它落终态）
        )
        missing = [k for k in required if not getattr(self, k).strip()]
        if missing:
            out.append(f"微信支付配置缺失：{'/'.join(missing)}")
            return out
        if not Path(self.WECHAT_PRIVATE_KEY_PATH).is_file():
            out.append(f"商户私钥文件不存在：{self.WECHAT_PRIVATE_KEY_PATH}")
        if not self.WECHAT_PAY_NOTIFY_URL.startswith("https://"):
            out.append("WECHAT_PAY_NOTIFY_URL 必须是 https 正式域名（微信只回调 https）")
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
