import PaintEmpty from "../components/PaintEmpty";
import TechIcon from "../components/TechIcon";
import PaintLoading from "../components/PaintLoading";
import PreviewImage from "../components/PreviewImage";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  App as AntdApp,
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Progress,
  Radio,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  Upload,
} from "antd";
import { ArrowLeftOutlined, PlusOutlined } from "@ant-design/icons";

import {
  apiAddCopies,
  apiCreateQuestion,
  apiDeleteQuestion,
  apiGetBook,
  apiListCopies,
  apiListQuestions,
  apiMediaUrl,
  apiToggleQuestion,
  apiUpdateBook,
  apiReportCopyDamage,
  apiUpdateCopyStatus,
  apiUpdateQuestion,
  apiUploadAudio,
  apiUploadCover,
  type Book,
  type BookCopy,
  type QuizQuestion,
} from "../api/catalog";
import { GRADE_OPTIONS } from "../constants/grade";
import { AR_LEVEL_RULE } from "../constants/book";
import { PaintHScrollbar } from "../components/PaintHScrollbar";
import { cfgNum, useConfigs } from "../hooks/useConfigs";

const COPY_STATUS_LABEL: Record<string, string> = {
  available: "在馆", reserved: "预约锁定", borrowed: "已借出",
  maintenance: "维护中", lost: "遗失",
};
const COPY_STATUS_COLOR: Record<string, string> = {
  available: "green", reserved: "blue", borrowed: "orange",
  maintenance: "default", lost: "red",
};

// R3：副本状态下拉按当前状态动态渲染（后端转移矩阵的运维安全子集；
// available→reserved/borrowed 不开放手工转移——预约/借阅必须走各自业务流程）
const COPY_STATUS_TRANSITIONS: Record<string, { value: string; label: string }[]> = {
  available: [
    { value: "maintenance", label: "转维护" },
    { value: "lost", label: "标记遗失" },
  ],
  reserved: [
    { value: "available", label: "释放锁定" },
    { value: "maintenance", label: "转维护" },
  ],
  borrowed: [],
  maintenance: [
    { value: "available", label: "恢复在馆" },
    { value: "lost", label: "标记遗失" },
  ],
  lost: [
    { value: "available", label: "找回恢复" },
    { value: "maintenance", label: "转维护" },
  ],
};

