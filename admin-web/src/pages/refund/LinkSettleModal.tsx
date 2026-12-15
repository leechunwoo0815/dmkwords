// 联动退会「查看详情」（第两百一十三批：从 RefundCenter.tsx 抽出）
//
// R4（#2）：联动退会单由退款/转让流程驱动创建，超管只读——这里复用 settle-preview 明细，
// 不提供任何审核按钮。
import { Modal, Typography } from "antd";

import type { SettlePreview, WithdrawalItem } from "../../api/refunds";

export function LinkSettleModal({
  target,
  settle,
  error,
  onClose,
}: {
  target: WithdrawalItem | null;
  settle: SettlePreview | null;
  error: boolean;
  onClose: () => void;
}) {
  return (
    <Modal
      title={target ? `${target.child_name}·联动退会（随退款自动推进）` : ""}
      open={!!target}
      footer={null}
      onCancel={onClose}
    >
      <Typography.Paragraph type="secondary">
        该单由退款/转让流程驱动创建，随退款自动推进（无需审核操作）。
      </Typography.Paragraph>
      {error ? (
        <Typography.Text type="warning">结算明细获取失败（该单可能无可退项）</Typography.Text>
      ) : !settle ? (
        <Typography.Text type="secondary">结算明细计算中…</Typography.Text>
      ) : (
        <div>
          {settle.items.map((it, i) => (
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
              ￥{Number(settle.total).toLocaleString()}
            </Typography.Text>
          </div>
        </div>
      )}
    </Modal>
  );
}
