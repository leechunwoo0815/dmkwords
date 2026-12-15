// 收款确认后的「下一步」弹窗（第一百九十五批初版 → 第一百九十六批改为**按订单类型驱动**）
//
// 甲方 2026-11-30 定稿的动线：观察期/年费只开通身份，**押金未缴时借书与预约都会被拦**
// → 主推"收押金"（建单后直接接收款确认）→ 押金到账 → 主推"去借阅操作台"。
// 99 元首场活动费与活动费 → 主推"去活动管理"。自定义单 → 只显示金额 + 关闭。
// 决策规则在 `nextStep.ts`（纯函数，有 13 条用例）；本组件只负责取数、渲染与调动作。
import { App as AntdApp, Button, Descriptions, Modal, Space, Spin, Tag, Typography } from "antd";
import { useEffect, useState } from "react";

import { apiGetChild, type Child, type Order } from "../../api/members";
import { apiGetDeposit, type Deposit } from "../../api/deposits";
import { alternativesFor, nextStepFor, type NextStepKey } from "./nextStep";

const MEMBER_LABEL: Record<string, string> = {
  none: "未入会",
  observation: "观察期",
  pending_evaluation: "待评估",
  formal: "正式会员",
  expired: "已过期",
  withdrawn: "已退会",
};

const ORDER_LABEL: Record<string, string> = {
  first_activity_fee: "首场亲子活动费",
  observation_fee: "观察期会员费",
  formal_fee: "年费",
  activity_fee: "活动费",
  deposit: "押金",
  deposit_supplement: "押金补缴",
  custom: "自定义单",
};

const GO_LABEL: Record<NextStepKey, string> = {
  go_circulation: "去借阅操作台",
  go_activities: "去活动管理",
  go_deposits: "去押金管理",
  collect_deposit: "创建押金订单",
  collect_supplement: "收押金补缴",
};

const ALT_KEYS: NextStepKey[] = ["go_circulation", "go_activities", "go_deposits"];

interface Props {
  order: Order | null;
  onClose: () => void;
  /** 打开该孩子的阅读档案 */
  onOpenReading: (child: Child) => void;
  /** 导航到其他页（带上下文孩子） */
  onGo: (key: NextStepKey, child: Child) => void;
  /** 建押金单/补缴单（父组件负责建单 + 接收款确认） */
  onCreateDeposit: (child: Child, kind: "deposit" | "supplement") => Promise<void>;
}

export default function PayNextStepModal({
  order,
  onClose,
  onOpenReading,
  onGo,
  onCreateDeposit,
}: Props) {
  const { message } = AntdApp.useApp();
  const [child, setChild] = useState<Child | null>(null);
  const [deposit, setDeposit] = useState<Deposit | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    if (!order) {
      setChild(null);
      setDeposit(null);
      setLoadError("");
      return;
    }
    const childId = order.child_id;
    if (childId == null) {
      setLoadError("该订单没有关联孩子，无法给出下一步建议");
      return;
    }
    setLoading(true);
    setLoadError("");
    Promise.allSettled([apiGetChild(childId), apiGetDeposit(childId)])
      .then(([childRes, depositRes]) => {
        if (!alive) return;
        if (childRes.status === "fulfilled") {
          setChild(childRes.value);
        } else {
          setLoadError("孩子信息取数失败——动作入口仍可用，但判断依据可能不准");
        }
        // 押金取数失败按"未知"处理：不阻断弹窗，只是不推荐收押金
        setDeposit(depositRes.status === "fulfilled" ? depositRes.value : null);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [order]);

  const orderType = order?.order_type ?? "";
  const plan = nextStepFor(orderType, deposit ? { status: deposit.status, unpaid_balance: deposit.unpaid_balance } : null);
  const code = child?.member_code ?? "";
  const isCustom = orderType === "custom";

  const copyCode = async () => {
    if (!code) {
      message.warning("该孩子还没有入馆码，请先刷新会员列表");
      return;
    }
    try {
      await navigator.clipboard.writeText(code);
      message.success(`已复制入馆码 ${code}，可直接微信发给家长`);
    } catch {
      message.warning(`复制失败，请手动记录入馆码：${code}`);
    }
  };

  const runPrimary = async () => {
    if (!child || !plan.primary) return;
    const key = plan.primary.key;
    if (key === "go_circulation" || key === "go_activities" || key === "go_deposits") {
      onGo(key, child);
      return;
    }
    setBusy(true);
    try {
      await onCreateDeposit(child, key === "collect_supplement" ? "supplement" : "deposit");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="收款完成 · 下一步"
      open={order !== null}
      onCancel={onClose}
      footer={null}
      destroyOnHidden
      width={560}
    >
      {loading ? (
        <div style={{ padding: "24px 0", textAlign: "center" }}>
          <Spin />
        </div>
      ) : (
        <>
          <Descriptions column={1} size="small" bordered>
            <Descriptions.Item label="孩子">{child?.name ?? "—"}</Descriptions.Item>
            <Descriptions.Item label="本次收款">
              {ORDER_LABEL[orderType] ?? orderType}
              {order ? ` · ￥${Number(order.amount).toLocaleString()}` : ""}
            </Descriptions.Item>
            {!isCustom && (
              <>
                <Descriptions.Item label="会员状态">
                  {child ? (MEMBER_LABEL[child.member_status] ?? child.member_status) : "—"}
                </Descriptions.Item>
                <Descriptions.Item label="押金状态">
                  {deposit
                    ? `${deposit.status}（可用 ￥${deposit.available_amount}，待结清 ￥${deposit.unpaid_balance}）`
                    : "未缴纳 / 未建押金账户"}
                </Descriptions.Item>
                <Descriptions.Item label="入馆码">
                  <Typography.Text strong copyable={code ? { text: code } : false}>
                    {code || "—"}
                  </Typography.Text>
                </Descriptions.Item>
              </>
            )}
          </Descriptions>

          <div style={{ marginTop: 12 }}>
            <Tag color={plan.primary ? "blue" : "default"}>推荐下一步</Tag>
            <Typography.Text>{plan.reason}</Typography.Text>
          </div>
          {loadError && (
            <Typography.Paragraph type="warning" style={{ marginTop: 8, marginBottom: 0, fontSize: 12 }}>
              {loadError}
            </Typography.Paragraph>
          )}

          <Space wrap style={{ marginTop: 12 }}>
            {plan.primary && (
              <Button type="primary" loading={busy} onClick={() => void runPrimary()}>
                {plan.primary.label}
              </Button>
            )}
            {!isCustom && (
              <Button onClick={() => void copyCode()} disabled={!code}>
                复制入馆码
              </Button>
            )}
            {!isCustom && child && (
              <Button onClick={() => onOpenReading(child)}>查看阅读档案</Button>
            )}
          </Space>

          {!isCustom && (
            <div style={{ marginTop: 8 }}>
              <Typography.Text type="secondary" style={{ fontSize: 12, marginRight: 8 }}>
                其他入口：
              </Typography.Text>
              <Space wrap size={4}>
                {alternativesFor(orderType)
                  .filter((k) => ALT_KEYS.includes(k) && k !== plan.primary?.key)
                  .map((k) => (
                    <Button key={k} size="small" type="link" onClick={() => child && onGo(k, child)}>
                      {GO_LABEL[k]}
                    </Button>
                  ))}
              </Space>
            </div>
          )}

          {isCustom && (
            <Typography.Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 0, fontSize: 12 }}>
              自定义单只记资金流水，不改会员与押金状态。
            </Typography.Paragraph>
          )}
        </>
      )}
    </Modal>
  );
}
