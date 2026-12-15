// 测验题目卡片（第两百一十四批：从 BookDetail.tsx 抽出）
//
// 题目编辑器（单选/判断、选项增删、正确答案）与"脏数据挽留"都收在本组件：
// 受控 state 的脏判定用**打开时快照对比**（判断题 ["对","错"] 恒非空，touched/非空启发式不可用）。
//
// A2-ok: 题目列表取数与失败态在父页 `BookDetail.tsx`（`questionsError` 经 props 传入并渲染提示条+重试）；
// 本文件里的 api 调用都是写操作（建题/改题/启停/删除），不产生列表假空。
import { App as AntdApp, Button, Card, Form, Input, Modal, Popconfirm, Radio, Select, Space, Table, Tag, Typography } from "antd";
import { PlusOutlined } from "@ant-design/icons";
import { useRef, useState } from "react";

import { apiCreateQuestion, apiDeleteQuestion, apiToggleQuestion, apiUpdateQuestion, type QuizQuestion } from "../../api/catalog";
import PaintEmpty from "../../components/PaintEmpty";
import { PaintHScrollbar } from "../../components/PaintHScrollbar";
import { cfgNum, type ConfigMap } from "../../hooks/useConfigs";

export function QuestionsCard({
  bookId,
  questions,
  error,
  configs,
  reload,
}: {
  bookId: number;
  questions: QuizQuestion[];
  error: string;
  configs: ConfigMap;
  reload: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<QuizQuestion | null>(null);
  const [options, setOptions] = useState<string[]>(["", "", "", ""]);
  const [answerIdx, setAnswerIdx] = useState(0);
  const [form] = Form.useForm();
  // P2-11：题目 Modal 打开时快照（受控 state 的脏判定用对比实现）
  const snapshotRef = useRef("");
  const takeSnapshot = (opts: string[], idx: number) => {
    snapshotRef.current = JSON.stringify({ v: form.getFieldsValue(), o: opts, a: idx });
  };
  const isDirty = () => JSON.stringify({ v: form.getFieldsValue(), o: options, a: answerIdx }) !== snapshotRef.current;
  const confirmDiscardIfDirty = (dirty: boolean, onClose: () => void) => {
    if (!dirty) {
      onClose();
      return;
    }
    Modal.confirm({
      title: "有未保存的修改",
      content: "确定放弃当前编辑内容？",
      okText: "放弃修改",
      okButtonProps: { danger: true },
      cancelText: "继续编辑",
      onOk: onClose,
    });
  };

  const openEditor = (q: QuizQuestion) => {
    form.setFieldsValue({
      question_type: q.question_type,
      question_text: q.question_text,
      bool_answer: q.answer,
    });
    setEditing(q);
    const opts =
      q.question_type === "boolean" ? ["对", "错"] : [...q.options, "", "", "", ""].slice(0, Math.max(4, q.options.length));
    const idx = q.options.indexOf(q.answer);
    setOptions(opts);
    setAnswerIdx(idx >= 0 ? idx : 0);
    takeSnapshot(opts, idx >= 0 ? idx : 0);
    setOpen(true);
  };

  const onSubmit = async () => {
    const values = await form.validateFields();
    try {
      if (values.question_type === "boolean") {
        const body = {
          question_type: values.question_type,
          question_text: values.question_text,
          options: ["对", "错"],
          answer: values.bool_answer,
        };
        if (editing) await apiUpdateQuestion(editing.id, body);
        else await apiCreateQuestion(bookId, body);
      } else {
        const trimmed = options.map((o) => o.trim());
        if (trimmed.some((o) => !o)) {
          message.warning("所有选项都需要填写");
          return;
        }
        // W6-D13（2026-10-28）：原「至少 2 个选项」分支不可达——删除按钮在 2 项时禁用、
        // 新建固定 4 项、编辑器至少补到 4 项；后端仍有同样的选项校验兜底，故删掉死分支。
        const body = {
          question_type: String(values.question_type),
          question_text: String(values.question_text),
          options: trimmed,
          answer: trimmed[answerIdx] ?? trimmed[0] ?? "",
        };
        if (editing) await apiUpdateQuestion(editing.id, body);
        else await apiCreateQuestion(bookId, body);
      }
      message.success(editing ? "题目已更新" : "题目已添加");
      setOpen(false);
      reload();
    } catch (e) {
      message.error((e as Error).message || "保存失败，请检查填写内容");
    }
  };

  return (
    <Card
      title={
        error
          ? "测验题目（题目未加载，正式题数暂不可知）"
          : `测验题目（取前 ${Math.min(
              cfgNum(configs, "quiz_questions_per_book", 5),
              questions.filter((q) => q.is_active === 1).length,
            )} 道作为正式题；多余备用）`
      }
      size="small"
      extra={
        <Button
          size="small"
          icon={<PlusOutlined />}
          onClick={() => {
            form.resetFields();
            setEditing(null);
            setOptions(["", "", "", ""]);
            setAnswerIdx(0);
            takeSnapshot(["", "", "", ""], 0);
            setOpen(true);
          }}
        >
          添加题目
        </Button>
      }
    >
      {error && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {error} · 题目列表未加载（不是"这本书没有题"，请勿据此重复录题）——请重试
          <Typography.Link onClick={reload} style={{ marginLeft: 8 }}>
            重试
          </Typography.Link>
        </Typography.Text>
      )}
      <Table<QuizQuestion>
        locale={{ emptyText: error ? null : <PaintEmpty character="bookworm" /> }}
        rowKey="id"
        dataSource={questions}
        size="small"
        pagination={false}
        columns={[
          { title: "#", dataIndex: "sort_order", width: 50 },
          { title: "题型", dataIndex: "question_type", width: 80, render: (t) => (t === "boolean" ? "判断" : "单选") },
          { title: "题干", dataIndex: "question_text", ellipsis: true },
          { title: "选项", dataIndex: "options", width: 260, ellipsis: true, render: (o: string[]) => o.join(" / ") },
          { title: "答案", dataIndex: "answer", width: 110 },
          {
            title: "状态",
            dataIndex: "is_active",
            width: 80,
            render: (v: number) => (v === 1 ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>),
          },
          {
            title: "操作",
            key: "op",
            width: 170,
            fixed: "right" as const,
            render: (_, r) => (
              <Space>
                <Button type="link" size="small" onClick={() => openEditor(r)}>
                  编辑
                </Button>
                <Button
                  type="link"
                  size="small"
                  onClick={async () => {
                    try {
                      await apiToggleQuestion(r.id);
                      reload();
                    } catch (e) {
                      message.error(e instanceof Error ? e.message : "操作失败");
                    }
                  }}
                >
                  {r.is_active === 1 ? "停用" : "启用"}
                </Button>
                <Popconfirm
                  title="确认删除该题目？"
                  onConfirm={async () => {
                    try {
                      await apiDeleteQuestion(r.id);
                      message.success("已删除");
                      reload();
                    } catch (e) {
                      message.error(e instanceof Error ? e.message : "删除失败");
                    }
                  }}
                >
                  <Button type="link" size="small" danger>
                    删除
                  </Button>
                </Popconfirm>
              </Space>
            ),
          },
        ]}
        scroll={{ x: "max-content" }}
      />
      <PaintHScrollbar auto />

      <Modal
        title={editing ? "编辑题目" : "添加测验题目"}
        open={open}
        onOk={onSubmit}
        onCancel={() => confirmDiscardIfDirty(isDirty(), () => setOpen(false))}
        okText={editing ? "保存" : "添加"}
        cancelText="取消"
        destroyOnHidden
      >
        <Form form={form} layout="vertical" initialValues={{ question_type: "single" }}>
          <Form.Item name="question_type" label="题型">
            <Select options={[{ value: "single", label: "单选题" }, { value: "boolean", label: "判断题" }]} />
          </Form.Item>
          <Form.Item name="question_text" label="题干" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(a, b) => a.question_type !== b.question_type}>
            {({ getFieldValue }) =>
              getFieldValue("question_type") === "single" ? (
                <>
                  <Form.Item label="选项（可增删）" required>
                    <div>
                      {options.map((opt, i) => (
                        <Space key={i} style={{ display: "flex", marginBottom: 6 }}>
                          <Input
                            value={opt}
                            style={{ width: 240 }}
                            placeholder={`选项 ${String.fromCharCode(65 + i)}`}
                            onChange={(e) => setOptions((old) => old.map((o, j) => (j === i ? e.target.value : o)))}
                          />
                          <Button
                            size="small"
                            type="text"
                            danger
                            disabled={options.length <= 2}
                            onClick={() => {
                              // B8（2026-10-28）：删选项必须同步调整正确答案下标——原先删选中项
                              // 或它前面的项后，answerIdx 仍指旧位置，答案静默漂移到别的选项。
                              setOptions((old) => old.filter((_, j) => j !== i));
                              setAnswerIdx((cur) => (cur === i ? 0 : cur > i ? cur - 1 : cur));
                            }}
                          >
                            删除
                          </Button>
                        </Space>
                      ))}
                      <Button size="small" type="dashed" disabled={options.length >= 6} onClick={() => setOptions((old) => [...old, ""])}>
                        添加选项
                      </Button>
                    </div>
                  </Form.Item>
                  <Form.Item label="正确答案" required>
                    <Radio.Group value={answerIdx} onChange={(e) => setAnswerIdx(e.target.value)}>
                      {options.map((_, i) => (
                        <Radio key={i} value={i} disabled={!options[i]?.trim()}>
                          {String.fromCharCode(65 + i)}
                        </Radio>
                      ))}
                    </Radio.Group>
                  </Form.Item>
                </>
              ) : (
                <Form.Item name="bool_answer" label="正确答案" rules={[{ required: true }]}>
                  <Radio.Group>
                    <Radio value="对">对</Radio>
                    <Radio value="错">错</Radio>
                  </Radio.Group>
                </Form.Item>
              )
            }
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
