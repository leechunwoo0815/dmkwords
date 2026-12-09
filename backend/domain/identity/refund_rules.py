# backend/domain/identity/refund_rules.py — 退款口径（单一来源）2026-10-08 抽出
"""**可退金额 / 剩余天数 / 说明文案**三件事的唯一实现。

为什么单独成模块（两重原因）：
① 口径同源（上线前审查 P2-3）：可退金额的分母与"说明文案里的天数"必须来自同一份配置
   （`observation_period_days` / `formal_period_days`），否则改口径后卡片上的折算过程会撒谎；
② `wm10_service.py` 触发架构关"god file 禁止"（>800 行）——把这块自洽的规则抽出来，
   服务类只保留流程编排（预览/申请/审核/执行）。

三条退款口径（与 PRD 一致，改这里 = 改全站）：
  观察期费：按剩余天数比例（分母 = 观察期时长，配置）
  年费：按剩余天数比例（分母 = 年费时长，配置）
  首场活动费 / 活动费：未签到未开始全额（是否可退由人工审核判断）
    ——"是否已签到/已开始"的判据 = `activity_refund_block`（家长申请入口与退会结算**共用**）
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from backend.common.config_service import ConfigService
from backend.common.exceptions import ValidationError
from backend.domain.identity.models import Order


def period_days(db: Session, order_type: str) -> int:
    """该订单类型对应的会员期限（天）——开通时长与退款分母**同一份配置**。"""
    if order_type == Order.TYPE_OBSERVATION:
        return int(ConfigService(db).get_value("observation_period_days", "30"))
    return int(ConfigService(db).get_value("formal_period_days", "365"))


def snapshot_period_days(db: Session, order_type: str) -> int | None:
    """下单时冻结的会员期限（B1-3）：只有会员类订单有值，其它类型为 None。

    为什么不把这段判断留在 `order_service`：口径（"哪些类型有期限、期限取哪份配置"）必须与
    `refundable_amount` 同源，否则开通与退款会在两个文件里各写一份、迟早漂。
    """
    if order_type in (Order.TYPE_OBSERVATION, Order.TYPE_FORMAL):
        return period_days(db, order_type)
    return None


def membership_period_days(order: Order, db: Session) -> int:
    """开通会员时用的期限：优先**订单快照**，历史单（快照列之前创建）回退当前配置。

    B1-3 的第二半：`confirm-payment` 原先读当前配置算 `member_expire`，与退款分母（订单快照）
    可能不是同一个数——"下单 30 天 → 改配置 60 天 → 收款"会开出 60 天、退款却按 30 天算。
    """
    return int(order.period_days or period_days(db, order.order_type))


def days_used(order: Order) -> int:
    """已使用天数（按付款时刻起算；未付款为 0）。"""
    if not order.paid_at:
        return 0
    return max(0, (datetime.now() - order.paid_at).days)


def refundable_amount(db: Session, order: Order) -> Decimal:
    """可退金额（服务端唯一权威）。"""
    if order.order_type in (Order.TYPE_OBSERVATION, Order.TYPE_FORMAL):
        # B1-3：分母优先读**下单时冻结的快照**。历史订单（快照列上线前创建）没有值，
        # 退回读当前配置——这是已知局限：那些单一旦改过配置就无法还原"当时口径"，
        # 迁移里的回填只能按迁移时刻的配置尽力补齐（见该迁移文件注释）。
        period = int(order.period_days or period_days(db, order.order_type))
        remaining = max(0, period - days_used(order))
        # B8（2026-10-28）：金额舍入统一 **ROUND_HALF_UP**（四舍五入）——原默认
        # ROUND_HALF_EVEN（银行家舍入）会与支付网关的分换算口径不一致（网关已用 HALF_UP），
        # 0.005 的边界上退款额可能差 0.01。
        return (order.amount * Decimal(remaining) / Decimal(period)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    # 首场活动费 / 活动费：未签到未开始全额（是否可退由审核判断）
    return order.amount


def activity_cutoff_block(db: Session, start_at) -> str | None:
    """活动「开始前 N 小时关线上退款」判据（None = 未触碰关闸）。

    P2-4（2026-10-17 第六十九批·大审查）：此前这条判据**只写在活动专属入口**
    （`activity/service.apply_refund`），家长走「我的订单」的通用退款入口不带它 →
    同一笔退款两个入口两套规则（开始前 1 小时仍可自助退）。判据收进本模块（退款口径唯一来源），
    两个入口都过它；文案里的小时数取配置（`activity_refund_cutoff_hours`，默认 2）。
    """
    if start_at is None:
        return None
    cutoff_hours = int(ConfigService(db).get_value("activity_refund_cutoff_hours", "2"))
    if start_at - datetime.now() < timedelta(hours=cutoff_hours):
        return f"距活动开始不足 {cutoff_hours} 小时，线上退款已关闭，请找馆员线下协商"
    return None


def activity_refund_block(db: Session, order: Order) -> str | None:
    """活动类订单**不可退原因**（None = 按规则可退）。

    2026-10-15 大审查 P1 #3 抽出：原先这段判据只写在家长申请入口（`wm10_service.apply_refund`），
    而退会结算链（`wm10_withdrawal_service._settle_items`）按类型白名单一把扫 PAID 单 +
    `refundable_amount` 对活动类**全额退** → 已签到参加过活动（成本已发生）的孩子走
    「申请退会 → 审核通过」即可自动建退款单出款；`rule_text` 自己写着"审核时核对"却无人核。
    两条链必须同一判据，故收进本模块（退款口径唯一来源）。

    馆员批量路径（活动取消 T16，`skip_lock_check=True`）**不适用**本判据：那条链要退的
    正是 `cancelled` 报名，由调用方自行豁免。
    """
    from backend.domain.activity.models import Activity, ActivityEnrollment

    e = (
        db.query(ActivityEnrollment)
        .filter(
            ActivityEnrollment.order_id == order.id,
            ActivityEnrollment.is_deleted == 0,
        )
        .first()
    )
    if not e:
        return None
    if e.status == ActivityEnrollment.STATUS_CHECKED_IN:
        return "已签到，不能退款（人都来了，成本已发生）"
    if e.status in (
        ActivityEnrollment.STATUS_CANCELLED,
        ActivityEnrollment.STATUS_REFUNDED,
    ):
        return f"报名状态 {e.status} 不可申请退款"
    # REFUND_PENDING 不在此拦（活动侧 apply_refund 先翻状态再委托本方法，
    # 泛拦会切断委托链；重复申请由 dup 检查兜底）
    a = db.query(Activity).filter(Activity.id == e.activity_id).first()
    if a and a.start_at <= datetime.now():
        return "活动已开始，请线下与馆员协商处理"
    # P2-4：通用入口同样要过"开始前 N 小时关线上退款"（判据本体在 activity_cutoff_block）
    return activity_cutoff_block(db, a.start_at if a else None)


def rule_text(db: Session, order: Order) -> str:
    """给审核员看的规则说明（与实退算法同源，改配置后文字自动跟着变）。"""
    if order.order_type == Order.TYPE_OBSERVATION:
        # P2-2：文案里的天数取**订单快照**（与实退分母同源），不再读当前配置
        return (
            f"观察期会员服务费按剩余天数比例退"
            f"（{membership_period_days(order, db)} 天期，无手续费）"
        )
    if order.order_type == Order.TYPE_FORMAL:
        return "年度会员服务费按剩余天数比例退（按实付金额）"
    if order.order_type == Order.TYPE_FIRST_ACTIVITY:
        return "未参加全额退（已参加过不退，审核时核对）"
    return "活动费：未签到且未开始全额退"


def assert_activity_refundable(db: Session, order: Order) -> None:
    """活动费**执行退款前**的矩阵复核（2026-10-30 大审查 P1-2）。

    申请入口查过一次，但"活动开始前申请、参加后再审核执行"是合法时序——
    执行链必须再查一次，否则已签到的报名照样全额出款。判据仍只有 `activity_refund_block` 一份。
    """
    block = activity_refund_block(db, order)
    if block:
        raise ValidationError(block)
