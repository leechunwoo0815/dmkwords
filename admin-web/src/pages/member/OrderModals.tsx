// 订单三件套（第两百一十一批：从 MemberManage.tsx 抽出）
//
//  · OrderCreateModal    创建订单（年费/观察期/活动费/押金/自定义，金额一律读配置）
//  · ConfirmPaymentModal 确认收款（先可选上传凭证，再确认；成功后父页刷新四路数据 + 下一步弹窗）
//  · OrderTimelineModal  订单只读流水（S2：已退款/已取消订单的唯一明细入口）
import {
  App as AntdApp,
  Button,
  Descriptions,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Tag,
  Timeline,
  Typography,
  Upload,
} from "antd";
import type { UploadFile } from "antd";
import { useEffect, useState } from "react";

import { apiListActivities } from "../../api/activities";
import {
  apiConfirmPayment,
  apiCreateOrder,
  apiOrderTimeline,
  apiUploadVoucher,
  type Order,
  type OrderTimeline,
} from "../../api/members";
import { cfgNum, money, type ConfigMap } from "../../hooks/useConfigs";
import { PAY_METHOD_OPTIONS } from "../../constants/pay";
import type { Child } from "../../api/members";
import { ORDER_STATUS_LABEL, ORDER_TYPE_LABEL } from "./memberMeta";
import { useDiscardGuard } from "./useDiscardGuard";
import type { OpenImage } from "./ChildModals";

/** 确认收款弹窗的目标：列表里的订单，或刚建的押金单（只有 id/类型/金额/署名） */
export type ConfirmTarget = Pick<Order, "id" | "order_type" | "amount" | "child_name" | "parent_name">;

