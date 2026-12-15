# backend/seeds/seed_configs.py — 业务配置种子（幂等，数值源自 PRD V1.1 第十二章速查表）
"""用法：python -m backend.seeds.seed_configs

所有业务数值进 SystemConfig（宪法铁律 6）。已存在的键跳过（保留运营期修改值）。

B-02（2026-12-05）：值域边界来自 `backend/common/config_bounds.py`（单一来源）。
新建时写入；已存在行只在边界**为空**时回填——绝不覆盖运营期改过的业务值。
"""

from backend.common.config_bounds import CONFIG_BOUNDS
from backend.database import get_session
from backend.domain.admin.models import SystemConfig
from backend.domain.admin.repository import SystemConfigRepository

# (key, value, type, category, description, display_name)
CONFIG_SEEDS = [
    # 图书
    (
        "book_onboarding_check",
        "true",
        "bool",
        "图书",
        "开启后，缺少封面/音频/AR 值/词数/满 5 道测验题的书无法上架",
        "图书上架完整性校验",
    ),
    # 借阅
    ("borrow_limit", "30", "int", "借阅", "可借上限（本）", "可借上限（本）"),
    (
        "reservation_limit",
        "3",
        "int",
        "借阅",
        "预约上限（本，独立于可借上限；预约不占可借额度）",
        "预约上限（本）",
    ),
    ("borrow_days", "30", "int", "借阅", "借期（天）", "借期天数（天）"),
    ("renew_limit", "1", "int", "借阅", "每本书续借次数", "每本书可续借次数（次）"),
    ("renew_days", "7", "int", "借阅", "续借延长天数（从原到期日起算）", "续借延长天数（天）"),
    ("reservation_hours", "72", "int", "借阅", "预约锁定时长（小时）", "预约锁定时长（小时）"),
    (
        "allow_unpaid_offline_borrow",
        "false",
        "bool",
        "借阅",
        "未入会临时借书开关（默认关闭）",
        "允许未入会临时借书",
    ),
    (
        "ar_warning_range",
        "0.5",
        "float",
        "借阅",
        "借书 AR 超范围提示阈值（差值超过即提示，不拦截）",
        "AR 超范围提示阈值（±）",
    ),
    # 收费
    (
        "first_activity_fee",
        "99",
        "int",
        "收费",
        "首场亲子活动费（元，每账号一次）",
        "首场亲子活动费（元）",
    ),
    ("observation_fee", "500", "int", "收费", "观察期会员费（元/月）", "观察期会员费（元）"),
    ("formal_fee", "6000", "int", "收费", "正式会员年费（元/年）", "正式会员年费（元）"),
    # 会员期限（2026-10-08 进配置，审查 P2-3）：开通时长与"按剩余天数退款"的分母**必须同源**
    (
        "observation_period_days",
        "30",
        "int",
        "收费",
        "观察期时长（天）：开通观察会员的有效期，也是按剩余天数退款的分母",
        "观察期时长（天）",
    ),
    (
        "formal_period_days",
        "365",
        "int",
        "收费",
        "正式会员时长（天）：年费有效期与续费顺延天数，也是按剩余天数退款的分母",
        "正式会员时长（天）",
    ),
    (
        "second_child_discount_percent",
        "90",
        "int",
        "收费",
        # 2026-10-15 订正：原描述「二孩年费折扣（%）」会被读成"折扣幅度"（90 = 立减 90%），
        # 管理端订单类型文案正是因此把 6000 元算成 600 元显示。本键语义是**收取比例**，
        # 与后端定价同源：`base * percent / 100`（order_service.price_member_order）。
        "二孩年费收取比例（%）：值 90 = 按 90% 收取（九折），不是折扣幅度",
        "二孩及以上年费收取比例（%）",
    ),
    ("deposit_amount", "1200", "int", "收费", "图书押金（元/每个孩子）", "图书押金（元/每个孩子）"),
    # 测验与阅读
    ("quiz_questions_per_book", "5", "int", "测验", "每本书测验题量", "每本书测验题量（题）"),
    ("quiz_pass_percent", "80", "int", "测验", "测验及格线（%）", "测验及格线（%）"),
    ("quiz_max_attempts", "3", "int", "测验", "每本书终身提交机会", "每本书测验机会（次）"),
    (
        "audio_finish_threshold_percent",
        "95",
        "int",
        "阅读",
        "完播判定覆盖阈值（%）",
        "听完多少算读完（%）",
    ),
    # 积分
    (
        "words_per_point",
        "100",
        "int",
        "积分",
        "有效词数折算积分（词/分，零头保留）",
        "多少词折算 1 积分（词）",
    ),
    ("quiz_pass_bonus", "5", "int", "积分", "测验首次通过奖励分", "测验首次通过奖励（分）"),
    (
        "quiz_full_marks_bonus",
        "10",
        "int",
        "积分",
        "测验首次满分奖励分（与首过互斥取高）",
        "测验首次满分奖励（分）",
    ),
    (
        "checkin_7days_bonus",
        "10",
        "int",
        "积分",
        "连续打卡每满7天奖励分",
        "连续打卡满 7 天奖励（分）",
    ),
    (
        "checkin_30days_bonus",
        "50",
        "int",
        "积分",
        "连续打卡每满30天奖励分",
        "连续打卡满 30 天奖励（分）",
    ),
    # 成长
    (
        "level_up_books",
        "100",
        "int",
        "成长",
        "每级升级所需有效阅读本数（A-Z）",
        "每级升级所需本数（本）",
    ),
    (
        "progress_min_increment",
        "100",
        "int",
        "成长",
        "进步榜上榜最小周增量（词）",
        "进步榜上榜门槛（词/周）",
    ),
    (
        "milestone_nodes",
        "100000,500000,1000000,5000000,10000000,50000000",
        "string",
        "成长",
        "里程碑词数节点（逗号分隔）",
        "里程碑词数节点（词）",
    ),
    # 阅读圈（WM14-A）
    (
        "circle_daily_post_limit",
        "2",
        "int",
        "阅读圈",
        "每孩子每日限晒帖数（当日 0 点起算）",
        "每日限晒帖数（帖）",
    ),
    (
        "circle_books_count_nodes",
        "10,30,50,100",
        "string",
        "阅读圈",
        "读本数卡节点（累计读完本数，逗号分隔）",
        "读本数卡节点（本）",
    ),
    (
        "circle_breakthrough_min_words",
        "1000",
        "int",
        "阅读圈",
        "单日突破卡门槛（单日新增词数达标才成卡——太低会刷屏）",
        "单日词数（词）",
    ),
    # 会员与转让
    (
        "transfer_review_timeout_hours",
        "72",
        "int",
        "会员",
        "权益转让审核超时（小时）",
        "权益转让审核超时（小时）",
    ),
    (
        "member_expire_remind_days",
        "30,14,7,0",
        "string",
        "会员",
        "会员到期提醒节点（天，0=当天）",
        "会员到期提醒节点（天）",
    ),
    # 活动
    (
        "activity_remind_days",
        "3,2,1,0",
        "string",
        "活动",
        "活动开始前提醒节点（天，0=当天）",
        "活动开始前提醒节点（天）",
    ),
    (
        "activity_refund_cutoff_hours",
        "2",
        "int",
        "活动",
        "线上退款关闭时点（活动开始前小时数）",
        "线上退款截止（开始前小时）",
    ),
    (
        "pending_payment_timeout_hours",
        "48",
        "int",
        "活动",
        "待支付订单超时取消（小时）",
        "待支付订单超时取消（小时）",
    ),
    # 提醒（WM11 定时任务，2026-08-29 补齐）
    (
        "due_remind_days",
        "5,3,1,0",
        "string",
        "借阅",
        "借阅到期提醒节点（天，0=当天）",
        "借阅到期提醒节点（天）",
    ),
    (
        "reservation_remind_hours",
        "24",
        "int",
        "借阅",
        "预约到期前提醒时点（距 expires_at 小时）",
        "预约到期前提醒（小时）",
    ),
    (
        "pending_evaluation_remind_days",
        "7",
        "int",
        "会员",
        "待评估超过 N 天每周提醒馆员",
        "待评估提醒阈值（天）",
    ),
    (
        "first_activity_90d_remind_days",
        "90",
        "int",
        "会员",
        "99 元首场活动购后提醒转年费（天）",
        "99元活动90天提醒（天）",
    ),
    (
        "withdrawal_review_timeout_days",
        "3",
        "int",
        "会员",
        # P2-28（2026-10-17 第六十九批）：描述原文是"审核超时（天）自动取消"，但**自动取消**
        # 属产品决策（挂拍板清单），实现按"提醒"落（与 refund 同款）——描述与行为对齐，不许再各说各的。
        "退会申请审核超时提醒（天）：超过该天数仍未审核 → 管理待办提醒",
        "退会审核超时提醒（天）",
    ),
    (
        "refund_review_timeout_hours",
        "72",
        "int",
        "会员",
        "退款申请审核超时提醒（小时）：超过该小时数仍未审核 → 管理待办提醒",
        "退款审核超时提醒（小时）",
    ),
    # 品牌 / 门店（B-11，2026-12-05）：换店/改电话不再改代码发版；小程序读公开接口
    (
        "brand_name",
        "DmkWords",
        "string",
        "品牌",
        "品牌名（侧栏字标/登录页标题/小程序馆名）",
        "品牌名",
    ),
    (
        "brand_subtitle",
        "少儿英语分级阅读 · 馆内管理",
        "string",
        "品牌",
        "管理端侧栏副标题",
        "侧栏副标题",
    ),
    (
        "store_name",
        "DmkWords 少儿英语分级阅读馆",
        "string",
        "品牌",
        "门店全称（对外展示/合同凭证）",
        "门店全称",
    ),
    (
        "store_address",
        "",
        "string",
        "品牌",
        "门店地址；留空 = 未填，前端整行不显示（不显示占位符）",
        "门店地址",
    ),
    ("store_phone", "", "string", "品牌", "门店联系电话；留空 = 未填", "门店电话"),
    (
        "store_hours",
        "",
        "string",
        "品牌",
        "营业时间（自由文本，如 周二至周日 09:00–20:00）",
        "营业时间",
    ),
    # 系统
    (
        "admin_token_expire_hours",
        "720",
        "int",
        "系统",
        "后台登录有效期（小时，720 = 30 天；多设备同时在线不互踢，改密码才全端失效）",
        "后台登录有效期（小时）",
    ),
    # 媒体体积（2026-09-17 用户裁定：服务器磁盘有限，上传图服务端必压、生成图控体积）
    (
        "image_upload_max_mb",
        "8",
        "int",
        "媒体",
        "单张上传图片体积上限（MB），超过直接拒绝（解码前拦截）",
        "上传图片体积上限（MB）",
    ),
    (
        "image_upload_max_output_kb",
        "600",
        "int",
        "媒体",
        "上传图压缩后的体积上限（KB），超标则逐档降质/缩边",
        "上传图输出上限（KB）",
    ),
    # P1-13（2026-10-09 审查）：非图片上传的体积上限——音频与 Excel 导入原先无上限，
    # 全量读进内存（有 audio.manage/book.manage 的账号传 GB 级文件即内存/磁盘风险）。
    (
        "audio_transcode_bitrate_kbps",
        "64",
        "int",
        "媒体",
        "音频入库转码码率（kbps）：上传的任何音频都转成该码率的单声道 MP3 后落库（语音朗读 64k 足够）",
        "音频转码码率（kbps）",
    ),
    (
        "books_import_max_mb",
        "10",
        "int",
        "媒体",
        "图书批量导入 Excel 体积上限（MB），超过直接拒绝",
        "导入文件上限（MB）",
    ),
    (
        "image_jpeg_quality",
        "85",
        "int",
        "媒体",
        "上传图 JPEG 输出质量（1-95）",
        "上传图 JPEG 质量",
    ),
    (
        "image_generated_jpeg_quality",
        "85",
        "int",
        "媒体",
        "生成图（阅读圈卡片/周报月报）JPEG 质量（1-95）",
        "生成图 JPEG 质量",
    ),
    (
        "image_cover_max_edge",
        "1080",
        "int",
        "媒体",
        "图书封面长边上限（px）：列表 340rpx、详情 220rpx，1080 已足够清晰",
        "图书封面长边上限（px）",
    ),
    (
        "image_activity_cover_max_edge",
        "1200",
        "int",
        "媒体",
        "活动封面长边上限（px，横版 banner）",
        "活动封面长边上限（px）",
    ),
    (
        "image_doc_max_edge",
        "1600",
        "int",
        "媒体",
        "文档类图片长边上限（px）：收款凭证/观察报告，需放大看清小字",
        "凭证与报告长边上限（px）",
    ),
    # 短信验证码（2026-10-08 接线）：三条闸门 + 有效期
    (
        "sms_code_ttl_seconds",
        "300",
        "int",
        "短信",
        "验证码有效期（秒）",
        "验证码有效期（秒）",
    ),
    (
        "sms_send_interval_seconds",
        "90",
        "int",
        "短信",
        "同一手机号两次发送的最小间隔（秒）",
        "验证码发送间隔（秒）",
    ),
    (
        "sms_daily_limit",
        "10",
        "int",
        "短信",
        "同一手机号每日验证码上限（条）：防刷短信费",
        "每日验证码上限（条）",
    ),
    (
        "sms_ip_daily_limit",
        "30",
        "int",
        "短信",
        "同一来源 IP 每日验证码上限（条）：防单机批量刷号烧光他人额度（2026-10-12 拍板 P2）",
        "IP 每日验证码上限（条）",
    ),
    (
        "sms_daily_limit_unregistered",
        "3",
        "int",
        "短信",
        "**未建档**手机号每日验证码上限（条）：第九轮审查 P2-1——未认证方拿随机号码刷短信"
        "（费用 + 签名被封停会打断全部家长短信登录）。不设硬闸是因为本端点是登录兜底通道，"
        "一票否决会堵死新家长首次登录",
        "未建档号每日验证码上限（条）",
    ),
    (
        "sms_max_attempts",
        "5",
        "int",
        "短信",
        "单个验证码允许的校验失败次数，超过即作废",
        "验证码错误次数上限",
    ),
    # 媒体体检（docs/15 §二十二）：两条都是"防误删"的闸门，不是业务规则
    (
        "media_trash_min_age_minutes",
        "60",
        "int",
        "媒体",
        "清理孤儿图的最小年龄（分钟）：文件 mtime 距今不足此值则拒绝移入回收站"
        "（上传链路先写文件、后落库引用，此闸门防两步之间的竞态误伤新图）",
        "媒体清理最小年龄（分钟）",
    ),
    (
        "media_trash_retain_days",
        "30",
        "int",
        "媒体",
        "回收站保留天数：到期后由每日任务**复检引用**再清除；复检发现在用则自动还原",
        "媒体回收站保留天数（天）",
    ),
]


