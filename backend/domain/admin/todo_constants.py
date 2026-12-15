# backend/domain/admin/todo_constants.py — 待办场景/扫描上限常量（批 284 从 todo_service 抽出）
"""为什么单独成文件：`todo_service.py` 已 835 行、撞架构关 800 行上限，而下面这组常量
是**判据/口径**（哪些场景是知会、哪些场景参与计数、扫描窗口多大），与查询实现分开也更清楚。

口径：
- `NOTICE_SCENES`：纯知会（里程碑），不进待办墙默认名单，也**不进 todo-counts 查询**；
- `MANUAL_PENDING_SCENES`：没有可推导业务单据、必须人工销项的场景；
- `TODO_COUNT_SCENES`：会变成“待处理”的场景白名单（批 284：只查这些，避免里程碑等
  永不销项的行把未销项集合撑成历史全量）；
- `TODO_SCAN_LIMIT` / `TODO_OPEN_LIMIT`：已审结历史窗口 / 未销项灾难兜底。
"""

from __future__ import annotations

from backend.common.admin_notification_models import AdminNotification

#: **知会类场景**（运营感知，不是待审事项）：不进待办墙默认名单，只有显式按 `scene` 筛选才出现。
#: G9（2026-10-13 第五十五轮）：里程碑达成是"通知馆员去线下表扬/发朋友圈"的知会，
#: 没有待审状态机、也没有可处理动作——混在待办列表里只是噪声（用户 2026-10-13 明确要求分开）。
#: 后续新增同类（纯知会、无人工审结动作）的 scene 时加进本元组即可。
NOTICE_SCENES: tuple[str, ...] = (AdminNotification.SCENE_MILESTONE_ACHIEVED,)

#: **人工销项类场景**（2026-10-14 第六十轮新增）：事项**没有可推导显示态的业务单据**或
#: 推导依据（报损赔偿要等馆员线下定赔、资金异常要人工核查、活动订单作废要知会收银台），
#: 故生成即「待处理」，馆员跟进完后**手动标记已处理**收口（T20c 覆盖层对 pending 生效）。
#:
#: 为什么必须在这里显式列举：`resolve_many` 原先**只按 `ref_type` 分派**，这三类
#: （2026-10-12 拍板 P4/P5/P10 新增）的 ref_type 分别撞上了别人的分支——
#: `copy_damage_compensation`/`payment_anomaly` 用 `REF_CHILD` → 落进「入会跟进」推导
#: （孩子是有效会员就显示"已审结"，赔偿待办等于挂不上墙）；`activity_order_voided` 用
#: `REF_ACTIVITY` → 落进「活动批量退款」推导（活动已取消、无退款单 → 立即"已审结"）。
#: 且 `payment_anomaly` 的 ref_id 是**订单号 `DMK…`**（非数字），流经 `_child_states` 的
#: `int()` 会抛 ValueError → **整张待办墙 500**（超管视角 `/to-do-counts` 与 `/inbox` 同挂）。
#: 场景一级判定放在 ref_type 分派之前，两个症状一并消除。
MANUAL_PENDING_SCENES: dict[str, str] = {
    AdminNotification.SCENE_COPY_DAMAGE_COMPENSATION: "赔偿待处理",
    AdminNotification.SCENE_PAYMENT_ANOMALY: "资金异常·待核查",
    AdminNotification.SCENE_ACTIVITY_ORDER_VOIDED: "已作废·请知会收银台",
}

#: **参与 todo-counts 计数的场景**（批 284 / 七维 P2）：只查会变成"待处理"的场景。
#: 里程碑等 NOTICE_SCENES 永不计入，且它们从不写 handled_at——原实现把它们一并 `.all()`
#: 回来再解析成 DONE，导致未销项集合随历史单调增长（60s 轮询放大）。
TODO_COUNT_SCENES: tuple[str, ...] = (
    AdminNotification.SCENE_REFUND_APPLY,
    AdminNotification.SCENE_REFUND_EXECUTE_FAILED,
    AdminNotification.SCENE_WITHDRAWAL_APPLY,
    AdminNotification.SCENE_TRANSFER_APPLY,
    AdminNotification.SCENE_TRANSFER_EXPIRING,
    AdminNotification.SCENE_ACTIVITY_BATCH_REFUND,
    AdminNotification.SCENE_ACTIVITY_ENROLL_MANUAL,
    AdminNotification.SCENE_MEMBER_FOLLOW_UP,
    AdminNotification.SCENE_ACTIVITY_ORDER_VOIDED,
    AdminNotification.SCENE_COPY_DAMAGE_COMPENSATION,
    AdminNotification.SCENE_PAYMENT_ANOMALY,
    AdminNotification.SCENE_PENDING_EVALUATION,
    AdminNotification.SCENE_DEPOSIT_SETTLE,
    AdminNotification.SCENE_RESERVATION_EXCEPTION,
    AdminNotification.SCENE_REFUND_REVIEW_TIMEOUT,
    AdminNotification.SCENE_WITHDRAWAL_REVIEW_TIMEOUT,
)

#: 待办墙**已审结历史**的读取窗口（第七轮 P2-2，2026-10-18）：显示态要 JOIN 业务表实时算，
#: SQL 无法按显示态先分页，故取"最近 N 条"作窗口——万级历史累积后每次开页仍是定长读取。
#: 窗口外的老记录不丢：界面有说明条，且「通知中心」的场景/关键词筛选可定位。
TODO_SCAN_LIMIT = 2000

#: **未销项**候选上限（同批）：未销项一条不落是"待处理不丢"的前提，故上限只作灾难兜底
#: （正常馆的未销项是几十条量级）；触顶时告警 + `truncated` 显形，不静默丢。
TODO_OPEN_LIMIT = 5000
