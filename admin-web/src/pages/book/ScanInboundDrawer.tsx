// 连续扫码入库抽屉（批 289 从 BookManage.tsx 抽出：新增扫码确认逻辑 + 守 800 行红线）
import { Divider, Drawer, Space, Typography } from "antd";

import ScanInput from "../../components/ScanInput";

export function ScanInboundDrawer({
  open,
  onClose,
  onScan,
  scanCount,
  scanLast,
  scanBusy,
}: {
  open: boolean;
  onClose: () => void;
  onScan: (code: string) => Promise<boolean>;
  scanCount: number;
  scanLast: string;
  scanBusy: boolean;
}) {
  return (
    <Drawer
      title="扫码入库（连续扫描）"
      open={open}
      onClose={onClose}
      width={560}
      destroyOnHidden
    >
      <Typography.Paragraph type="secondary" style={{ marginBottom: 12 }}>
        扫码枪对准书背 ISBN 条码：<b>已在馆</b>的书会先弹确认框，确认后 +1 副本；<b>新书</b>会把 ISBN
        带进入库表单，补书名和总词数即可。
      </Typography.Paragraph>
      <ScanInput
        placeholder="扫码枪扫 ISBN 条码，或手工输入后回车"
        onScan={onScan}
        actionLabel="入库"
        hint="连续扫不用关面板：每成功一本，下方计数 +1"
        disabled={scanBusy}
      />
      <Divider />
      <Space direction="vertical" size={4}>
        <Typography.Text>
          本次入库：<b>{scanCount}</b> 本
        </Typography.Text>
        <Typography.Text type="secondary">最近一本：{scanLast || "—"}</Typography.Text>
      </Space>
    </Drawer>
  );
}