def seed() -> list[str]:
    db = get_session()
    created: list[str] = []
    try:
        repo = SystemConfigRepository(db)
        for key, value, vtype, category, desc, display_name in CONFIG_SEEDS:
            low, high = CONFIG_BOUNDS.get(key, (None, None))
            existing = repo.get_by_key(key)
            if existing:
                # 幂等升级：回填中文显示名与值域边界（不覆盖运营期已改的值）
                changed = False
                if not existing.display_name:
                    existing.display_name = display_name
                    changed = True
                if existing.min_value is None and low is not None:
                    existing.min_value = _bound(low)
                    changed = True
                if existing.max_value is None and high is not None:
                    existing.max_value = _bound(high)
                    changed = True
                if changed:
                    repo.update(existing)
                continue
            repo.create(
                SystemConfig(
                    config_key=key,
                    config_value=value,
                    default_value=value,
                    value_type=vtype,
                    min_value=_bound(low),
                    max_value=_bound(high),
                    category=category,
                    description=desc,
                    display_name=display_name,
                )
            )
            created.append(key)
        db.commit()
        return created
    finally:
        db.close()


def _bound(value: float | None) -> str | None:
    """边界数值 → 列里的字符串（整数不带 `.0`，便于人工核对）。"""
    if value is None:
        return None
    return str(int(value)) if float(value).is_integer() else str(value)


if __name__ == "__main__":
    result = seed()
    print(
        f"配置种子完成，新建 {len(result)} 项"
        + ("：" + ", ".join(result) if result else "（均已存在）")
    )
