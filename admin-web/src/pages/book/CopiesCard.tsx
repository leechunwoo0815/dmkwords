// 实体副本卡片（第两百一十四批：从 BookDetail.tsx 抽出）
//
// 三个写路径都收在这里：增加副本、状态变更（必填留痕原因）、报损·遗失登记
// （P1-10：不动在借记录，只标状态 + 生成赔偿待办）。
//
// A2-ok: 副本列表取数与失败态在父页 `BookDetail.tsx`（`copiesError` 经 props 传入并渲染提示条+重试）；
// 本文件里的 api 调用都是写操作（加副本/改状态/报损），不产生列表假空。
import { App as AntdApp, Button, Card, Input, InputNumber, Modal, Radio, Select, Space, Table, Tag, Typography } from "antd";
import { PlusOutlined } from "@ant-design/icons";
import { useState } from "react";

import { apiAddCopies, apiReportCopyDamage, apiUpdateCopyStatus, apiVoidCopy, type BookCopy } from "../../api/catalog";
import PaintEmpty from "../../components/PaintEmpty";
import { PaintHScrollbar } from "../../components/PaintHScrollbar";
import { COPY_STATUS_COLOR, COPY_STATUS_LABEL, COPY_STATUS_TRANSITIONS } from "./meta";

export function CopiesCard({
  bookId,
  copies,
  error,
  reload,
}: {
  bookId: number;
  copies: BookCopy[];
  error: string;
  reload: () => void;
}) {
  const { message } = AntdApp.useApp();
  // P2-1：留痕原因/增加副本改正经 Modal（替代 window.prompt）
  const [addOpen, setAddOpen] = useState(false);
  const [addCount, setAddCount] = useState<number>(1);
  const [pendingCopy, setPendingCopy] = useState<{ copyId: number; newStatus: string; label: string } | null>(null);
  const [copyReason, setCopyReason] = useState("");
  // P1-10（2026-10-17，第四轮大审查）：报损·遗失入口（后端早有端点，管理端此前没有按钮）
  const [damageCopy, setDamageCopy] = useState<{ copyId: number; copyCode: string } | null>(null);
  const [damageKind, setDamageKind] = useState<"damage" | "lost">("damage");
  const [damageReason, setDamageReason] = useState("");
  // X-24（批 289）：作废副本（软删、不可恢复；原因必填进审计）
  const [voidCopy, setVoidCopy] = useState<{ copyId: number; copyCode: string } | null>(null);
  const [voidReason, setVoidReason] = useState("");

  return (
    <Card
      title="实体副本"
      size="small"
      style={{ marginBottom: 16 }}
      extra={
        <Button size="small" icon={<PlusOutlined />} onClick={() => setAddOpen(true)}>
          增加副本
        </Button>
      }
    >
      {error && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {error} · 副本列表未加载（不是"这本书没有副本"，请勿据此重复加副本）——请重试
          <Typography.Link onClick={reload} style={{ marginLeft: 8 }}>
            重试
          </Typography.Link>
        </Typography.Text>
      )}
      <Table<BookCopy>
        locale={{ emptyText: error ? null : <PaintEmpty character="bookworm" /> }}
        rowKey="id"
        dataSource={copies}
        size="small"
        pagination={false}
        columns={[
          { title: "副本码", dataIndex: "copy_code", width: 160, render: (v) => <Typography.Text code>{v}</Typography.Text> },
          {
            title: "状态",
            dataIndex: "status",
            width: 110,
            render: (s: string) => <Tag color={COPY_STATUS_COLOR[s]}>{COPY_STATUS_LABEL[s] ?? s}</Tag>,
          },
          {
            title: "操作",
            key: "op",
            width: 330,
            fixed: "right" as const,
            render: (_, r) => (
              <Space size={6}>
                <Select
                  size="small"
                  style={{ width: 120 }}
                  value={r.status}
                  disabled={COPY_STATUS_TRANSITIONS[r.status]?.length === 0}
                  onChange={(v) => {
                    const label = COPY_STATUS_TRANSITIONS[r.status]?.find((o) => o.value === v)?.label ?? v;
                    setPendingCopy({ copyId: r.id, newStatus: v, label });
                    setCopyReason("");
                  }}
                  options={[
                    // 复核修复：当前状态必须作为禁用首选项，否则 Select 找不到匹配项会显示英文原始值
                    { value: r.status, label: COPY_STATUS_LABEL[r.status] ?? r.status, disabled: true },
                    ...(COPY_STATUS_TRANSITIONS[r.status] ?? []),
                  ]}
                />
                {/* P1-10：书在家长手上损坏/丢失时走这条登记链——不动在借记录，标状态 + 生成赔偿待办 */}
                <Button
                  size="small"
                  danger
                  disabled={r.status === "lost" || r.status === "maintenance"}
                  onClick={() => {
                    setDamageCopy({ copyId: r.id, copyCode: r.copy_code });
                    setDamageKind("damage");
                    setDamageReason("");
                  }}
                >
                  报损·遗失
                </Button>
                <Button
                  size="small"
                  type="link"
                  danger
                  disabled={r.status === "borrowed" || r.status === "reserved"}
                  onClick={() => {
                    setVoidCopy({ copyId: r.id, copyCode: r.copy_code });
                    setVoidReason("");
                  }}
                >
                  作废
                </Button>
              </Space>
            ),
          },
        ]}
        scroll={{ x: "max-content" }}
      />
      <PaintHScrollbar auto />

      <Modal
        title="增加副本"
        open={addOpen}
        onOk={async () => {
          try {
            await apiAddCopies(bookId, addCount);
            message.success(`已增加 ${addCount} 本副本`);
            setAddOpen(false);
            setAddCount(1);
            reload();
          } catch (e) {
            message.error(e instanceof Error ? e.message : "增加副本失败");
          }
        }}
        onCancel={() => {
          setAddOpen(false);
          setAddCount(1);
        }}
        okText="确认增加"
        cancelText="取消"
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <Typography.Text type="secondary">副本码按书目编号自动生成，增加后可在下方副本表查看。</Typography.Text>
          <div>
            <Typography.Text>数量（1-99）：</Typography.Text>
            <InputNumber
              min={1}
              max={99}
              value={addCount}
              onChange={(v) => setAddCount(v ?? 1)}
              style={{ width: 100, marginLeft: 8 }}
            />
          </div>
        </Space>
      </Modal>

      <Modal
        title={pendingCopy ? `副本状态变更：${pendingCopy.label}` : "操作原因（留痕）"}
        open={pendingCopy !== null}
        onOk={async () => {
          if (!pendingCopy) return;
          try {
            await apiUpdateCopyStatus(pendingCopy.copyId, { status: pendingCopy.newStatus, reason: copyReason.trim() });
            message.success("副本状态已更新");
            setPendingCopy(null);
            reload();
          } catch (e) {
            message.error(e instanceof Error ? e.message : "操作失败");
          }
        }}
        onCancel={() => setPendingCopy(null)}
        okText="确认变更"
        cancelText="取消"
        okButtonProps={{ disabled: !copyReason.trim() }}
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <Typography.Text type="secondary">操作原因将写入审计日志（必填，≤200 字）</Typography.Text>
          <Input.TextArea
            rows={3}
            maxLength={200}
            showCount
            value={copyReason}
            placeholder="如：预约超时释放 / 修复破损 / 找回遗失副本"
            onChange={(e) => setCopyReason(e.target.value)}
          />
        </Space>
      </Modal>

      {/* P1-10（2026-10-17）：报损·遗失登记（不动在借记录；生成赔偿待办） */}
      <Modal
        title={damageCopy ? `报损·遗失：${damageCopy.copyCode}` : "报损·遗失"}
        open={damageCopy !== null}
        onOk={async () => {
          if (!damageCopy) return;
          try {
            await apiReportCopyDamage(damageCopy.copyId, { kind: damageKind, reason: damageReason.trim() });
            message.success("已登记，赔偿待办已生成（管理待办「报损赔偿」）");
            setDamageCopy(null);
            reload();
          } catch (e) {
            message.error(e instanceof Error ? e.message : "操作失败");
          }
        }}
        onCancel={() => setDamageCopy(null)}
        okText="确认登记"
        cancelText="取消"
        okButtonProps={{ disabled: !damageReason.trim(), danger: true }}
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <Typography.Text type="secondary">
            书在家长手上损坏或丢失时用这条登记：<b>不动在借记录</b>，只把副本标成维护中/遗失，并生成一条「报损·遗失·待赔偿」待办（押金扣除或记待结清）。
          </Typography.Text>
          <Radio.Group value={damageKind} onChange={(e) => setDamageKind(e.target.value)}>
            <Radio.Button value="damage">损坏（转维护）</Radio.Button>
            <Radio.Button value="lost">遗失</Radio.Button>
          </Radio.Group>
          <Typography.Text type="secondary">登记原因（必填，写入审计，会带进赔偿待办）</Typography.Text>
          <Input.TextArea
            rows={3}
            maxLength={200}
            showCount
            value={damageReason}
            placeholder="如：还书时发现内页撕破 / 家长告知遗失"
            onChange={(e) => setDamageReason(e.target.value)}
          />
        </Space>
      </Modal>

      {/* X-24（批 289）：作废副本（软删；有未结清借阅/进行中预约时后端拒绝） */}
      <Modal
        title={voidCopy ? `作废副本：${voidCopy.copyCode}` : "作废副本"}
        open={voidCopy !== null}
        onOk={async () => {
          if (!voidCopy) return;
          try {
            await apiVoidCopy(voidCopy.copyId, { reason: voidReason.trim() });
            message.success("副本已作废（历史借阅记录保留）");
            setVoidCopy(null);
            reload();
          } catch (e) {
            message.error(e instanceof Error ? e.message : "作废失败");
          }
        }}
        onCancel={() => setVoidCopy(null)}
        okText="确认作废"
        cancelText="取消"
        okButtonProps={{ disabled: voidReason.trim().length < 2, danger: true }}
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <Typography.Text type="warning">
            作废后该副本从在册列表移除且<b>不可恢复</b>；历史借阅记录与押金赔偿证据保留。
            有未结清借阅（含报损后仍未还）或进行中预约时后端会拒绝。
          </Typography.Text>
          <Typography.Text type="secondary">作废原因（必填，至少 2 个字，写入审计）</Typography.Text>
          <Input.TextArea
            rows={3}
            maxLength={200}
            showCount
            value={voidReason}
            placeholder="如：条码破损无法借阅 / 已遗失且赔偿结清"
            onChange={(e) => setVoidReason(e.target.value)}
          />
        </Space>
      </Modal>
    </Card>
  );
}