export default function BookDetail() {
  // 第八轮 E 批剩余：正式题量读后端配置（原先写死"取前 5 道"）
  const { configs } = useConfigs();
  const { id } = useParams<{ id: string }>();
  const bookId = Number(id);
  const navigate = useNavigate();
  const { message } = AntdApp.useApp();
  const [book, setBook] = useState<Book | null>(null);
  // P2-62：主数据取数失败标记（原先失败整页 return null = 白屏）
  const [bookError, setBookError] = useState("");
  const [copies, setCopies] = useState<BookCopy[]>([]);
  const [questions, setQuestions] = useState<QuizQuestion[]>([]);
  // W6-D2（第十轮 P2，2026-10-24）：副本/题目两个子列表失败原先只有 toast，页面照旧渲染成
  // 「这里空空如也～」+「副本：0 本」+「取前 0 道作为正式题」——馆员会据此**重复加副本 /
  // 重复录题**。逐列表留痕（各自横幅 + 失败时抑制空态 + 不显示假 0）。
  const [copiesError, setCopiesError] = useState("");
  const [questionsError, setQuestionsError] = useState("");
  const [coverProgress, setCoverProgress] = useState<number | null>(null);
  const [audioProgress, setAudioProgress] = useState<number | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [questionOpen, setQuestionOpen] = useState(false);
  const [qEditing, setQEditing] = useState<QuizQuestion | null>(null);
  const [qOptions, setQOptions] = useState<string[]>(["", "", "", ""]);
  const [qAnswerIdx, setQAnswerIdx] = useState(0);
  const [form] = Form.useForm();
  const [qForm] = Form.useForm();
  // P2-1：留痕原因/增加副本改正经 Modal（替代 window.prompt）
  const [addCopiesOpen, setAddCopiesOpen] = useState(false);
  const [addCopiesCount, setAddCopiesCount] = useState<number>(1);
  const [pendingCopy, setPendingCopy] = useState<{ copyId: number; newStatus: string; label: string } | null>(null);
  const [copyReason, setCopyReason] = useState("");
  // P1-10（2026-10-17，第四轮大审查）：报损·遗失入口（后端早有端点，管理端此前没有按钮）
  const [damageCopy, setDamageCopy] = useState<{ copyId: number; copyCode: string } | null>(null);
  const [damageKind, setDamageKind] = useState<"damage" | "lost">("damage");
  const [damageReason, setDamageReason] = useState("");
  // P2-11：题目 Modal 打开时快照（受控 state 的脏判定用对比实现，判断题 ["对","错"] 恒非空不可用 touched/非空启发式）
  const qSnapshotRef = useRef("");
  const takeQSnapshot = (opts: string[], idx: number) => {
    qSnapshotRef.current = JSON.stringify({ v: qForm.getFieldsValue(), o: opts, a: idx });
  };
  const isQDirty = () =>
    JSON.stringify({ v: qForm.getFieldsValue(), o: qOptions, a: qAnswerIdx }) !== qSnapshotRef.current;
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

  const load = () => {
    // P2-62（第八轮）：主数据取数失败原先**整页 return null（白屏）**——
    // 深链/删书后进来就是一片空白，运营只能刷新猜。现在记失败原因，渲染失败态 + 重试。
    setBookError("");
    apiGetBook(bookId)
      .then((b) => { setBook(b); setBookError(""); })
      .catch((e: Error) => { message.error(e.message); setBookError(e.message); });
    apiListCopies(bookId)
      .then((list) => {
        setCopies(list);
        setCopiesError("");
      })
      .catch((e: Error) => {
        message.error("副本列表加载失败，请刷新重试");
        setCopiesError(e.message || "副本列表加载失败");
      });
    apiListQuestions(bookId)
      .then((list) => {
        setQuestions(list);
        setQuestionsError("");
      })
      .catch((e: Error) => {
        message.error("题目列表加载失败，请刷新重试");
        setQuestionsError(e.message || "题目列表加载失败");
      });
  };

  useEffect(load, [bookId]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!book) {
    // P2-62：**不许白屏**——加载中给加载态，失败给失败态 + 重试
    if (bookError) {
      return (
        <Card>
          <Typography.Title level={5} style={{ fontFamily: "var(--font-heading)" }}>
            图书详情加载失败
          </Typography.Title>
          <Typography.Text type="warning">{bookError}</Typography.Text>
          <div style={{ marginTop: 12 }}>
            <Button onClick={load}>重试</Button>
          </div>
        </Card>
      );
    }
    return <PaintLoading character="bookworm" message="正在加载图书详情..." />;
  }
  const openEdit = () => {
    form.setFieldsValue({
      isbn: book.isbn ?? "",
      title: book.title, author: book.author, word_count: book.word_count,
      ar_level: book.ar_level, topic: book.topic, grade: book.grade,
      description: book.description ?? "",
    });
    setEditOpen(true);
  };

  const openQuestionEditor = (q: QuizQuestion) => {
    qForm.setFieldsValue({
      question_type: q.question_type,
      question_text: q.question_text,
      bool_answer: q.answer,
    });
    setQEditing(q);
    const opts = q.question_type === "boolean" ? ["对", "错"] : [...q.options, "", "", "", ""].slice(0, Math.max(4, q.options.length));
    const idx = q.options.indexOf(q.answer);
    setQOptions(opts);
    setQAnswerIdx(idx >= 0 ? idx : 0);
    takeQSnapshot(opts, idx >= 0 ? idx : 0);
    setQuestionOpen(true);
  };

  const onQuestionSubmit = async () => {
    const values = await qForm.validateFields();
    try {
      if (values.question_type === "boolean") {
        const body = {
          question_type: values.question_type,
          question_text: values.question_text,
          options: ["对", "错"],
          answer: values.bool_answer,
        };
        if (qEditing) await apiUpdateQuestion(qEditing.id, body);
        else await apiCreateQuestion(bookId, body);
      } else {
        const trimmed = qOptions.map((o) => o.trim());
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
          answer: trimmed[qAnswerIdx] ?? trimmed[0] ?? "",
        };
        if (qEditing) await apiUpdateQuestion(qEditing.id, body);
        else await apiCreateQuestion(bookId, body);
      }
      message.success(qEditing ? "题目已更新" : "题目已添加");
      setQuestionOpen(false);
      load();
    } catch (e) {
      message.error((e as Error).message || "保存失败，请检查填写内容");
    }
  };

  return (
    <>
      {/* 详情页头：返回 + 书名（内容，不用页面标题框）+ 状态 + 关键属性一行摘要 + 主操作 */}
      <div className="page-head">
        <div className="page-head-main">
          <div className="detail-title-row">
            <Button type="text" icon={<ArrowLeftOutlined />} onClick={() => navigate("/books")} title="返回图书列表">
              返回
            </Button>
            <span className="page-head-icon" aria-hidden>
              <TechIcon name="book" size={20} />
            </span>
            <h2 className="detail-title">{book.title}</h2>
            {book.status === 1 ? <Tag color="green">上架</Tag> : <Tag>下架</Tag>}
            {/* D1：下架态展示缺失清单，指引馆员完善 */}
            {book.status === 0 && (book.missing?.length ?? 0) > 0 && (
              <Tag color="orange">待完善：{(book.missing ?? []).join("、")}</Tag>
            )}
          </div>
          <div className="page-head-desc">
            作者 {book.author || "—"} · ISBN/编号{" "}
            <Typography.Text code>{book.isbn ?? book.internal_code}</Typography.Text> · 总词数{" "}
            {book.word_count.toLocaleString()} · AR {book.ar_level ?? "待配置"} · 副本{" "}
            {copiesError ? "—（未加载）" : `${copies.length} 本`}
          </div>
        </div>
        <Space>
          <Button onClick={openEdit}>编辑信息</Button>
        </Space>
      </div>

      {/* 封面与音频 */}
      <Card title="封面与音频" size="small" style={{ marginBottom: 16 }}>
        <Space size="large" wrap>
          <div>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>封面</Typography.Text>
            <div style={{ margin: "4px 0 8px" }}>
              <PreviewImage
                src={book.cover_path ? apiMediaUrl(bookId, "cover", book.cover_path ?? undefined) : null}
                alt="封面"
                width={72}
                height={100}
                emptyText="未上传"
              />
            </div>
            <Upload
              accept=".jpg,.jpeg,.png,.webp" maxCount={1} showUploadList={false}
              disabled={coverProgress !== null}
              customRequest={async ({ file, onSuccess, onError }) => {
                setCoverProgress(0);
                try {
                  await apiUploadCover(bookId, file as File, (p) => setCoverProgress(p));
                  // D1 收尾：load() 全量刷新（missing 等派生字段以后端最新计算为准）
                  load();
                  message.success("封面上传成功（已统一转 JPG）");
                  setCoverProgress(null);
                  onSuccess?.(null);
                } catch (e) {
                  message.error(e instanceof Error ? e.message : "上传失败");
                  setCoverProgress(null);
                  onError?.(e as Error);
                }
              }}
            >
              <Button size="small" loading={coverProgress !== null}>上传封面</Button>
            </Upload>
            {coverProgress !== null && (
              <Progress percent={coverProgress} size="small" status="active" style={{ width: 160, marginTop: 6 }} />
            )}
          </div>
          <div>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>配套音频（MP3/M4A/WAV/FLAC/OGG，上传后自动转为 64kbps 单声道 MP3）</Typography.Text>
            <div style={{ margin: "4px 0 8px" }}>
              {book.audio_path ? (
                <Space>
                  <Tag color="green">已上传</Tag>
                  {book.audio_duration_seconds ? <Typography.Text type="secondary">约 {Math.ceil(book.audio_duration_seconds / 60)} 分钟</Typography.Text> : null}
                  <audio
                    controls preload="metadata" style={{ width: 320, height: 36 }}
                    src={apiMediaUrl(bookId, "audio", book.audio_path ?? undefined)}
                  />
                </Space>
              ) : (
                <Tag>未上传</Tag>
              )}
            </div>
            <Upload
              accept=".mp3,.m4a,.aac,.wav,.flac,.ogg,.opus,.wma" maxCount={1} showUploadList={false}
              disabled={audioProgress !== null}
              customRequest={async ({ file, onSuccess, onError }) => {
                setAudioProgress(0);
                try {
                  await apiUploadAudio(bookId, file as File, (p) => setAudioProgress(p));
                  // D1 收尾：load() 全量刷新（missing/时长等派生字段以后端最新计算为准）
                  load();
                  message.success("音频上传成功");
                  setAudioProgress(null);
                  onSuccess?.(null);
                } catch (e) {
                  message.error(e instanceof Error ? e.message : "上传失败");
                  setAudioProgress(null);
                  onError?.(e as Error);
                }
              }}
            >
              <Button size="small" loading={audioProgress !== null}>上传音频</Button>
            </Upload>
            {audioProgress !== null && (
              <Progress
                percent={audioProgress}
                size="small"
                status="active"
                format={(p) => (p !== undefined && p < 100 ? `${p}%` : "转码中…")}
                style={{ width: 320, marginTop: 6 }}
              />
            )}
          </div>
        </Space>
      </Card>

      {/* 副本管理 */}
      <Card
        title="实体副本"
        size="small" style={{ marginBottom: 16 }}
        extra={
          <Button size="small" icon={<PlusOutlined />} onClick={() => setAddCopiesOpen(true)}>增加副本</Button>
        }
      >
        {copiesError && (
          <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
            {copiesError} · 副本列表未加载（不是"这本书没有副本"，请勿据此重复加副本）——请重试
            <Typography.Link onClick={load} style={{ marginLeft: 8 }}>重试</Typography.Link>
          </Typography.Text>
        )}
        <Table<BookCopy> locale={{ emptyText: copiesError ? null : <PaintEmpty character="bookworm" /> }}
          rowKey="id" dataSource={copies} size="small" pagination={false}
          columns={[
            { title: "副本码", dataIndex: "copy_code", width: 160, render: (v) => <Typography.Text code>{v}</Typography.Text> },
            { title: "状态", dataIndex: "status", width: 110, render: (s: string) => <Tag color={COPY_STATUS_COLOR[s]}>{COPY_STATUS_LABEL[s] ?? s}</Tag> },
          {
            title: "操作", key: "op", width: 250, fixed: "right" as const,
            render: (_, r) => (
              <Space size={6}>
                <Select
                  size="small" style={{ width: 120 }} value={r.status}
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
                {/* P1-10（2026-10-17，第四轮大审查）：书在家长手上损坏/丢失时走这条登记链——
                    不动在借记录，标状态 + 生成赔偿待办（押金扣除/记待结清）。此前后端有端点、
                    界面无入口，运营被迫走"归还→标记遗失"（那条会把在借记录直接结案）。 */}
                <Button
                  size="small" danger
                  disabled={r.status === "lost" || r.status === "maintenance"}
                  onClick={() => {
                    setDamageCopy({ copyId: r.id, copyCode: r.copy_code });
                    setDamageKind("damage");
                    setDamageReason("");
                  }}
                >
                  报损·遗失
                </Button>
              </Space>
            ),
          },
          ]}
         scroll={{ x: "max-content" }}/>
          <PaintHScrollbar auto />
      </Card>

      {/* 测验题目 */}
      <Card
        title={
          questionsError
            ? "测验题目（题目未加载，正式题数暂不可知）"
            : `测验题目（取前 ${Math.min(cfgNum(configs, "quiz_questions_per_book", 5), questions.filter((q) => q.is_active === 1).length)} 道作为正式题；多余备用）`
        }
        size="small"
        extra={<Button size="small" icon={<PlusOutlined />} onClick={() => {
          qForm.resetFields();
          setQEditing(null);
          setQOptions(["", "", "", ""]);
          setQAnswerIdx(0);
          takeQSnapshot(["", "", "", ""], 0);
          setQuestionOpen(true);
        }}>添加题目</Button>}
      >
        {questionsError && (
          <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
            {questionsError} · 题目列表未加载（不是"这本书没有题"，请勿据此重复录题）——请重试
            <Typography.Link onClick={load} style={{ marginLeft: 8 }}>重试</Typography.Link>
          </Typography.Text>
        )}
        <Table<QuizQuestion> locale={{ emptyText: questionsError ? null : <PaintEmpty character="bookworm" /> }}
          rowKey="id" dataSource={questions} size="small" pagination={false}
          columns={[
            { title: "#", dataIndex: "sort_order", width: 50 },
            { title: "题型", dataIndex: "question_type", width: 80, render: (t) => (t === "boolean" ? "判断" : "单选") },
            { title: "题干", dataIndex: "question_text", ellipsis: true },
            { title: "选项", dataIndex: "options", width: 260, ellipsis: true, render: (o: string[]) => o.join(" / ") },
            { title: "答案", dataIndex: "answer", width: 110 },
            { title: "状态", dataIndex: "is_active", width: 80, render: (v: number) => (v === 1 ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>) },
            {
              title: "操作", key: "op", width: 170, fixed: "right" as const,
              render: (_, r) => (
                <Space>
                  <Button type="link" size="small" onClick={() => openQuestionEditor(r)}>编辑</Button>
                  <Button type="link" size="small" onClick={async () => {
                    try {
                      await apiToggleQuestion(r.id);
                      load();
                    } catch (e) {
                      message.error(e instanceof Error ? e.message : "操作失败");
                    }
                  }}>
                    {r.is_active === 1 ? "停用" : "启用"}
                  </Button>
                  <Popconfirm title="确认删除该题目？" onConfirm={async () => {
                    try {
                      await apiDeleteQuestion(r.id);
                      message.success("已删除");
                      load();
                    } catch (e) {
                      message.error(e instanceof Error ? e.message : "删除失败");
                    }
                  }}>
                    <Button type="link" size="small" danger>删除</Button>
                  </Popconfirm>
                </Space>
              ),
            },
          ]}
         scroll={{ x: "max-content" }}/>
          <PaintHScrollbar auto />
      </Card>

      <Modal
        title="编辑书目信息" open={editOpen}
        onOk={async () => {
          const values = await form.validateFields();
          try {
            await apiUpdateBook(bookId, {
              ...values,
              isbn: (values.isbn || "").replace(/[\s\-]/g, "") || null, // P2-8：提交前清洗
            });
            message.success("已保存");
            setEditOpen(false);
            load();
          } catch (e) {
            message.error(e instanceof Error ? e.message : "保存失败");
          }
        }}
        onCancel={() => confirmDiscardIfDirty(form.isFieldsTouched(), () => setEditOpen(false))}
        okText="保存" cancelText="取消" destroyOnHidden
      >
        <Form form={form} layout="vertical">
          <Form.Item name="isbn" label="ISBN（可留空或修改；清空后自动转为内部编号）">
            <Input placeholder="如 9780545582889" />
          </Form.Item>
          <Form.Item name="title" label="书名" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="author" label="作者"><Input /></Form.Item>
          <Space size="large">
            <Form.Item
              name="word_count"
              label="总词数"
              rules={[
                { required: true },
                // D2：显式拦截静默 clamp
                { validator: (_r, v) => (v === null || v === undefined || v >= 1 ? Promise.resolve() : Promise.reject(new Error("总词数至少为 1"))) },
              ]}
            >
              <InputNumber min={1} style={{ width: 140 }} />
            </Form.Item>
            <Form.Item name="ar_level" label="AR 值" rules={[AR_LEVEL_RULE]}><Input style={{ width: 140 }} /></Form.Item>
          </Space>
          <Space size="large">
            <Form.Item name="topic" label="主题"><Input style={{ width: 140 }} /></Form.Item>
            <Form.Item name="grade" label="适读阶段"><Select options={GRADE_OPTIONS} allowClear placeholder="请选择" style={{ width: 160 }} /></Form.Item>
          </Space>
          <Form.Item name="description" label="简介"><Input.TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>

      <Modal
        title="增加副本" open={addCopiesOpen}
        onOk={async () => {
          try {
            await apiAddCopies(bookId, addCopiesCount);
            message.success(`已增加 ${addCopiesCount} 本副本`);
            setAddCopiesOpen(false);
            setAddCopiesCount(1);
            load();
          } catch (e) {
            message.error(e instanceof Error ? e.message : "增加副本失败");
          }
        }}
        onCancel={() => { setAddCopiesOpen(false); setAddCopiesCount(1); }}
        okText="确认增加" cancelText="取消"
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <Typography.Text type="secondary">
            副本码按书目编号自动生成，增加后可在下方副本表查看。
          </Typography.Text>
          <div>
            <Typography.Text>数量（1-99）：</Typography.Text>
            <InputNumber min={1} max={99} value={addCopiesCount} onChange={(v) => setAddCopiesCount(v ?? 1)} style={{ width: 100, marginLeft: 8 }} />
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
            load();
          } catch (e) {
            message.error(e instanceof Error ? e.message : "操作失败");
          }
        }}
        onCancel={() => setPendingCopy(null)}
        okText="确认变更" cancelText="取消"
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
            await apiReportCopyDamage(damageCopy.copyId, {
              kind: damageKind,
              reason: damageReason.trim(),
            });
            message.success("已登记，赔偿待办已生成（管理待办「报损赔偿」）");
            setDamageCopy(null);
            load();
          } catch (e) {
            message.error(e instanceof Error ? e.message : "操作失败");
          }
        }}
        onCancel={() => setDamageCopy(null)}
        okText="确认登记" cancelText="取消"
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

      <Modal
        title={qEditing ? "编辑题目" : "添加测验题目"} open={questionOpen}
        onOk={onQuestionSubmit}
        onCancel={() => confirmDiscardIfDirty(isQDirty(), () => setQuestionOpen(false))}
        okText={qEditing ? "保存" : "添加"} cancelText="取消" destroyOnHidden
      >
        <Form form={qForm} layout="vertical" initialValues={{ question_type: "single" }}>
          <Form.Item name="question_type" label="题型">
            <Select options={[{ value: "single", label: "单选题" }, { value: "boolean", label: "判断题" }]} />
          </Form.Item>
          <Form.Item name="question_text" label="题干" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item noStyle shouldUpdate={(a, b) => a.question_type !== b.question_type}>
            {({ getFieldValue }) =>
              getFieldValue("question_type") === "single" ? (
                <>
                  <Form.Item label="选项（可增删）" required>
                    <div>
                      {qOptions.map((opt, i) => (
                        <Space key={i} style={{ display: "flex", marginBottom: 6 }}>
                          <Input
                            value={opt}
                            style={{ width: 240 }}
                            placeholder={`选项 ${String.fromCharCode(65 + i)}`}
                            onChange={(e) => setQOptions((old) => old.map((o, j) => (j === i ? e.target.value : o)))}
                          />
                          <Button size="small" type="text" danger disabled={qOptions.length <= 2}
                            onClick={() => {
                              // B8（2026-10-28）：删选项必须同步调整正确答案下标——原先删选中项
                              // 或它前面的项后，qAnswerIdx 仍指旧位置，答案静默漂移到别的选项。
                              setQOptions((old) => old.filter((_, j) => j !== i));
                              setQAnswerIdx((cur) => (cur === i ? 0 : cur > i ? cur - 1 : cur));
                            }}>
                            删除
                          </Button>
                        </Space>
                      ))}
                      <Button size="small" type="dashed" disabled={qOptions.length >= 6}
                        onClick={() => setQOptions((old) => [...old, ""])}>
                        添加选项
                      </Button>
                    </div>
                  </Form.Item>
                  <Form.Item label="正确答案" required>
                    <Radio.Group value={qAnswerIdx} onChange={(e) => setQAnswerIdx(e.target.value)}>
                      {qOptions.map((_, i) => (
                        <Radio key={i} value={i} disabled={!qOptions[i]?.trim()}>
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
    </>
  );
}
