// 执行退款弹窗（第两百一十三批：从 RefundCenter.tsx 抽出）
//
// WM12-B：微信原路退回提示；WM12-C：网关结果未知必须先查单（服务端二次防重，跳过查单重试会被拒）。
import { Alert, Button, Checkbox, Input, Modal, Radio, Typography } from "antd";

import { KIND_LABEL } from "./meta";

export interface ExecTarget {
  id: number;
  childName: string;
  amount: string;
  kind: string;
  retry: boolean;
  /** WM12-B：wechat=自动原路退回，弹窗据此提示 */
  refundChannel?: string;
  /** WM12-C：网关结果未知（禁止跳过查单直接重试） */
  unknown?: boolean;
  /** X-15：该退款是否触发六项复核（押金 / 观察期费 / 年费）；仅这些可显式人工放行 */
  requiresManualOverride: boolean;
}

export interface ExecuteModalProps {
  target: ExecTarget | null;
  success: boolean;
  remark: string;
  manualOverride: boolean;
  queryingId: number | null;
  onSuccessChange: (ok: boolean) => void;
  onRemarkChange: (v: string) => void;
  onManualOverrideChange: (v: boolean) => void;
  onQueryGateway: (id: number) => void;
  onOk: () => void;
  onCancel: () => void;
}

export function ExecuteModal({
  target,
  success,
  remark,
  manualOverride,
  queryingId,
  onSuccessChange,
  onRemarkChange,
  onManualOverrideChange,
  onQueryGateway,
  onOk,
  onCancel,
}: ExecuteModalProps) {
  return (
    <Modal
      title={target?.retry ? "重试执行退款" : "执行退款"}
      open={!!target}
      okText="确认登记"
      cancelText="取消"
      onOk={onOk}
      onCancel={onCancel}
    >
      <Typography.Paragraph>
        {target?.childName} · ￥{target?.amount}（{target ? KIND_LABEL[target.kind] : ""}）
      </Typography.Paragraph>
      {target?.unknown && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 10 }}
          message="上一笔网关结果未知（微信可能已受理）"
          description="请先「查单」确认微信侧结果：查得未受理才会允许重试（重试会换新的商户退款单号）。直接重试会被服务端拒绝——那是防二次出款。"
          action={
            <Button size="small" loading={queryingId === target.id} onClick={() => onQueryGateway(target.id)}>
              查单
            </Button>
          }
        />
      )}
      {target?.refundChannel === "wechat" && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 10 }}
          message="该单为微信线上支付 → 点「确认登记」后自动原路退回"
          description="退款结果由微信返回（受理后可能先显示「退款执行中」，到账后自动转「已退款」）。下方成功/失败只用于无法原路退回时的兜底登记。"
        />
      )}
      {target?.requiresManualOverride && (
        <>
          <Checkbox
            checked={manualOverride}
            onChange={(e) => onManualOverrideChange(e.target.checked)}
            style={{ marginTop: 8, display: "block" }}
          >
            人工放行（仅超管）：跳过执行前六项复核
          </Checkbox>
          {manualOverride && (
            <Alert
              type="warning"
              showIcon
              style={{ marginTop: 8 }}
              message="提交后还需二次确认"
              description="将跳过未还书/逾期/未结清赔偿/进行中转让等六项复核，操作写入审计。"
            />
          )}
        </>
      )}
      <Radio.Group value={success ? "ok" : "fail"} onChange={(e) => onSuccessChange(e.target.value === "ok")}>
        <Radio value="ok">退款成功</Radio>
        <Radio value="fail">退款失败</Radio>
      </Radio.Group>
      <Input.TextArea
        rows={2}
        value={remark}
        onChange={(e) => onRemarkChange(e.target.value)}
        placeholder={success ? "凭证/备注（可选）" : "失败原因（必填，留痕）"}
        style={{ marginTop: 8 }}
      />
    </Modal>
  );
}
