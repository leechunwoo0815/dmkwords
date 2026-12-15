// 审核弹窗（第两百一十三批：从 RefundCenter.tsx 抽出）
//
// 通过/拒绝共用；退会「通过」时在弹窗里展示预估结算明细（X2：明批，防止"点完才知道退多少"）。
import { Input, Modal, Typography } from "antd";

import type { SettlePreview } from "../../api/refunds";
import type { ReviewRequest } from "./meta";

export interface ReviewModalProps {
  target: ReviewRequest | null;
  remark: string;
  settlePreview: SettlePreview | null;
  settlePreviewError: boolean;
  onRemarkChange: (v: string) => void;
  onOk: () => void;
  onCancel: () => void;
}

export function ReviewModal({
  target,
  remark,
  settlePreview,
  settlePreviewError,
  onRemarkChange,
  onOk,
  onCancel,
}: ReviewModalProps) {
  return (
    <Modal
      title={target?.title}
      open={!!target}
      okText={target?.approve ? "确认通过" : "确认拒绝"}
      cancelText="取消"
      onOk={onOk}
      onCancel={onCancel}
    >
      <Typography.Paragraph>{target?.content}</Typography.Paragraph>
      {target?.kind === "withdrawal" &&
        target.approve &&
        (settlePreviewError ? (
          <Typography.Text type="warning">预估获取失败，可继续审核（以结算结果为准）</Typography.Text>
        ) : !settlePreview ? (
          <Typography.Text type="secondary">预估计算中…</Typography.Text>
        ) : (
          <div style={{ marginBottom: 12 }}>
            {settlePreview.items.map((it, i) => (
              <div key={i} style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                <span>{it.kind === "deposit" ? "押金退款" : `订单 ${it.order_no ?? ""}`}</span>
                <span style={{ color: "var(--color-text-tertiary)" }}>{it.rule}</span>
                <Typography.Text strong>￥{Number(it.amount).toLocaleString()}</Typography.Text>
              </div>
            ))}
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                borderTop: "1px solid var(--color-divider)",
                marginTop: 6,
                paddingTop: 6,
              }}
            >
              <Typography.Text strong>预估退款合计</Typography.Text>
              <Typography.Text strong style={{ color: "var(--color-danger)", fontSize: 16 }}>
                ￥{Number(settlePreview.total).toLocaleString()}
              </Typography.Text>
            </div>
          </div>
        ))}
      <Input.TextArea
        rows={2}
        value={remark}
        onChange={(e) => onRemarkChange(e.target.value)}
        placeholder={target?.approve ? "备注（可选）" : "拒绝原因（必填，家长可见）"}
      />
    </Modal>
  );
}
