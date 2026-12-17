// 新书入库弹窗（批 290B 从 BookManage.tsx 抽出：守 800 行红线 + 取消必重置表单）
import { Modal, type FormInstance, type InputRef } from "antd";
import type { RefObject } from "react";

import type { DifficultyOptions } from "../../api/catalog";
import { BookCreateFields } from "./BookCreateFields";
import type { ArFromLexile } from "./lexileAr";

export function BookCreateModal({
  open,
  form,
  difficulty,
  createAr,
  isbnRef,
  titleRef,
  onOk,
  onClose,
}: {
  open: boolean;
  form: FormInstance;
  difficulty: DifficultyOptions | null;
  createAr: ArFromLexile;
  isbnRef: RefObject<InputRef>;
  titleRef: RefObject<InputRef>;
  onOk: () => Promise<void>;
  onClose: () => void;
}) {
  const handleCancel = () => {
    if (form.isFieldsTouched()) {
      Modal.confirm({
        title: "有未保存的修改",
        content: "确定放弃当前编辑内容？",
        okText: "放弃修改",
        okButtonProps: { danger: true },
        cancelText: "继续编辑",
        onOk: () => {
          onClose();
          form.resetFields();
        },
      });
      return;
    }
    // 批 290B（P1-09 / S695）：setFieldsValue 不置 touched；未改任何字段直接取消
    // 也必须 resetFields，否则扫码预填的 ISBN 会残留到下一次手动入库。
    onClose();
    form.resetFields();
  };

  return (
    <Modal
      title="新书入库"
      open={open}
      afterOpenChange={(isOpen) => {
        // 第一百九十七批：打开即聚焦 ISBN，扫码枪直接扫；带着 ISBN 进来（扫码入库转新书）
        // 则把焦点交给书名，避免再扫一次把 ISBN 覆盖掉。
        if (!isOpen) return;
        const hasIsbn = Boolean(form.getFieldValue("isbn"));
        setTimeout(() => {
          if (hasIsbn) titleRef.current?.focus();
          else isbnRef.current?.focus();
        }, 60);
      }}
      onOk={onOk}
      onCancel={handleCancel}
      okText="入库"
      cancelText="取消"
      destroyOnHidden
    >
      <BookCreateFields
        form={form}
        difficulty={difficulty}
        createAr={createAr}
        isbnRef={isbnRef}
        titleRef={titleRef}
      />
    </Modal>
  );
}
