// 图书详情（第两百一十四批：705 行 → 红线内，纯结构拆分，零行为变更）
//
// 本页只保留：主数据/副本/题目三路取数与失败态、页头摘要、三个卡片与编辑弹窗的装配。
// 封面音频在 `book/MediaCard.tsx`，副本三写路径在 `book/CopiesCard.tsx`，
// 题目编辑器在 `book/QuestionsCard.tsx`，编辑书目在 `book/BookEditModal.tsx`。
import { App as AntdApp, Button, Card, Space, Tag, Typography } from "antd";
import { ArrowLeftOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import {
  apiFixArBand,
  apiGetBook,
  apiListCopies,
  apiListQuestions,
  type Book,
  type BookCopy,
  type QuizQuestion,
} from "../api/catalog";
import PaintLoading from "../components/PaintLoading";
import TechIcon from "../components/TechIcon";
import { useConfigs } from "../hooks/useConfigs";
import { arRangeText } from "./book/meta";
import { BookEditModal } from "./book/BookEditModal";
import { CopiesCard } from "./book/CopiesCard";
import { MediaCard } from "./book/MediaCard";
import { QuestionsCard } from "./book/QuestionsCard";

export default function BookDetail() {
  // 第八轮 E 批剩余：正式题量读后端配置（原先写死"取前 5 道"）
  const { configs } = useConfigs();
  const { id } = useParams<{ id: string }>();
  const bookId = Number(id);
  const navigate = useNavigate();
  const { message, modal } = AntdApp.useApp();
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
  const [editOpen, setEditOpen] = useState(false);
  const [fixingBand, setFixingBand] = useState(false);

  // Q6（2026-12-05）：跨档 AR 一键修正——建议档由后端计算，前端只负责确认与刷新
  const confirmFixBand = () => {
    if (!book?.ar_band_suggested) return;
    modal.confirm({
      title: "按建议档修正 AR？",
      content: `当前 ${arRangeText(book) ?? "—"} → ${book.ar_band_suggested}（按与 8 档的重叠面积取最大）`,
      okText: "修正",
      cancelText: "取消",
      onOk: async () => {
        const target = book.ar_band_suggested;
        setFixingBand(true);
        try {
          const updated = await apiFixArBand(book.id);
          setBook(updated);
          message.success(`已按建议档修正为 ${target}`);
        } catch (e) {
          message.error(e instanceof Error ? e.message : "修正失败");
        } finally {
          setFixingBand(false);
        }
      },
    });
  };

  const load = () => {
    // P2-62（第八轮）：主数据取数失败原先**整页 return null（白屏）**——
    // 深链/删书后进来就是一片空白，运营只能刷新猜。现在记失败原因，渲染失败态 + 重试。
    setBookError("");
    apiGetBook(bookId)
      .then((b) => {
        setBook(b);
        setBookError("");
      })
      .catch((e: Error) => {
        message.error(e.message);
        setBookError(e.message);
      });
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

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(load, [bookId]);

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
            作者 {book.author || "—"} · ISBN/编号 <Typography.Text code>{book.isbn ?? book.internal_code}</Typography.Text> ·
            总词数 {book.word_count.toLocaleString()} · AR {arRangeText(book) ?? "待配置"}
            {book.ar_band_irregular ? (
              <>
                <Tag color="orange" style={{ marginLeft: 6 }}>
                  {book.ar_band_outside
                    ? "超出 0–6.9 档位表"
                    : `档位不规范：建议 ${book.ar_band_suggested ?? "人工确认"}`}
                </Tag>
                {book.ar_band_suggested ? (
                  <Button
                    size="small"
                    type="link"
                    loading={fixingBand}
                    onClick={confirmFixBand}
                  >
                    按建议档修正
                  </Button>
                ) : null}
              </>
            ) : null}
            {" · "}蓝思{" "}
            {book.lexile ? (
              <span title={book.lexile_status === 1 ? "原文无法解析，请核对格式" : undefined}>
                {book.lexile}
                {book.lexile_status === 1 && <Tag color="red" style={{ marginLeft: 4 }}>格式异常</Tag>}
              </span>
            ) : (
              "待配置"
            )}{" "}
            · 副本 {copiesError ? "—（未加载）" : `${copies.length} 本`} · 录入{" "}
            {book.create_time ? dayjs(book.create_time).format("YYYY-MM-DD HH:mm") : "—"}
          </div>
        </div>
        <Space>
          <Button onClick={() => setEditOpen(true)}>编辑信息</Button>
        </Space>
      </div>

      <MediaCard book={book} bookId={bookId} reload={load} />
      <CopiesCard bookId={bookId} copies={copies} error={copiesError} reload={load} />
      <QuestionsCard bookId={bookId} questions={questions} error={questionsError} configs={configs} reload={load} />

      <BookEditModal book={book} open={editOpen} onClose={() => setEditOpen(false)} onSaved={load} />
    </>
  );
}
