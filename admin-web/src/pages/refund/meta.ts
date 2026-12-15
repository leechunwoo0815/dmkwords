// 退款中心的文案与状态色（第两百一十三批：从 RefundCenter.tsx 抽出）
//
// 退款 7 态（R-308）/ 退会 6 态（R-311）/ 转让状态共用一份表：三张台账的「状态」列口径必须一致，
// 否则同一笔钱在不同 tab 里说法不同。
export const KIND_LABEL: Record<string, string> = { order: "订单退款", deposit: "押金退款" };

/** 三个台账共用的分页/上限口径（服务端分页 + X-List-Limit 提示条） */
export interface TabPager {
  current: number;
  pageSize: number;
  /** 服务端返回的全量行数（null = 未知） */
  total: number | null;
  /** 后端硬上限（达到时分页组件提示"可能还有更多"） */
  limit: number | null;
  onChange: (page: number, pageSize: number) => void;
}

/** 审核请求（通过/拒绝的标题与正文由台账行拼好传给弹窗） */
export interface ReviewRequest {
  kind: "refund" | "withdrawal" | "transfer";
  id: number;
  approve: boolean;
  title: string;
  content: string;
}

export const ORDER_TYPE_LABEL: Record<string, string> = {
  observation_fee: "观察期费",
  formal_fee: "年费",
  first_activity_fee: "首场活动",
  activity_fee: "活动费",
  deposit: "押金",
  deposit_supplement: "押金补缴",
};

export const STATUS_LABEL: Record<string, string> = {
  // 退款 7 态（R-308）
  pending: "待审核",
  approved: "已通过",
  processing: "执行中",
  refunded: "已退款",
  failed: "退款失败",
  rejected: "已拒绝",
  cancelled: "已撤销",
  // 退会 6 态（R-311）
  applying: "已申请",
  pending_settle: "待结算",
  refunding: "退款中",
  completed: "已完成",
  // 转让
  expired: "已超时",
};

export const STATUS_TOOLTIP: Record<string, string> = {
  pending_settle: "结算中：退款单已生成，请在「退款」tab 逐单执行",
  refunding: "执行中：等待关联退款单处理，进度见「退款」tab",
  completed: "退会已完成（所有退款单均已结清）",
};

export const STATUS_COLOR: Record<string, string> = {
  pending: "orange",
  approved: "green",
  processing: "blue",
  refunded: "green",
  failed: "red",
  rejected: "red",
  cancelled: "default",
  expired: "default",
  applying: "orange",
  pending_settle: "gold",
  refunding: "blue",
  completed: "green",
};
