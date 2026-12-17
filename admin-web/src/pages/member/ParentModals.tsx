// 家长两张表单（第两百一十一批：从 MemberManage.tsx 抽出）
//
// 新建家长成功后不再就地打开"为孩子建档"：由父页收下 `onCreated(parent)`，
// 把该家长作为预选项打开建档弹窗（原行为：新建完立刻接着建档）。
import { App as AntdApp, Form, Input, Modal } from "antd";

import {
  apiCreateParent,
  apiListParentChildren,
  apiUpdateParent,
  type Parent,
  type ParentRow,
} from "../../api/members";
import { useDiscardGuard } from "./useDiscardGuard";
import { useEffect } from "react";

/** 批 290C（P1-05 / S647）：新建/同号复活家长后刷新列表；若自动恢复了孩子则提示并跳过建档弹窗。 */
export async function afterParentCreated(
  created: Parent,
  hooks: { message: { success: (text: string) => void }; reload: () => void; openChild: () => void },
) {
  hooks.reload();
  try {
    const kids = await apiListParentChildren(created.id);
    if (kids.length > 0) {
      hooks.message.success(
        `家长 ${created.name} 已同号复活，并恢复 ${kids.length} 个孩子档案（${kids
          .map((k) => k.name)
          .join("、")}）`,
      );
      return;
    }
  } catch {
    // 查询失败不阻断后续手动建档流程
  }
  hooks.openChild();
}

export function ParentCreateModal({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  /** 创建成功：父页负责预选该家长并打开"为孩子建档" */
  onCreated: (parent: Parent) => void;
}) {
  const { message } = AntdApp.useApp();
  const [form] = Form.useForm();
  const guard = useDiscardGuard();

  useEffect(() => {
    if (open) form.resetFields();
  }, [open, form]);

  return (
    <Modal
      title="新建家长账号"
      open={open}
      okText="创建"
      cancelText="取消"
      destroyOnHidden
      onOk={async () => {
        const v = await form.validateFields();
        try {
          const created = await apiCreateParent(v);
          message.success(`家长 ${created.name}（${created.phone}）创建成功`);
          onCreated(created);
        } catch (e) {
          message.error(e instanceof Error ? e.message : "创建失败");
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
        <Form.Item name="name" label="家长姓名" rules={[{ required: true }]}>
          <Input placeholder="如：张女士" />
        </Form.Item>
        <Form.Item
          name="phone"
          label="手机号"
          rules={[{ required: true }, { pattern: /^\d{11}$/, message: "请输入 11 位手机号" }]}
        >
          <Input placeholder="用于登录与联系" maxLength={11} />
        </Form.Item>
        <Form.Item name="remark" label="备注">
          <Input.TextArea rows={2} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export function ParentEditModal({
  parent,
  onClose,
  onSaved,
}: {
  /** 非空即打开（编辑哪个家长） */
  parent: ParentRow | null;
  onClose: () => void;
  /** 保存成功：父页刷新家长列表 */
  onSaved: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [form] = Form.useForm();
  const guard = useDiscardGuard();
  const editing = parent !== null;

  useEffect(() => {
    if (!parent) return;
    form.setFieldsValue({ name: parent.name, phone: parent.phone, remark: parent.remark || "" });
  }, [parent, form]);

  return (
    <Modal
      title={`编辑家长 — ${parent?.name ?? ""}`}
      open={editing}
      okText="保存"
      cancelText="取消"
      destroyOnHidden
      onOk={async () => {
        if (!parent) return;
        try {
          const v = await form.validateFields();
          await apiUpdateParent(parent.id, {
            name: v.name || undefined,
            phone: v.phone || undefined,
            remark: v.remark ?? undefined,
          });
          message.success(
            v.phone && v.phone !== parent.phone ? "已保存（手机号即登录账号，家长需用新号登录）" : "已保存",
          );
          onSaved();
          onClose();
        } catch (e) {
          if ((e as Error).message) message.error((e as Error).message);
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
        <Form.Item name="name" label="家长姓名" rules={[{ required: true }]}>
          <Input maxLength={64} />
        </Form.Item>
        <Form.Item
          name="phone"
          label="手机号（登录标识）"
          rules={[
            { required: true, message: "手机号必填（登录账号）" },
            { pattern: /^\d{11}$/, message: "请输入 11 位手机号" },
          ]}
          extra="手机号即小程序登录账号，修改后家长需用新号登录"
        >
          <Input maxLength={11} />
        </Form.Item>
        <Form.Item name="remark" label="备注">
          <Input.TextArea rows={2} maxLength={200} />
        </Form.Item>
      </Form>
    </Modal>
  );
}
