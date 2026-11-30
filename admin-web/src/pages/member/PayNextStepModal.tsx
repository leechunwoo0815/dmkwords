// 收款确认后的「下一步」弹窗（第一百九十五批：运营效率）
//
// 为什么单独成组件：`MemberManage.tsx` 已有 1300+ 行（在行数白名单里），本批不再往里塞
// 整段 JSX。收款是运营每天做得最多的动作，收完款真正要做的是**把权益交付给家长**：
// 复制入馆码发微信、约下次到店、看一眼阅读档案——原来都要回列表重新找这个孩子。
import { App as AntdApp, Button, Descriptions, Modal, Space, Typography } from "antd";

import type { Child } from "../../api/members";

const MEMBER_LABEL: Record<string, string> = {
  none: "未入会",
  observation: "观察期",
  pending_evaluation: "待评估",
  formal: "正式会员",
  expired: "已过期",
  withdrawn: "已退会",
};

interface Props {
  child: Child | null;
  onClose: () => void;
  /** 打开同一个孩子的阅读档案抽屉（父组件已有实现） */
  onOpenReading: (child: Child) => void;
  /** 跳到「预约管理」 */
  onGoReservations: () => void;
}

export default function PayNextStepModal({ child, onClose, onOpenReading, onGoReservations }: Props) {
  const { message } = AntdApp.useApp();
  const code = child?.member_code ?? "";

  const copyCode = async () => {
    if (!code) {
      message.warning("该孩子还没有入馆码，请先在会员列表刷新后再试");
      return;
    }
    try {
      await navigator.clipboard.writeText(code);
      message.success(`已复制入馆码 ${code}，可直接发给家长`);
    } catch {
      // 剪贴板被浏览器策略拒绝（非 HTTPS / 无手势）——把码显示在弹窗里，让运营手抄
      message.warning(`复制失败，请手动记录入馆码：${code}`);
    }
  };

  return (
    <Modal
      title="收款完成 · 下一步"
      open={child !== null}
      onCancel={onClose}
      footer={null}
      destroyOnHidden
      width={520}
    >
      {child && (
        <>
          <Descriptions column={1} size="small" bordered>
            <Descriptions.Item label="孩子">{child.name}</Descriptions.Item>
            <Descriptions.Item label="会员状态">
              {MEMBER_LABEL[child.member_status] ?? child.member_status}
            </Descriptions.Item>
            <Descriptions.Item label="到期日">{child.member_expire ?? "—"}</Descriptions.Item>
            <Descriptions.Item label="入馆码">
              <Typography.Text strong copyable={code ? { text: code } : false}>
                {code || "—"}
              </Typography.Text>
            </Descriptions.Item>
          </Descriptions>
          <Space wrap style={{ marginTop: 16 }}>
            <Button type="primary" onClick={() => void copyCode()} disabled={!code}>
              复制入馆码
            </Button>
            <Button onClick={() => onOpenReading(child)}>查看阅读档案</Button>
            <Button onClick={onGoReservations}>去预约管理</Button>
            <Button type="link" onClick={onClose}>
              关闭
            </Button>
          </Space>
          <Typography.Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 0, fontSize: 12 }}>
            入馆码 = 家长到店出示给扫码枪的会员身份；复制后可直接微信发给家长。
          </Typography.Paragraph>
        </>
      )}
    </Modal>
  );
}