export function OrderCreateModal({
  open,
  child,
  configs,
  onClose,
  onCreated,
}: {
  open: boolean;
  /** 为哪个孩子建单（预填孩子与默认订单类型） */
  child: Child | null;
  configs: ConfigMap;
  onClose: () => void;
  /** 建单成功：父页切到订单 tab 并刷新 */
  onCreated: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [form] = Form.useForm();
  const guard = useDiscardGuard();
  // R3/FEAT-080：活动单下拉数据源（创建订单弹窗打开时拉一次）
  const [activityOptions, setActivityOptions] = useState<{ value: number; label: string }[]>([]);
  // 批 281（P1-1）：建单请求在途标志——双击会造出两笔 pending，确认两次就是重复收款
  const [submitting, setSubmitting] = useState(false);

  const formalFee = cfgNum(configs, "formal_fee", 6000);
  const siblingFee = Math.round((formalFee * cfgNum(configs, "second_child_discount_percent", 90)) / 100);

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    if (child) {
      form.setFieldsValue({
        child_id: child.id,
        order_type: child.member_status === "none" ? "observation_fee" : "formal_fee",
      });
    }
    apiListActivities()
      .then((acts) =>
        setActivityOptions(
          acts.items
            .filter((a) => a.status === "published")
            .map((a) => ({ value: a.id, label: `${a.title}（￥${a.fee}）` })),
        ),
      )
      // A1-ok: 活动下拉候选兜底——空选项只是本次无可选活动，主数据（订单行）不受影响
      .catch(() => setActivityOptions([]));
  }, [open, child, form]);

  return (
    <Modal
      title="创建订单"
      open={open}
      okText="创建"
      cancelText="取消"
      destroyOnHidden
      confirmLoading={submitting}
      onOk={async () => {
        if (submitting) return;
        const v = await form.validateFields();
        setSubmitting(true);
        try {
          const order = await apiCreateOrder({
            child_id: v.child_id,
            order_type: v.order_type,
            // 批 290C（P2-12 / S645）：自定义单的「类型说明」与底部「备注」不再共用 remark 字段
            remark:
              v.order_type === "custom"
                ? [v.custom_remark, v.remark ? `备注：${v.remark}` : ""].filter(Boolean).join("；")
                : (v.remark ?? ""),
            ...(v.order_type === "activity_fee" ? { activity_id: v.activity_id } : {}),
            ...(v.order_type === "custom" ? { amount: v.custom_amount } : {}),
          });
          message.success(`订单已创建（金额 ￥${Number(order.amount).toLocaleString()}），请到「订单」页确认收款`);
          onClose();
          onCreated();
        } catch (e) {
          message.error(e instanceof Error ? e.message : "创建失败");
        } finally {
          setSubmitting(false);
        }
      }}
      onCancel={() =>
        guard(form.isFieldsTouched(), () => {
          onClose();
          form.resetFields();
        })
      }
    >
      <Form form={form} layout="vertical">
        <Form.Item name="child_id" hidden rules={[{ required: true, message: "请选择孩子" }]} />
        <Form.Item label="孩子">
          <Typography.Text strong>
            {child ? `${child.name}（${child.parent_phone}）` : "—"}
          </Typography.Text>
        </Form.Item>
        <Form.Item
          name="order_type"
          label="订单类型"
          rules={[{ required: true }]}
          extra="年费金额自动判定二孩折扣；观察期/活动费不打折"
        >
          <Select
            options={[
              // E-20260912-10：金额一律读后端配置（禁硬编码），调价后文案自动跟随
              {
                value: "observation_fee",
                label: `观察期会员费（${money(cfgNum(configs, "observation_fee", 500))} 元/月）`,
              },
              {
                value: "formal_fee",
                label: `正式年费（${money(formalFee)} 元，二孩 ${money(siblingFee)}，省 ${money(
                  formalFee - siblingFee,
                )}）`,
              },
              {
                value: "first_activity_fee",
                label: `首场亲子活动（${cfgNum(configs, "first_activity_fee", 99)} 元，每账号一次）`,
              },
              {
                value: "deposit",
                label: `押金（${money(cfgNum(configs, "deposit_amount", 1200))} 元，标准配置）`,
              },
              { value: "activity_fee", label: "活动费（选活动带出金额）" },
              { value: "custom", label: "自定义（自输说明与金额）" },
            ]}
          />
        </Form.Item>
        <Form.Item noStyle shouldUpdate={(a, b) => a.order_type !== b.order_type}>
          {({ getFieldValue }) =>
            getFieldValue("order_type") === "activity_fee" ? (
              <Form.Item name="activity_id" label="选择活动" rules={[{ required: true, message: "请选择活动" }]}>
                <Select placeholder="选择活动（金额带出）" showSearch optionFilterProp="label" options={activityOptions} />
              </Form.Item>
            ) : getFieldValue("order_type") === "custom" ? (
              <>
                <Form.Item
                  name="custom_amount"
                  label="金额（元）"
                  rules={[
                    { required: true, message: "请输入金额" },
                    { pattern: /^\d+(\.\d{1,2})?$/, message: "最多两位小数" },
                  ]}
                >
                  <InputNumber style={{ width: "100%" }} min={0.01} max={99999} step={0.01} />
                </Form.Item>
                <Form.Item
                  name="custom_remark"
                  label="类型说明（必填）"
                  rules={[{ required: true, message: "自定义单必须填写类型说明" }]}
                >
                  <Input placeholder="如：春季材料费" maxLength={100} />
                </Form.Item>
              </>
            ) : getFieldValue("order_type") === "deposit" ? (
              <Typography.Text type="secondary">
                押金金额按标准配置（{money(cfgNum(configs, "deposit_amount", 1200))} 元），确认收款后自动激活押金账户。
              </Typography.Text>
            ) : null
          }
        </Form.Item>
        <Form.Item name="remark" label="备注">
          <Input.TextArea rows={2} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export function ConfirmPaymentModal({
  order,
  openImage,
  onClose,
  onConfirmed,
}: {
  order: ConfirmTarget | null;
  openImage: OpenImage;
  onClose: () => void;
  /** 收款成功：父页刷新订单/孩子/徽标/待确认计数，并打开「下一步」 */
  onConfirmed: (paid: Order) => void;
}) {
  const { message } = AntdApp.useApp();
  const [form] = Form.useForm();
  const guard = useDiscardGuard();
  // WM3-B2 凭证：确认收款弹窗单图；查看凭证 / 选图前本地预览统一走全屏干净预览
  const [voucherFile, setVoucherFile] = useState<UploadFile[]>([]);
  // 批 281（P1-1）：收款请求在途标志——双击会让第二次确认在上一笔提交后才发出
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (order) {
      form.resetFields();
      setVoucherFile([]);
    }
  }, [order, form]);

  return (
    <Modal
      title={`确认收款：${order ? (ORDER_TYPE_LABEL[order.order_type] ?? order.order_type) : ""}`}
      open={order !== null}
      okText="确认收款"
      cancelText="取消"
      destroyOnHidden
      confirmLoading={submitting}
      onOk={async () => {
        if (!order || submitting) return;
        const v = await form.validateFields();
        setSubmitting(true);
        try {
          // WM3-B2 两步式：选了凭证图先上传（可选传），再确认收款
          const vf = voucherFile[0];
          if (vf?.originFileObj) {
            const fd = new FormData();
            fd.append("file", vf.originFileObj);
            await apiUploadVoucher(order.id, fd);
          }
          const paid = await apiConfirmPayment(order.id, { pay_method: v.pay_method, remark: v.remark ?? "" });
          // S2（#2）：toast 按 order_type 分文案——"会员权益已开通"仅适用会员费单
          const CONFIRM_TOAST: Record<string, string> = {
            observation_fee: "收款确认成功，观察期会员权益已开通",
            formal_fee: "收款确认成功，年费会员权益已开通",
            first_activity_fee: "收款确认成功，首场活动费已确认",
            deposit: "收款确认成功，押金已入账",
            deposit_supplement: "收款确认成功，押金补缴已入账",
            activity_fee: "收款确认成功，活动费已确认",
            custom: "收款确认成功，款项已确认",
          };
          message.success(CONFIRM_TOAST[order.order_type] ?? "收款确认成功");
          setVoucherFile([]);
          onClose();
          onConfirmed(paid); // 第一百九十六批：按订单类型 + 押金状态给下一步
        } catch (e) {
          message.error(e instanceof Error ? e.message : "确认失败");
        } finally {
          setSubmitting(false);
        }
      }}
      onCancel={() =>
        guard(form.isFieldsTouched(), () => {
          onClose();
          setVoucherFile([]);
          form.resetFields();
        })
      }
    >
      {order && (
        <Typography.Paragraph>
          金额：
          <Typography.Text strong style={{ fontSize: 18 }}>
            ￥{Number(order.amount).toLocaleString()}
          </Typography.Text>
          <Typography.Text type="secondary" style={{ marginLeft: 12 }}>
            {order.child_name} · {order.parent_name}
          </Typography.Text>
        </Typography.Paragraph>
      )}
      <Form form={form} layout="vertical">
        <Form.Item name="pay_method" label="收款方式" rules={[{ required: true }]}>
          <Select options={PAY_METHOD_OPTIONS} placeholder="选择实际收款方式" />
        </Form.Item>
        <Form.Item name="remark" label="凭证说明（留痕）">
          <Input.TextArea rows={2} placeholder="如：转账截图已存档 / 备注家长姓名" />
        </Form.Item>
        {/* WM3-B2：收款凭证上传（单图，可选传，带预览；统一转 JPG 存储） */}
        <Form.Item label="收款凭证图（可选）" extra="转账/扫码截图存档，已支付订单可回看">
          <Upload
            listType="picture-card"
            fileList={voucherFile}
            beforeUpload={() => false}
            onChange={({ fileList: fl }) => setVoucherFile(fl.slice(0, 1))}
            onPreview={(file) => {
              // 本地 blob 预览（不走后端；不用 antd 默认 window.open 会开空白页）
              if (file.originFileObj) {
                const url = URL.createObjectURL(file.originFileObj);
                openImage(url, () => URL.revokeObjectURL(url));
              }
            }}
            accept=".png,.jpg,.jpeg,.webp"
          >
            {voucherFile.length < 1 ? "+ 凭证图" : null}
          </Upload>
        </Form.Item>
      </Form>
    </Modal>
  );
}

