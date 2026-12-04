// 编辑书目信息弹窗（第两百一十四批：从 BookDetail.tsx 抽出）
//
// 提交前清洗 ISBN（P2-8：去空格/连字符；空串 → null 让后端转内部编号）。
import { App as AntdApp, Form, Input, InputNumber, Modal, Select, Space } from "antd";
import { useEffect } from "react";

import { apiUpdateBook, type Book } from "../../api/catalog";
import { AR_LEVEL_RULE } from "../../constants/book";
import { GRADE_OPTIONS } from "../../constants/grade";

export function BookEditModal({
  book,
  open,
  onClose,
  onSaved,
}: {
  book: Book | null;
  open: boolean;
  onClose: () => void;
  /** 保存成功：父页刷新详情（missing 等派生字段随后端重算） */
  onSaved: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [form] = Form.useForm();

  useEffect(() => {
    if (!open || !book) return;
    form.setFieldsValue({
      isbn: book.isbn ?? "",
      title: book.title,
      author: book.author,
      word_count: book.word_count,
      ar_level: book.ar_level,
      topic: book.topic,
      grade: book.grade,
      description: book.description ?? "",
    });
  }, [open, book, form]);

  const confirmDiscardIfDirty = (dirty: boolean, onDiscard: () => void) => {
    if (!dirty) {
      onDiscard();
      return;
    }
    Modal.confirm({
      title: "有未保存的修改",
      content: "确定放弃当前编辑内容？",
      okText: "放弃修改",
      okButtonProps: { danger: true },
      cancelText: "继续编辑",
      onOk: onDiscard,
    });
  };

  return (
    <Modal
      title="编辑书目信息"
      open={open}
      onOk={async () => {
        if (!book) return;
        const values = await form.validateFields();
        try {
          await apiUpdateBook(book.id, {
            ...values,
            // B-27（2026-12-04）：清空时提交空串而不是 null——null 会被后端当作“未提供”，
            // 既不报错也不清空（旧 bug 是直接把 ISBN 置空）。空串会被守卫明确 422。
            isbn: (values.isbn || "").replace(/[\s\-]/g, ""),
          });
          message.success("已保存");
          onClose();
          onSaved();
        } catch (e) {
          message.error(e instanceof Error ? e.message : "保存失败");
        }
      }}
      onCancel={() => confirmDiscardIfDirty(form.isFieldsTouched(), onClose)}
      okText="保存"
      cancelText="取消"
      destroyOnHidden
    >
      <Form form={form} layout="vertical">
        <Form.Item
          name="isbn"
          label="ISBN（必填，不可清空；改号请直接填新 ISBN）"
          rules={[{ required: true, message: "ISBN 必填，不能清空" }]}
        >
          <Input placeholder="如 9780545582889" />
        </Form.Item>
        <Form.Item name="title" label="书名" rules={[{ required: true }]}>
          <Input />
        </Form.Item>
        <Form.Item name="author" label="作者">
          <Input />
        </Form.Item>
        <Space size="large">
          <Form.Item
            name="word_count"
            label="总词数"
            rules={[
              { required: true },
              // D2：显式拦截静默 clamp
              {
                validator: (_r, v) =>
                  v === null || v === undefined || v >= 1 ? Promise.resolve() : Promise.reject(new Error("总词数至少为 1")),
              },
            ]}
          >
            <InputNumber min={1} style={{ width: 140 }} />
          </Form.Item>
          <Form.Item name="ar_level" label="AR 值" rules={[AR_LEVEL_RULE]}>
            <Input style={{ width: 140 }} />
          </Form.Item>
        </Space>
        <Space size="large">
          <Form.Item name="topic" label="主题">
            <Input style={{ width: 140 }} />
          </Form.Item>
          <Form.Item name="grade" label="适读阶段">
            <Select options={GRADE_OPTIONS} allowClear placeholder="请选择" style={{ width: 160 }} />
          </Form.Item>
        </Space>
        <Form.Item name="description" label="简介">
          <Input.TextArea rows={2} />
        </Form.Item>
      </Form>
    </Modal>
  );
}
