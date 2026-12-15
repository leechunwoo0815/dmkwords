// 编辑书目信息弹窗（第两百一十四批：从 BookDetail.tsx 抽出）
//
// 提交前清洗 ISBN（P2-8：去空格/连字符；空串 → null 让后端转内部编号）。
import { App as AntdApp, Col, Form, Input, InputNumber, Modal, Row, Select } from "antd";
import { useEffect } from "react";

import { apiUpdateBook, type Book } from "../../api/catalog";
import { GRADE_OPTIONS } from "../../constants/grade";
import { useDifficultyOptions } from "../../hooks/useDifficultyOptions";
import { arForLexile } from "./lexileAr";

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
  // N3：档位选项来自后端（AR 8 / 蓝思 13 / 主题 8 / 阶段 6），前端不抄常量
  const { options: difficulty } = useDifficultyOptions();
  // 2026-12-07：AR 不再手选——由蓝思自动带入（对照关系后端下发）
  const lexileValue = Form.useWatch("lexile", form) as string | undefined;
  const arOverride = Form.useWatch("ar_override", form) as string | undefined;
  const derivedAr = arForLexile(difficulty, lexileValue, arOverride);
  // 旧书（只有单值 ar_level / 有区间没蓝思）没有可派生的蓝思档：显示它**现有的** AR，
  // 而不是“待配置”——保存时 arPatch 为空会保留原值，展示必须与保存行为一致。
  // 只有“用户主动清空了原本有的蓝思”才真的会把 AR 一并清掉，那时才显示待配置。
  const clearedLexile = !lexileValue && !!book?.lexile;
  const existingAr = book
    ? book.ar_min != null && book.ar_max != null
      ? book.ar_min === book.ar_max
        ? `${book.ar_min}`
        : `${book.ar_min}-${book.ar_max}`
      : book.ar_level || null
    : null;
  const arText = derivedAr.band ?? (clearedLexile ? null : existingAr) ?? "待配置";

  useEffect(() => {
    if (!open || !book) return;
    form.setFieldsValue({
      isbn: book.isbn ?? "",
      title: book.title,
      author: book.author,
      word_count: book.word_count,
      ar_override: undefined,
      lexile: book.lexile ?? undefined,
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
          const { ar_override, lexile, ...rest } = values;
          const ar = arForLexile(difficulty, lexile, ar_override);
          // 2026-12-07：蓝思是唯一入口，AR 由它派生。
          // · 选了蓝思 → 写派生 AR；
          // · 没选蓝思且这本书原本就没有蓝思（存量只有 AR）→ **不发 AR 字段**，保持原值；
          // · 原本有蓝思、这次清空 → AR 一起清（两列都回"待配置"）。
          // 只有"用户主动清空了一个原本有效的蓝思"才清 AR；蓝思原文无法识别（历史脏值）
          // 且未改动时保持 AR 不动——否则编辑一次就把老数据的 AR 抹掉。
          const arPatch = ar.band
            ? { ar_min: ar.min, ar_max: ar.max }
            : !lexile && book.lexile
              ? { ar_min: null, ar_max: null }
              : {};
          await apiUpdateBook(book.id, {
            ...rest,
            ...arPatch,
            lexile: lexile ?? null,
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
        <Row gutter={16}>
          <Col xs={24} sm={8}>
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
              <InputNumber min={1} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col xs={24} sm={8}>
            <Form.Item name="lexile" label="蓝思值（选择后 AR 自动带入）">
              <Select
                allowClear
                showSearch
                placeholder="请选择蓝思档位"
                options={(difficulty?.lexile_bands ?? []).map((b) => ({ value: b.value, label: b.value }))}
              />
            </Form.Item>
          </Col>
          <Col xs={24} sm={8}>
            <Form.Item label="AR 范围（自动）">
              <Input value={arText} disabled />
            </Form.Item>
          </Col>
        </Row>
        {derivedAr.choices.length > 1 && (
          <Form.Item name="ar_override" label="AR 范围（该蓝思档可二选一）">
            <Select
              allowClear
              placeholder={`默认 ${derivedAr.band}`}
              style={{ width: 220 }}
              options={derivedAr.choices.map((v) => ({ value: v, label: v }))}
            />
          </Form.Item>
        )}
        <Row gutter={16}>
          <Col xs={24} sm={8}>
            <Form.Item name="topic" label="主题">
              <Select
                allowClear
                placeholder="请选择主题"
                options={(difficulty?.topics ?? []).map((v) => ({ value: v, label: v }))}
              />
            </Form.Item>
          </Col>
          <Col xs={24} sm={8}>
            <Form.Item name="grade" label="适读阶段">
              <Select options={GRADE_OPTIONS} allowClear placeholder="请选择" />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="description" label="简介">
          <Input.TextArea rows={2} />
        </Form.Item>
      </Form>
    </Modal>
  );
}
