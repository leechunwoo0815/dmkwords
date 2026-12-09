# backend/domain/identity/payment_notify.py — 支付/退款回调处理与异常留痕（从 payment_service 抽出）
"""为什么单开：`payment_service.py` 触及架构关 god-file 上限（>800 行）。

这里放的都是**回调侧**的自洽一组：报文提示提取、信封解析与解密、退款结果通知处理、异常留痕
（含 2026-10-12 拍板 P10 的"资金异常进管理端待办"）。以 mixin 形式挂回 `PaymentService`，
`self.db` / `self._audit_anomaly` 等引用原样成立。
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import deque
from decimal import Decimal

from backend.common.async_utils import run_coro
from backend.domain.catalog.audit_events import publish_audit

logger = logging.getLogger(__name__)

#: 异常留痕的落库预算（每分钟条数）。
#: **第八轮审查 P1-3（2026-10-19）**：`/api/pay/` 按设计**免限流**（微信会重试，限流会把回调挡在
#: 门外 = 丢单），但"验签失败也写 1 审计 + 1 待办"的副作用原先**无上限**——未认证攻击者每次换
#: body 就能各写一行（实测：5 次请求 → audit_logs +5 / admin_notifications +5）。真实资金异常
#: 远低于该阈值，所以给**留痕本身**加进程内滑动窗口：超出的只进进程日志，不落库。
#: 端点响应不变（401/400 照旧），微信的重试语义不受影响。
ANOMALY_PER_MINUTE = 60
_anomaly_stamps: deque[float] = deque()
_anomaly_lock = threading.Lock()

#: 「无业务对象可定位」的异常用的**固定**业务键（第十轮 W4-D4，2026-10-24）。
#: 原先这类异常拿**请求体 sha1 摘要**当 `ref_id`（`anomaly:{digest}`）→ 匿名者换一个 body
#: 就换一个键 = 一张待办，待办表可被无认证请求按 60/min 持续灌入。
#: 现在同族异常共用固定键（幂等：只留一条，处理过之后按 `ignore_handled` 复活），
#: `reason` 也只用固定 token，不再回显请求体内容。
UNVERIFIED_BODY_REF = "anomaly:unverified_body"
DECRYPT_FAILED_REF = "anomaly:decrypt_failed"


def reset_anomaly_budget() -> None:
    """清空滑动窗口（测试基建：每个用例独立；与 `RateLimiter` 的重置同款）。"""
    with _anomaly_lock:
        _anomaly_stamps.clear()


def _anomaly_budget_ok() -> bool:
    """本分钟是否还有落库预算（有则记账，无则不落库）。"""
    now = time.monotonic()
    with _anomaly_lock:
        while _anomaly_stamps and now - _anomaly_stamps[0] > 60:
            _anomaly_stamps.popleft()
        if len(_anomaly_stamps) >= ANOMALY_PER_MINUTE:
            return False
        _anomaly_stamps.append(now)
        return True


class PaymentNotifyMixin:
    """回调处理与留痕（宿主类提供 `db` 与网关方法）。"""

    def _handle_refund_notify(self, gateway, envelope: dict, event_type: str) -> tuple[int, dict]:
        """退款结果通知（WM12-B）：`REFUND.SUCCESS` 落已退款 / `CLOSED|ABNORMAL` 记失败 / 其余保持执行中。

        幂等与乱序守卫在 `refund_online.finalize_gateway_result`（已退款单的重复/迟到失败通知不改状态）。
        """
        from backend.domain.identity import refund_online
        from backend.domain.identity.wm10_service import RefundService

        data = self._decrypt(gateway, envelope)
        if data is None:
            # W4-D4：`reason` 不再回显请求体里的 `event_type`（匿名可写内容不该进审计）
            self._audit_anomaly(
                "退款回调解密失败", target_id=DECRYPT_FAILED_REF, reason="decrypt_failed"
            )
            return 400, {"code": "FAIL", "message": "回调数据无法解密"}
        # B1-7（2026-11-27 双审查 P2）：**先确认这条回调属于本系统**，再谈单号/金额/状态
        rejected = self._merchant_guard(data, scene="退款回调")
        if rejected is not None:
            return rejected
        out_refund_no = (data.out_refund_no or "").strip()
        if not out_refund_no:
            self._audit_anomaly(
                "退款回调缺商户退款单号",
                target_id=UNVERIFIED_BODY_REF,
                reason="missing_out_refund_no",
            )
            return 400, {"code": "FAIL", "message": "缺少退款单号"}
        req = refund_online.find_by_out_refund_no(self.db, out_refund_no)
        # P2 #22（2026-10-16，第三轮大审查）：**先判 None 再解引用**。原实现下面立刻读
        # `req.out_refund_no` → AttributeError → 被 handle_notify 的兜底吞成 200（404 分支是死代码）：
        # 真正"单号对不上"的告警被降级成"已记录待人工处理"，排查时看不到原因。
        if req is None:
            self._audit_anomaly("退款回调找不到退款单", reason=f"out_refund_no={out_refund_no}")
            return 404, {"code": "FAIL", "message": "退款单不存在"}
        # 2026-10-12 审查 P2（T2）：**反解到单 ≠ 这笔通知属于当前提交**。换号重试后
        # （RF{id}-2-1），旧号（RF{id}-1-1）的迟到通知会落到"正在进行中的那一笔"上：
        # 旧笔 CLOSED 会把在途单判成失败（管理员据此换号重提 = 二次出款），旧笔 SUCCESS
        # 会把在途单直接置为已退款（真在途那笔的成功回调被幂等忽略 → 账实不符）。
        # 只在"这一笔确实提交过"（有单号）时才比对：未提交的单没有"当前提交"可比，
        # 交给原有状态机与字段校验处理（A1 的"缺金额→400"用例即此路径）。
        if (req.out_refund_no or "").strip() and req.out_refund_no.strip() != out_refund_no.strip():
            self._audit_anomaly(
                "退款结果通知的单号与当前提交不一致（已忽略，防旧通知落错笔）",
                target_id=f"refund_request#{req.id}",
                reason=f"通知={out_refund_no} 当前={req.out_refund_no}",
            )
            return 200, {"code": "SUCCESS", "message": "已忽略（单号非当前提交）"}
        finalize = RefundService(self.db)._finalize_refund
        state = (data.refund_status or "").upper()
        if state == "SUCCESS":
            # WM12-C（审查 P1-7）：退款回调必须与**申请金额**比对——"微信只退了 10 元、
            # 本地把整单记成已退款"这类不一致，原先完全没人发现（直接照抄回调的结果）。
            # 不符 → 不落终态 + 审计 + 400（让人工核对；照抄微信金额的代价是本地账实不符）。
            if data.refund_amount is None:
                # P1-14（2026-10-09）：**缺金额即拒**——与支付侧同口径（支付回调缺金额直接拒）。
                # 原实现只留一条 anomaly 后继续按 `req.amount` 落"已退款"：微信字段改名或
                # 部分退款场景下，本地会把整笔记成已退、订单转 refunded，账实不符。
                self._audit_anomaly(
                    "退款回调未携带退款金额，拒绝落终态（如实处置）",
                    target_id=str(req.id),
                    reason=f"out_refund_no={out_refund_no}",
                )
                return 400, {"code": "FAIL", "message": "退款回调缺退款金额"}
            elif Decimal(data.refund_amount).quantize(Decimal("0.01")) != Decimal(
                req.amount
            ).quantize(Decimal("0.01")):
                self._audit_anomaly(
                    "退款回调金额与申请金额不符，拒绝落终态",
                    target_id=str(req.id),
                    reason=(
                        f"回调={data.refund_amount} 申请={req.amount} out_refund_no={out_refund_no}"
                    ),
                )
                return 400, {"code": "FAIL", "message": "退款金额不符"}
            result = refund_online.finalize_gateway_result(
                self.db,
                req.id,
                success=True,
                remark=f"微信退款到账（{out_refund_no}）",
                finalize=finalize,
                expected_out_refund_no=out_refund_no,
            )
            ignored = bool(result.get("ignored"))
            if not ignored:
                message = "已退款"
            elif result.get("reason") == "state_not_processable":
                message = "状态不可推进，已忽略并留痕"
            else:
                message = "重复通知已忽略"
            return 200, {"code": "SUCCESS", "message": message}
        if state in ("CLOSED", "ABNORMAL"):
            result = refund_online.finalize_gateway_result(
                self.db,
                req.id,
                success=False,
                remark=f"微信退款未成功（{state}，{out_refund_no}）",
                finalize=finalize,
                expected_out_refund_no=out_refund_no,
            )
            ignored = bool(result.get("ignored"))
            if not ignored:
                message = "已记失败"
            elif result.get("reason") == "state_not_processable":
                message = "状态不可推进，已忽略并留痕"
            else:
                message = "重复通知已忽略"
            return 200, {"code": "SUCCESS", "message": message}
        # PROCESSING 等中间态：保持"执行中"，等下一次通知（不 commit 会丢审计，所以显式提交）
        self.db.commit()
        return 200, {"code": "SUCCESS", "message": "处理中，等待后续通知"}

    # ---------- 开发/验收通道 ----------

    @staticmethod
    def _notify_hint(body: str) -> dict:
        """从回调报文里**尽力**提取可定位字段（解不开密文时也能人工核对）。"""
        import hashlib
        import json
        import re

        out: dict[str, str] = {}
        raw = body or ""
        out["digest"] = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
        try:
            data = json.loads(raw or "{}")
            if isinstance(data, dict):
                out["event_type"] = str(data.get("event_type", "") or "")
                out["notify_id"] = str(data.get("id", "") or "")
        except (ValueError, TypeError):
            pass
        m = re.search(r'"out_trade_no"\s*:\s*"([A-Za-z0-9_\-]{4,64})"', raw)
        if m:
            out["out_trade_no"] = m.group(1)
        m2 = re.search(r'"out_refund_no"\s*:\s*"([A-Za-z0-9_\-]{4,64})"', raw)
        if m2:
            out["out_refund_no"] = m2.group(1)
            out.setdefault("out_trade_no", m2.group(1))
        return out

    @staticmethod
    def _parse_envelope(body: str) -> dict | None:
        try:
            envelope = json.loads(body)
        except (TypeError, ValueError):
            return None
        return envelope if isinstance(envelope, dict) else None

    def _merchant_guard(self, data, *, scene: str) -> tuple[int, dict] | None:
        """B1-7（2026-11-27 双审查 P2）：解密后校验 **mchid / appid 属于本系统**。

        为什么必须校验：v3 回调的签名只证明"报文由微信签的"，**不证明这笔钱是我们的**——
        别人的商户回调打到本地址（配置串了 / 换商户号后旧商户回调还在路上）时，只要
        `out_trade_no` 与金额碰巧对得上，就会照常入账或把退款项落终态。

        口径（三条，都不许"猜"）：
        · 配置有值 且 回调有值 → 必须**逐字相等**，不等即拒（400 + 资金异常待办）；
        · 任一侧为空 → **跳过该项**（退款通知的明文本来就没有 `appid`；mock 通道与 dev 环境
          也没配商户号）。生产 `validate_production` 已强制这两个键非空，所以"跳过"只可能
          发生在非生产环境或"该通知本就不带这个字段"上；
        · 拒绝用 **400 FAIL**（与"金额不符"同口径）：返回 200 会让微信停止重试，而
          "商户号配错 / 换了商户号"这类问题要我们自己去修——重试噪音换来待办里一条能定位的
          异常；静默 200 的代价是钱进了账、系统不知道。

        本方法只做归属判断，**不写业务库**（唯一副作用是 anomaly 待办）。
        """
        from backend.config import get_settings

        settings = get_settings()
        problems: list[str] = []
        expected_mch = (getattr(settings, "WECHAT_MCH_ID", "") or "").strip()
        got_mch = (getattr(data, "mchid", "") or "").strip()
        if expected_mch and got_mch and got_mch != expected_mch:
            problems.append(f"mchid 回调={got_mch} 期望={expected_mch}")
        expected_app = (getattr(settings, "WECHAT_APP_ID", "") or "").strip()
        got_app = (getattr(data, "appid", "") or "").strip()
        if expected_app and got_app and got_app != expected_app:
            problems.append(f"appid 回调={got_app} 期望={expected_app}")
        if not problems:
            return None
        self._audit_anomaly(
            f"{scene}的商户信息与本系统不符，拒绝处理（不入账、不落终态）",
            target_id=(getattr(data, "out_trade_no", "") or "") or UNVERIFIED_BODY_REF,
            reason="; ".join(problems),
        )
        return 400, {"code": "FAIL", "message": "商户信息不符"}

    @staticmethod
    def _decrypt(gateway, envelope: dict):
        resource = envelope.get("resource") or {}
        ciphertext = str(resource.get("ciphertext") or "")
        if not ciphertext:
            return None
        try:
            return run_coro(
                gateway.decrypt_callback_data(
                    ciphertext,
                    str(resource.get("nonce") or ""),
                    str(resource.get("associated_data") or ""),
                )
            )
        except Exception as exc:
            logger.error("支付回调解密失败: %s", exc, exc_info=True)
            return None

    def _flag_duplicate_paid(self, locked, callback_transaction_id: str) -> None:
        """已 PAID 订单收到支付回调时的留痕口径（2026-10-30 大审查 P1-3）。

        人工确认收款（`confirm-payment`）不写流水号；此后若又收到线上支付成功回调，
        很可能**线下+线上双收**。原逻辑只在"库内流水号非空且不同"时留痕，人工收款
        这一族静默 200 → 钱多收了没人知道。两条分支都必须进资金异常待办。
        """
        if not locked.transaction_id:
            self._audit_anomaly(
                "订单已人工确认收款又收到线上支付回调（需核对是否重复收款）",
                target_id=locked.order_no,
                reason=f"库内无流水号 回调={callback_transaction_id}",
            )
        elif locked.transaction_id != callback_transaction_id:
            self._audit_anomaly(
                "订单已支付但回调流水号不同（需人工核对）",
                target_id=locked.order_no,
                reason=f"库内={locked.transaction_id} 回调={callback_transaction_id}",
            )

    def _audit_anomaly(
        self,
        message: str,
        *,
        target_id: str = "",
        reason: str = "",
        admin=None,
    ) -> None:
        """异常/演练留痕（**不抛错**：回调路径的任何异常都不能变成"无应答"）。

        资金相关异常必须留痕，否则出问题时只能看到"钱少了"而查不到经过。

        **调用边界（第十轮 W4-D4）**：验签**之前**的分支（验签异常/验签不通过）不再走这里
        ——未认证请求的内容不可信，也不该获得写库能力（那里只 `logger.warning`）。
        本函数只服务"验签通过之后"的异常；无业务对象可定位时用**固定**键
        （`UNVERIFIED_BODY_REF` / `DECRYPT_FAILED_REF`），不再拿请求体摘要当键。
        """
        logger.warning("支付异常留痕: %s | %s", message, reason)
        # 第八轮审查 P1-3：留痕的**落库副作用有界**（超预算只进进程日志，不写审计/待办）
        if not _anomaly_budget_ok():
            logger.error(
                "资金异常留痕超频（>%s/分钟），本条只进进程日志不落库：%s | %s",
                ANOMALY_PER_MINUTE,
                message,
                reason[:120],
            )
            return
        # 2026-10-12 拍板（P10）：**资金异常要进管理端待办**。原先只写审计行，而审计页仅超管可见
        # ——"钱收了没入账"这类事故只能靠人主动翻页面。这里同事务补一条待办（失败不影响留痕）。
        try:
            from backend.common.admin_notification_models import AdminNotification
            from backend.common.admin_notifications import AdminNotifyService

            # P1-3（2026-10-18 第七十五批）：原先 `ref_id=target_id or "-"` + **默认去重键**
            # （`"1"`）+ 不传 `ignore_handled` → ① 定位不到对象的异常**全系统挤在一条待办**上；
            # ② 一旦被标记已处理，后续同类异常**永久静默**（唯一索引命中已处理行）。
            # 改法（同 `catalog/damage_ops.py` 赔偿待办先例）：业务键 = 异常类型；
            # 无对象时 `ref_id` 按**报文指纹**各自成键（同一报文重投仍幂等）；
            # `ignore_handled=True` 让"处理过之后又出事"能重新提醒。
            digest = (
                getattr(self, "_body_digest", "")
                or hashlib.sha1(f"{message}|{reason}".encode()).hexdigest()[:12]
            )
            AdminNotifyService(self.db).send(
                scene=AdminNotification.SCENE_PAYMENT_ANOMALY,
                title="【资金异常】",
                content=f"【资金异常】{message}｜{reason[:160]}",
                ref_type=AdminNotification.REF_CHILD,
                ref_id=target_id or f"anomaly:{digest}",
                dedup_key=f"evt:{message}",
                ignore_handled=True,
                applicant_name="系统",
            )
        except Exception:  # noqa: BLE001 —— 待办失败不能反过来影响资金留痕
            logger.exception("资金异常待办写入失败（审计已留痕）")
        publish_audit(
            self.db,
            admin=admin or self._system_actor(),
            action="payment.anomaly",
            target_type="order",
            target_id=target_id or "-",
            detail={"message": message},
            reason=reason,
        )
        self.db.commit()