export function OrderTimelineModal({ order, onClose }: { order: Order | null; onClose: () => void }) {
  const [timeline, setTimeline] = useState<OrderTimeline | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const load = async (target: Order) => {
    setTimeline(null);
    setError("");
    setLoading(true);
    try {
      setTimeline(await apiOrderTimeline(target.id));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (order) void load(order);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [order]);

  return (
    <Modal
      open={order !== null}
      title={order ? `订单流水 · ${order.order_no}` : "订单流水"}
      footer={<Button onClick={onClose}>关闭</Button>}
      onCancel={onClose}
      width={720}
      destroyOnClose
    >
      {loading && <Typography.Text>加载中…</Typography.Text>}
      {!loading && error && (
        <Typography.Text type="danger">
          流水加载失败：{error}
          <Typography.Link style={{ marginLeft: 8 }} onClick={() => order && void load(order)}>
            重试
          </Typography.Link>
        </Typography.Text>
      )}
      {!loading && !error && timeline && (
        <>
          <Descriptions size="small" column={2} style={{ marginBottom: 12 }}>
            <Descriptions.Item label="孩子">{timeline.order.child_name || "—"}</Descriptions.Item>
            <Descriptions.Item label="家长">{timeline.order.parent_name || "—"}</Descriptions.Item>
            <Descriptions.Item label="金额">￥{Number(timeline.order.amount).toLocaleString()}</Descriptions.Item>
            <Descriptions.Item label="订单状态">
              {ORDER_STATUS_LABEL[timeline.order.status] ?? timeline.order.status}
              {timeline.order.refund_status ? ` · 退款 ${timeline.order.refund_status}` : ""}
            </Descriptions.Item>
          </Descriptions>
          {timeline.events.length === 0 ? (
            <Typography.Text type="secondary">暂无流水</Typography.Text>
          ) : (
            <Timeline
              items={timeline.events.map((e) => ({
                key: `${e.kind}-${e.ref_id}-${e.at}`,
                color: e.kind === "refund.execute" ? "red" : e.kind.startsWith("refund") ? "orange" : "blue",
                children: (
                  <div>
                    <Typography.Text strong>{e.title}</Typography.Text>
                    {e.status ? <Tag style={{ marginLeft: 6 }}>{e.status}</Tag> : null}
                    <div style={{ fontSize: 12, color: "var(--color-text-secondary)" }}>
                      {e.at} {e.actor ? `· ${e.actor}` : ""} {e.amount ? `· ￥${Number(e.amount).toFixed(2)}` : ""}
                    </div>
                    {e.reason ? <div style={{ fontSize: 12 }}>{e.reason}</div> : null}
                    {e.linked_ref_id ? (
                      <div style={{ fontSize: 12, color: "var(--color-warning)" }}>
                        联动：{e.linked_ref_type} #{e.linked_ref_id}
                      </div>
                    ) : null}
                  </div>
                ),
              }))}
            />
          )}
        </>
      )}
    </Modal>
  );
}
