// 新增书目弹窗的表单字段（2026-12-07 从 BookManage.tsx 抽出：页面越过 800 行红线）
//
// 口径：只选蓝思，AR 由后端下发的对照关系自动带入（`arForLexile`）；920L-1120L 可二选一。
import { Col, Form, Input, InputNumber, Row, Select, type FormInstance, type InputRef } from "antd";
import type { RefObject } from "react";

import type { DifficultyOptions } from "../../api/catalog";
import { GRADE_OPTIONS } from "../../constants/grade";
import type { ArFromLexile } from "./lexileAr";

/** ISBN 录入校验（第一百九十七批）：清洗连字符/空白后必须 10 或 13 位。 */
const ISBN_RULE = {
  validator: (_: unknown, value?: string) => {
    const cleaned = (value ?? "").replace(/[\s-]/g, "");
    if (!cleaned) return Promise.reject(new Error("请扫码或输入 ISBN（必填）"));
    if (!/^\d{9}[\dXx]$|^\d{13}$/.test(cleaned)) {
      return Promise.reject(new Error("ISBN 需为 10 或 13 位（可带连字符）"));
    }
    return Promise.resolve();
  },
};

export function BookCreateFields({
  form,
  difficulty,
  createAr,
  isbnRef,
  titleRef,
}: {
  form: FormInstance;
  difficulty: DifficultyOptions | null;
  createAr: ArFromLexile;
  isbnRef: RefObject<InputRef>;
  titleRef: RefObject<InputRef>;
}) {
  return (
    <Form form={form} layout="vertical">
      <Form.Item
        name="isbn"
        label="ISBN"
        rules={[{ required: true, message: "请扫码或输入 ISBN（必填）" }, ISBN_RULE]}
      >
        <Input ref={isbnRef} placeholder="扫码枪扫书背 ISBN 条码，或手工输入后回车" autoFocus />
      </Form.Item>
      <Form.Item name="title" label="书名" rules={[{ required: true, message: "请输入书名" }]}>
        <Input ref={titleRef} />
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
              { required: true, message: "请输入总词数" },
              // D2：InputNumber min 会静默 clamp，必须用 validator 显式拦截
              {
                validator: (_r, v) =>
                  v === null || v === undefined || v >= 1
                    ? Promise.resolve()
                    : Promise.reject(new Error("总词数至少为 1")),
              },
            ]}
          >
            <InputNumber min={1} style={{ width: "100%" }} />
          </Form.Item>
        </Col>
        <Col xs={24} sm={8}>
          <Form.Item name="lexile" label="蓝思值（可后补；选择后 AR 自动带入）">
            <Select
              allowClear
              showSearch
              placeholder="请选择蓝思档位"
              options={(difficulty?.lexile_bands ?? []).map((b) => ({
                value: b.value,
                label: b.value,
              }))}
            />
          </Form.Item>
        </Col>
        <Col xs={24} sm={8}>
          <Form.Item label="AR 范围（自动）">
            <Input value={createAr.band ?? "待配置"} disabled />
          </Form.Item>
        </Col>
      </Row>
      {createAr.choices.length > 1 && (
        <Form.Item name="ar_override" label="AR 范围（该蓝思档可二选一）">
          <Select
            allowClear
            placeholder={`默认 ${createAr.band}`}
            style={{ width: 220 }}
            options={createAr.choices.map((v) => ({ value: v, label: v }))}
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
            <Select options={GRADE_OPTIONS} allowClear placeholder="请选择适读阶段" />
          </Form.Item>
        </Col>
        <Col xs={24} sm={8}>
          <Form.Item name="copy_count" label="入库副本数" initialValue={1}>
            <InputNumber min={1} max={99} style={{ width: "100%" }} />
          </Form.Item>
        </Col>
      </Row>
      <Form.Item name="description" label="简介">
        <Input.TextArea rows={2} />
      </Form.Item>
    </Form>
  );
}
