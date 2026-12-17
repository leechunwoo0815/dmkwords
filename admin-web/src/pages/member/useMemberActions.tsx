// 会员域三个"会动钱/动状态"的动作（第两百一十一批：从 MemberManage.tsx 抽出）
//
// 发起退款申请 / 标记待评估 / 评估通过——都带 Modal.confirm + 留痕输入 + 成功文案，
// 且文案口径有过踩坑（P2-61：退款只建"待审"申请，钱没出去）。集中一处便于审查与复用。
import { App as AntdApp, Input, Modal } from "antd";

import { apiEvaluateApprove, apiMarkPendingEvaluation, apiRefundOrder, type Child, type Order } from "../../api/members";
import { useAuth } from "../../auth";
import { TODO_REFRESH_EVENT } from "../../hooks/useTodoCounts";
import { cfgNum, type ConfigMap } from "../../hooks/useConfigs";

export function useMemberActions({
  configs,
  reloadChildren,
  reloadOrders,
  goOrdersFirstPage,
}: {
  configs: ConfigMap;
  /** 刷新当前页孩子列表 */
  reloadChildren: () => void;
  /** 刷新当前页订单列表 */
  reloadOrders: () => void;
  /** 切到订单 tab 并回到第 1 页（已有订单 tab 时直接重拉第 1 页） */
  goOrdersFirstPage: () => void;
}) {
  const { message } = AntdApp.useApp();
  const { user } = useAuth();
  const isSuper = user?.role === "superadmin";

  // P2-61（第八轮）：**文案必须如实**——本按钮调的是 `/orders/{id}/refund`，
  // 后端 B-15 改造后它**只建一笔"待审"退款申请**（走 R-308 审核链：review→execute），
  // 钱**没有**出去。原先标题写"订单退款执行"、成功提示写"订单已退款"，
  // 操作员会以为钱已经退了（资金口径误导，属"声称已执行"族）。
  const onRefundOrder = (o: Order) => {
    // 批 290C（P1-17 / S666）：退款申请是超管专属动作——hook 本地也判门
    if (!isSuper) {
      message.error("仅超级管理员可发起退款申请");
      return;
    }
    let remarkInput = "";
    Modal.confirm({
      title: "发起退款申请（待审核）",
      content: (
        <div>
          <div style={{ marginBottom: 8 }}>
            {o.order_no} · ￥{Number(o.amount).toLocaleString()}（仅超管；{cfgNum(configs, "first_activity_fee", 99)} 元资格随退款恢复）
          </div>
          <div style={{ marginBottom: 8, color: "var(--color-warning)" }}>
            这里只**发起申请**，钱不会立即退出——需再到「退款中心」审核通过并执行。
          </div>
          <Input.TextArea rows={2} onChange={(e) => { remarkInput = e.target.value; }} placeholder="退款说明（留痕）" />
        </div>
      ),
      okText: "发起申请",
      onOk: async () => {
        try {
          const r = await apiRefundOrder(o.id, remarkInput || "退款执行");
          // 如实告知下一步（去哪审、当前状态）
          message.success(`已发起退款申请（${r?.status ?? "待审核"}）——请到「退款中心」审核执行`);
          window.dispatchEvent(new Event(TODO_REFRESH_EVENT));
          reloadOrders();
        } catch (e) {
          message.error((e as Error).message);
        }
      },
    });
  };

  const onMarkPendingEvaluation = (c: Child) => {
    let reason = "";
    Modal.confirm({
      title: `标记 ${c.name} 为待评估`,
      content: (
        <div>
          <div style={{ marginBottom: 8 }}>
            观察期到期后标记（权益保留、无时限）；到期自动转换任务将在通知模块上线。操作将写入审计日志。
          </div>
          <Input.TextArea rows={2} placeholder="操作原因（留痕，如：观察期一个月已到）" onChange={(e) => { reason = e.target.value; }} />
        </div>
      ),
      okText: "标记待评估",
      onOk: async () => {
        try {
          const r = await apiMarkPendingEvaluation(c.id, reason.trim() || "观察期到期，标记待评估");
          message.success(`${r.name} 已标记为待评估`);
          reloadChildren();
        } catch (e) {
          message.error((e as Error).message);
          return Promise.reject(e);
        }
      },
    });
  };

  const onEvaluateApprove = (c: Child) => {
    let reason = "";
    Modal.confirm({
      title: `评估通过 — ${c.name} 转正`,
      content: (
        <div>
          <div style={{ marginBottom: 8 }}>
            转正需支付正式年费（二孩折扣自动判定）：确认后将创建年费订单（待人工确认），收款确认后自动转为正式会员。
          </div>
          <Input.TextArea rows={2} placeholder="评估结论（留痕，如：听力达标，同意转正）" onChange={(e) => { reason = e.target.value; }} />
        </div>
      ),
      okText: "通过并创建年费订单",
      onOk: async () => {
        try {
          const order = await apiEvaluateApprove(c.id, reason.trim() || "评估通过，转正式会员");
          message.success(`已创建年费订单 ￥${Number(order.amount).toLocaleString()}，请到「订单」页确认收款`);
          goOrdersFirstPage();
        } catch (e) {
          message.error((e as Error).message);
          return Promise.reject(e);
        }
      },
    });
  };

  return { onRefundOrder, onMarkPendingEvaluation, onEvaluateApprove };
}
