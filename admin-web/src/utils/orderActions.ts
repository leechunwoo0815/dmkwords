// utils/orderActions.ts — 订单/押金行「操作列」的唯一门禁矩阵（S2，2026-12-01）
//
// 甲方现场：退款成功后「押金记录」行**还留着可点的退款按钮**（点下去必然报错），
// 已退款的会员费订单**操作列完全空白**（想核对时间线无路可走）。
// 根因：原判断只看 `status === "paid"`。而订单在退款审核期间一直是 paid（执行成功才翻 refunded），
// 押金单的退款走押金账户、订单状态永远是 paid —— 于是按钮该藏的没藏、该给的没给。
//
// 本矩阵是**纯函数**，前端单测直接对它断言；后端同一套判定（`OrderService.refund_order`
// 对已退款返回 409「已退款」）。
//
// | 行状态 | 可点动作 |
// |---|---|
// | 待人工确认（pending_manual_confirm） | 确认收款 / 取消 |
// | paid + 退款在途（pending/approved/processing） | 查看退款进度（禁再发起） |
// | paid + 未退过款 + 非押金单 | 退款 |
// | paid + 押金单（deposit/deposit_supplement） | 仅查看流水（押金退款随退会/转让流程自动发起） |
// | refunded / cancelled | 仅查看流水 |
// | 任意已发生资金的行 | 查看流水（下单→收款→退款全链只读） |
export type OrderAction =
  | "confirm_pay"
  | "cancel"
  | "view_voucher"
  | "refund"
  | "view_refund_progress"
  | "view_timeline";

export interface OrderActionRow {
  status: string;
  order_type: string;
  refund_status?: string | null;
  voucher_path?: string | null;
}

/** 押金账户类的订单：退款必须走退会/转让/退款中心，**不允许**从订单行单笔发起
 *  （后端同口径：`押金退款不能单独发起`）。 */
const DEPOSIT_ORDER_TYPES = new Set(["deposit", "deposit_supplement"]);

/** 退款在途（含审核通过待执行）：此时再发起会被后端 409，UI 必须换成「查看退款进度」。 */
const REFUND_IN_FLIGHT = new Set(["pending", "approved", "processing"]);

export function orderActions(o: OrderActionRow): OrderAction[] {
  const refundStatus = o.refund_status ?? "";
  const isDepositOrder = DEPOSIT_ORDER_TYPES.has(o.order_type);
  const acts: OrderAction[] = [];

  if (o.status === "pending_manual_confirm") {
    acts.push("confirm_pay", "cancel");
  }
  if (o.status === "paid") {
    if (o.voucher_path) acts.push("view_voucher");
    if (!isDepositOrder) {
      if (REFUND_IN_FLIGHT.has(refundStatus)) acts.push("view_refund_progress");
      else if (refundStatus !== "refunded" && refundStatus !== "transferred") acts.push("refund");
    }
  }
  // 已退款/已取消/押金单：至少给一条只读入口（客户要核对时间线）
  if (["paid", "refunded", "cancelled"].includes(o.status)) {
    acts.push("view_timeline");
  }
  return acts;
}

/** 是否存在**可发起**的退款动作（押金单/在途/已退一律 false）。 */
export function canInitiateRefund(o: OrderActionRow): boolean {
  return orderActions(o).includes("refund");
}
