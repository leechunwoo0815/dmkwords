import PaintEmpty from "../components/PaintEmpty";
import { PaintHScrollbar } from "../components/PaintHScrollbar";
import PaintPagination from "../components/PaintPagination";
import dayjs from "dayjs";
import type { Dayjs } from "dayjs";
import { useCallback, useEffect, useRef, useState } from "react";
import type { InputRef } from "antd";
import PageTabs from "../components/PageTabs";
import QualityChips from "./book/QualityChips";
import { useSearchParams } from "react-router-dom";
import {
  App as AntdApp,
  Button,
  DatePicker,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
  Upload,
} from "antd";
import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  DeleteOutlined,
  InboxOutlined,
  PlusOutlined,
  ScanOutlined,
} from "@ant-design/icons";

import { ScanInboundDrawer } from "./book/ScanInboundDrawer";
import {
  apiAddCopies,
  apiBatchDeleteBooks,
  apiBatchToggleBookStatus,
  apiCreateBook,
  apiDownloadImportTemplate,
  apiImportBooks,
  apiListBooks,
  type Book,
} from "../api/catalog";
import { GRADE_OPTIONS } from "../constants/grade";
import { useDifficultyOptions } from "../hooks/useDifficultyOptions";
import { arForLexile } from "./book/lexileAr";
import { useAuth } from "../auth";
import { usePaintPagination } from "../hooks/usePaintPagination";
import { cfgNum, useConfigs } from "../hooks/useConfigs";
import PageHead from "../components/PageHead";
import ListCard from "../components/ListCard";
import { ArRangeCell, LexileStateCell, LexileValueCell } from "./book/cells";
import { BookCreateFields } from "./book/BookCreateFields";
import { ExportBooksButton } from "./book/ExportBooksButton";
import DeletedBatchBar from "./book/DeletedBatchBar";
import BookRowActions from "./book/BookRowActions";
import BookSavedViews from "./book/BookSavedViews";
import { InheritedCopiesModal } from "./book/InheritedCopiesModal";
import { MediaImportModal } from "./book/MediaImportModal";
import { PurgeModal } from "./book/PurgeModal";

export default function BookManage() {
  // 第八轮 E 批剩余：测验口径读后端配置（原先文案写死"5 道/3 次"）
  const { configs } = useConfigs();
  const { message, modal } = AntdApp.useApp();
  const { user } = useAuth();
  const canRestore = user?.role === "superadmin";
  const [searchParams, setSearchParams] = useSearchParams();
  // P2-6：挂载时从 URL 恢复筛选/页码/关键词（URL 为写后镜像，replace 不堆栈）
  const urlTab = searchParams.get("tab") ?? "all";
  const urlPage = Math.max(1, Number(searchParams.get("page")) || 1);
  const urlKeyword = searchParams.get("keyword") ?? "";
  const [books, setBooks] = useState<Book[]>([]);
  const [total, setTotal] = useState(0);
  const { page, pageSize, setPage, onChange: onPageChange } = usePaintPagination(15, urlPage);
  const [keyword, setKeyword] = useState(urlKeyword);
  const [tab, setTab] = useState(urlTab);
  const [loading, setLoading] = useState(true);
  const [createOpen, setCreateOpen] = useState(false);
  // B-47：同 ISBN 复活继承旧副本——非空即弹核对（不静默当新库存）
  const [inherited, setInherited] = useState<NonNullable<Book["inherited_copies"]>>([]);
  // 批 272：已删除页「永久删除」（组件内负责原因/提交）
  const [purgeTarget, setPurgeTarget] = useState<Book | null>(null);
  // 批 272：封面/音频批量导入（组件内负责上传/轮询/结果）
  const [mediaImportOpen, setMediaImportOpen] = useState(false);
  // 第一百九十五批：扫码入库（连续扫，扫一本存一本）
  const [scanOpen, setScanOpen] = useState(false);
  const [scanCount, setScanCount] = useState(0);
  const [scanLast, setScanLast] = useState("");
  const [scanBusy, setScanBusy] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [form] = Form.useForm();
  const isbnRef = useRef<InputRef>(null);
  const titleRef = useRef<InputRef>(null);
  const [importResult, setImportResult] = useState<{
    total_rows: number;
    success_count: number;
    failed_count: number;
    errors: string[];
  } | null>(null);
  const [searchValue, setSearchValue] = useState(urlKeyword);
  const [selectedRowKeys, setSelectedRowKeys] = useState<number[]>([]);
  const [importing, setImporting] = useState(false);
  const [batchErrors, setBatchErrors] = useState<string[] | null>(null);
  // C3：Tab 计数（与列表筛选同口径，后端 counts 返回）
  const [tabCounts, setTabCounts] = useState<Record<string, number>>({});
  // R11-d2/A5：计数取数失败不许显示 0（与会员管理「—（未取到）」同范式）
  const [countsFailed, setCountsFailed] = useState(false);
  // P2-11（第九轮）：列表取数失败原因（空串=正常）。表格区如实提示 + 重试，不把失败画成空态
  const [listError, setListError] = useState("");
  // 2026-12-04（N3）：难度档位下拉/筛选的唯一来源是后端（8 AR / 13 蓝思 / 8 主题 / 6 阶段）
  const { options: difficulty, failed: difficultyFailed } = useDifficultyOptions();
  // 2026-12-07：新建只选蓝思，AR 自动带入（对照关系由后端下发）
  const createLexile = Form.useWatch("lexile", form) as string | undefined;
  const createArOverride = Form.useWatch("ar_override", form) as string | undefined;
  const createAr = arForLexile(difficulty, createLexile, createArOverride);
  const [filterGrade, setFilterGrade] = useState("");
  const [filterTopic, setFilterTopic] = useState("");
  const [filterArBand, setFilterArBand] = useState("");
  const [filterLexileBand, setFilterLexileBand] = useState("");
  // 批 272：录入日期区间（只到日期，不含时间）
  const [dateRange, setDateRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  // 批 275：已删除页按删除时间筛（与录入时间分开）
  const [deletedRange, setDeletedRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  const tableWrapRef = useRef<HTMLDivElement>(null);
  const [tableContent, setTableContent] = useState<HTMLElement | null>(null);

  // P2-6：tab/page/keyword 变化时写回 URL（replace 不堆历史；初始空参数时替换为无参）
  useEffect(() => {
    const params: Record<string, string> = {};
    if (tab !== "all") params.tab = tab;
    if (page !== 1) params.page = String(page);
    if (keyword) params.keyword = keyword;
    setSearchParams(params, { replace: true });
  }, [tab, page, keyword, setSearchParams]);

  const doSearch = useCallback((v: string) => {
    setKeyword(v);
    setPage(1);
  }, []);

  // P2-7：受控排序状态（null = 未排序，回默认 id desc）
  const [sortField, setSortField] = useState<"id" | "word_count" | "copy_count" | null>(null);
  const [sortOrder, setSortOrder] = useState<"ascend" | "descend" | null>(null);

  // 批 276（2026-12-10 甲方现场）：`preserveSelectedRowKeys` 只该跨**分页**保留，不能跨
  // tab/筛选保留——否则在「全部」勾了 5 本、切到「已删除」后批量按钮仍按 5 本操作，
  // 而那 5 本根本不在当前视野里（更糟：批量删除会把不可见的在用书一起删）。
  // 这里在"查询上下文"（tab/关键词/各筛选/日期）变化时统一清空，分页不在此列。
  useEffect(() => {
    setSelectedRowKeys([]);
    setBatchErrors(null);
  }, [tab, keyword, filterGrade, filterTopic, filterArBand, filterLexileBand, dateRange, deletedRange]);

  const loadSeq = useRef(0);
  const load = useCallback(
    (targetPage: number) => {
      const seq = ++loadSeq.current;
      setLoading(true);
      apiListBooks({
        page: targetPage,
        page_size: pageSize,
        keyword: keyword || undefined,
        ar_pending: tab === "ar",
        status: tab === "on" ? 1 : tab === "off" ? 0 : undefined,
        no_cover: tab === "no_cover",
        no_audio: tab === "no_audio",
        quiz_incomplete: tab === "quiz_incomplete",
        lexile_pending: tab === "lexile_pending",
        // Q7（2026-12-05）：一个「蓝思待处理」= 未填 + 无法解析（后端 lexile_todo 同一实现）
        lexile_todo: tab === "lexile_todo",
        deleted: tab === "deleted",
        // Q6（2026-12-05）：AR 档位不规范（跨档/超出 8 档表）
        ar_irregular: tab === "ar_irregular",
        grade: filterGrade || undefined,
        topic: filterTopic || undefined,
        ar_band: filterArBand || undefined,
        lexile_band: filterLexileBand || undefined,
        created_from: dateRange?.[0]?.format("YYYY-MM-DD"),
        created_to: dateRange?.[1]?.format("YYYY-MM-DD"),
        deleted_from: tab === "deleted" ? deletedRange?.[0]?.format("YYYY-MM-DD") : undefined,
        deleted_to: tab === "deleted" ? deletedRange?.[1]?.format("YYYY-MM-DD") : undefined,
        sort: sortField ?? undefined,
        order: sortField && sortOrder ? (sortOrder === "ascend" ? "asc" : "desc") : undefined,
      })
        .then((result) => {
          if (seq !== loadSeq.current) return;
          setBooks(result.items ?? []);
          setTotal(result.total);
          setTabCounts(result.counts ?? {});
          setCountsFailed(false);
          setListError("");
        })
        // P2-11（第九轮审查）：**取数失败不许渲染成空表**——原先只弹一次 toast，表格区随即显示
        // "书架还空着呢"，运营会当成"库里真没这些书"（与 RefundCenter 的 listError 同范式）。
        .catch((e: Error) => {
          if (seq !== loadSeq.current) return;
          setCountsFailed(true);
          setListError(e.message || "列表加载失败");
        })
        .finally(() => { if (seq === loadSeq.current) setLoading(false); });
    },
    [
      keyword,
      tab,
      pageSize,
      sortField,
      sortOrder,
      message,
      filterGrade,
      filterTopic,
      filterArBand,
      filterLexileBand,
      deletedRange,
      dateRange,
    ]
  );

  useEffect(() => {
    load(page);
  }, [load, page]);

  // 档位清单取不到只提示一次：下拉空着，录书仍可继续（不阻断）
  useEffect(() => {
    if (difficultyFailed) message.error("难度档位加载失败（下拉暂不可用，可稍后重试）");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [difficultyFailed]);

  useEffect(() => {
    const find = () => {
      const el = tableWrapRef.current?.querySelector('.ant-table-content') as HTMLElement | null;
      if (el && el !== tableContent) setTableContent(el);
    };
    find();
    const id = requestAnimationFrame(find);
    const timer = setTimeout(find, 500);
    return () => {
      cancelAnimationFrame(id);
      clearTimeout(timer);
    };
  }, [books, loading, tableContent]);

  /** 扫码枪扫 ISBN：已有书 → 加 1 副本；新书 → 预填 ISBN 打开入库表单。
   *
   * 为什么按 ISBN 查而不是直接建：ISBN 在库内唯一（后端 `ConflictError` 已拦），
   * 补货场景真正要做的是"加副本"，不是"再建一条书目"。
   */
  const scanInbound = useCallback(
    async (raw: string) => {
      const isbn = raw.replace(/[\s-]/g, "");
      if (!/^\d{9}[\dXx]$|^\d{13}$/.test(isbn)) {
        message.error(`不是有效的 ISBN：${raw}（需 10 或 13 位）`);
        return false;
      }
      setScanBusy(true);
      try {
        const found = await apiListBooks({ page: 1, page_size: 5, keyword: isbn });
        const exist = (found.items ?? []).find((b) => b.isbn === isbn);
        if (exist) {
          // X-24（批 289）：已在馆 ISBN 不自动 +1——必须显式确认（扫码枪误扫/重复扫码会造幽灵库存）
          return await new Promise<boolean>((resolve) => {
            modal.confirm({
              title: "确认给在馆图书增加 1 册副本？",
              content: `《${exist.title}》已在馆（当前 ${exist.copy_count} 册）。确认后只增加 1 册副本，不会新建书目。`,
              okText: "确认 +1 册",
              cancelText: "取消",
              onOk: async () => {
                try {
                  await apiAddCopies(exist.id, 1);
                  setScanCount((n) => n + 1);
                  setScanLast(`《${exist.title}》+1 册`);
                  message.success(
                    `《${exist.title}》已加 1 册（在馆 ${exist.copy_count + 1} 册）`,
                  );
                  load(page);
                  resolve(true);
                } catch (e) {
                  message.error(e instanceof Error ? e.message : "增加副本失败");
                  resolve(false);
                }
              },
              onCancel: () => resolve(false),
            });
          });
        }
        // 新书：把 ISBN 预填进入库表单，运营只需补书名/总词数
        form.setFieldsValue({ isbn });
        setScanOpen(false);
        setCreateOpen(true);
        message.info("新 ISBN：已预填，补书名与总词数即可入库");
        return true;
      } catch (e) {
        message.error(e instanceof Error ? e.message : "扫码入库失败");
        return false;
      } finally {
        setScanBusy(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [message, modal, form, load, page]
  );

  const submitCreate = async () => {
    const values = await form.validateFields();
    // 2026-12-07：蓝思是唯一入口，AR 由后端下发的对照关系自动带入（不选蓝思 = 两列待配置）
    const ar = arForLexile(difficulty, values.lexile, values.ar_override);
    try {
      const created = await apiCreateBook({
        isbn: (values.isbn || "").replace(/[\s\-]/g, ""), // P2-8：提交前清洗；第一百九十七批起必填
        title: values.title,
        author: values.author ?? "",
        word_count: values.word_count,
        ar_min: ar.min,
        ar_max: ar.max,
        lexile: values.lexile ?? null,
        topic: values.topic ?? "",
        grade: values.grade ?? "",
        description: values.description || null,
        copy_count: values.copy_count ?? 1,
      });
      message.success(`《${values.title}》已入库（下架状态），完善封面/音频/AR/测验后上架`);
      if ((created.inherited_copies ?? []).length > 0) {
        setInherited(created.inherited_copies ?? []);
      }
      setCreateOpen(false);
      form.resetFields();
      load(1);
      setPage(1);
    } catch (e) {
      message.error(e instanceof Error ? e.message : "入库失败");
    }
  };
  const handleBatchDelete = async () => {
    if (selectedRowKeys.length === 0) return;
    try {
      const result = await apiBatchDeleteBooks(selectedRowKeys);
      setBatchErrors(result.failed > 0 ? result.errors : null);
      message.success(`批量删除完成：成功 ${result.success}，失败 ${result.failed}`);
      setSelectedRowKeys([]);
      load(page);
    } catch (e) {
      message.error(e instanceof Error ? e.message : "批量删除失败");
    }
  };
  const handleBatchToggle = async (status: 0 | 1) => {
    if (selectedRowKeys.length === 0) return;
    const action = status === 1 ? "上架" : "下架";
    try {
      const result = await apiBatchToggleBookStatus(selectedRowKeys, status);
      setBatchErrors(result.failed > 0 ? result.errors : null);
      message.success(`批量${action}完成：成功 ${result.success}，失败 ${result.failed}`);
      setSelectedRowKeys([]);
      load(page);
    } catch (e) {
      message.error(e instanceof Error ? e.message : `批量${action}失败`);
    }
  };
  return (
    <>
      {/* 页头：标题 + 说明 + 主操作（飞书后台的列表页结构） */}
      <PageHead
        title="图书管理"
        desc="书目与实体副本管理；封面 / 音频 / 测验题目在书目详情中维护。"
        extra={
          <>
            <Button onClick={() => { apiDownloadImportTemplate().catch((e) => message.error((e as Error).message)); }}>下载导入模板</Button>
            <ExportBooksButton
              params={{
                keyword: keyword || undefined,
                ar_pending: tab === "ar",
                status: tab === "on" ? 1 : tab === "off" ? 0 : undefined,
                no_cover: tab === "no_cover",
                no_audio: tab === "no_audio",
                quiz_incomplete: tab === "quiz_incomplete",
                lexile_pending: tab === "lexile_pending",
                lexile_todo: tab === "lexile_todo",
                ar_irregular: tab === "ar_irregular",
                deleted: tab === "deleted",
                grade: filterGrade || undefined,
                topic: filterTopic || undefined,
                ar_band: filterArBand || undefined,
                lexile_band: filterLexileBand || undefined,
                created_from: dateRange?.[0]?.format("YYYY-MM-DD"),
                created_to: dateRange?.[1]?.format("YYYY-MM-DD"),
                deleted_from: tab === "deleted" ? deletedRange?.[0]?.format("YYYY-MM-DD") : undefined,
                deleted_to: tab === "deleted" ? deletedRange?.[1]?.format("YYYY-MM-DD") : undefined,
              }}
            />
            <Button onClick={() => setImportOpen(true)}>Excel 批量导入</Button>
            <Button onClick={() => setMediaImportOpen(true)}>批量导入封面/音频</Button>
            <Button
              icon={<ScanOutlined />}
              onClick={() => {
                setScanCount(0);
                setScanLast("");
                setScanOpen(true);
              }}
            >
              扫码入库
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
              新书入库
            </Button>
          </>
        }
      />
      {/* 列表卡：工具条（标题 + 总数 + 批量操作）+ 搜索区 + 标签页 + 表格 + 分页 */}
      <ListCard
        title="图书列表"
        count={`共 ${countsFailed ? "—" : total} 条`}
        extra={
          tab === "deleted" ? (
            <DeletedBatchBar
              selectedIds={selectedRowKeys} canManage={canRestore}
              onDone={() => {
                setSelectedRowKeys([]);
                load(page);
              }}
            />
          ) : selectedRowKeys.length > 0 ? (
            <>
              <Button size="small" icon={<ArrowUpOutlined />} onClick={() => handleBatchToggle(1)}>
                批量上架 ({selectedRowKeys.length})
              </Button>
              <Button size="small" icon={<ArrowDownOutlined />} onClick={() => handleBatchToggle(0)}>
                批量下架 ({selectedRowKeys.length})
              </Button>
              <Popconfirm
                title={`确认删除选中的 ${selectedRowKeys.length} 条书目？`}
                description="移入「已删除」（可在该标签页恢复），已借出副本会阻止删除。"
                onConfirm={handleBatchDelete}
              >
                <Button size="small" danger icon={<DeleteOutlined />}>
                  批量删除 ({selectedRowKeys.length})
                </Button>
              </Popconfirm>
            </>
          ) : undefined
        }
        filter={
          <Space direction="vertical" size={8} style={{ width: "100%" }}>
            <BookSavedViews current={{ tab, keyword, grade: filterGrade, topic: filterTopic, arBand: filterArBand, lexileBand: filterLexileBand, dateRange, deletedRange }} onApply={(v) => { setTab(v.tab); setKeyword(v.keyword); setSearchValue(v.keyword); setFilterGrade(v.grade); setFilterTopic(v.topic); setFilterArBand(v.arBand); setFilterLexileBand(v.lexileBand); setDateRange(v.dateRange); setDeletedRange(v.deletedRange); setPage(1); }} />
            <Space wrap size={8}>
            <QualityChips
              tab={tab}
              counts={tabCounts}
              countsFailed={countsFailed}
              quizTarget={cfgNum(configs, "quiz_questions_per_book", 5)}
              onChange={(key) => {
                setTab(key);
                setPage(1);
              }}
            />
            <Input.Search
              placeholder="书名 / 作者 / ISBN / 编号"
              allowClear
              style={{ width: 240 }}
              value={searchValue}
              onChange={(e) => {
                const v = e.target.value;
                setSearchValue(v);
                if (v === "") {
                  doSearch("");
                }
              }}
              onSearch={doSearch}
              onClear={() => doSearch("")}
            />
            <Select
              allowClear
              placeholder="适读阶段"
              style={{ width: 170 }}
              value={filterGrade || undefined}
              onChange={(v) => {
                setFilterGrade(v ?? "");
                setPage(1);
              }}
              options={(difficulty?.grades ?? GRADE_OPTIONS.map((g) => g.value)).map((v) => ({
                value: v,
                label: v,
              }))}
            />
            <Select
              allowClear
              placeholder="主题"
              style={{ width: 140 }}
              value={filterTopic || undefined}
              onChange={(v) => {
                setFilterTopic(v ?? "");
                setPage(1);
              }}
              options={(difficulty?.topics ?? []).map((v) => ({ value: v, label: v }))}
            />
            <Select
              allowClear
              placeholder="AR 档位（精确）"
              style={{ width: 150 }}
              value={filterArBand || undefined}
              onChange={(v) => {
                setFilterArBand(v ?? "");
                setPage(1);
              }}
              options={(difficulty?.ar_bands ?? []).map((b) => ({ value: b.value, label: b.value }))}
            />
            <Select
              allowClear
              showSearch
              placeholder="蓝思档位（重叠）"
              style={{ width: 178 }}
              value={filterLexileBand || undefined}
              onChange={(v) => {
                setFilterLexileBand(v ?? "");
                setPage(1);
              }}
              options={(difficulty?.lexile_bands ?? []).map((b) => ({
                value: b.value,
                label: `${b.value}（${b.min}~${b.max}）`,
              }))}
            />
            <DatePicker.RangePicker style={{ width: 250 }}
              value={tab === "deleted" ? deletedRange : dateRange}
              placeholder={tab === "deleted" ? ["删除起", "删除止"] : ["录入起", "录入止"]}
              onChange={(v) => {
                if (tab === "deleted") setDeletedRange(v);
                else setDateRange(v);
                setPage(1);
              }} />
          </Space>
          </Space>
        }
        tabs={<PageTabs
          activeKey={["all", "on", "off", "deleted"].includes(tab) ? tab : "all"}
          onChange={(k) => {
            setTab(k);
            setPage(1);
          }}
          items={[
            { key: "all", label: `全部（${countsFailed ? "—" : (tabCounts.all ?? 0)}）` },
            { key: "on", label: `上架中（${countsFailed ? "—" : (tabCounts.on ?? 0)}）` },
            { key: "off", label: `已下架（${countsFailed ? "—" : (tabCounts.off ?? 0)}）` },
            { key: "deleted", label: `已删除（${countsFailed ? "—" : (tabCounts.deleted ?? 0)}）` },
          ]}
        />}
      >
        {batchErrors && (
          <div style={{ padding: "10px 14px", borderBottom: "1px solid var(--color-divider)" }}>
            <Typography.Text type="danger">批量操作部分失败明细：</Typography.Text>
            <div style={{ marginTop: 4, maxHeight: 200, overflow: "auto", background: "var(--color-bg-subtle)", border: "1px solid var(--color-border)", padding: 12, borderRadius: "var(--radius-base)" }}>
              {batchErrors.map((e, i) => (
                <div key={i} style={{ color: "var(--color-danger)", fontSize: 13 }}>{e}</div>
              ))}
            </div>
          </div>
        )}
        <div ref={tableWrapRef} style={{ display: "flex", flexDirection: "column", minWidth: 0 }}>
        {listError && (
          <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
            {listError} · 本次刷新失败：列表可能不是最新的（不代表馆藏为空）——请重试
            <Typography.Link onClick={() => load(page)} style={{ marginLeft: 8 }}>重试</Typography.Link>
          </Typography.Text>
        )}
        <Table<Book> locale={{ emptyText: listError ? null : <PaintEmpty character="bookworm" /> }}
          rowKey="id"
          loading={loading}
          dataSource={books}
          size="middle"
          pagination={false}
          scroll={{ x: "100%" }}
          onChange={(_pagination, _filters, sorter) => {
            const s = Array.isArray(sorter) ? sorter[0] : sorter;
            if (s && s.order && (s.field === "word_count" || s.field === "copy_count")) {
              setSortField(s.field as "word_count" | "copy_count");
              setSortOrder(s.order);
            } else {
              setSortField(null);
              setSortOrder(null);
            }
            setPage(1);
          }}
          rowSelection={{
            selectedRowKeys,
            onChange: (keys) => setSelectedRowKeys(keys as number[]),
            preserveSelectedRowKeys: true,
          }}
          columns={[
          { title: "书名", dataIndex: "title", width: 160, ellipsis: true, render: (t: string, r) => (
            <a onClick={() => window.open(`/books/${r.id}`, "_self")}>{t}</a>
          ) },
          { title: "作者", dataIndex: "author", width: 130, ellipsis: true },
          { title: "ISBN / 编号", key: "code", width: 120, render: (_, r) => (
            <Typography.Text code style={{ fontSize: 12 }}>{r.isbn ?? r.internal_code}</Typography.Text>
          ) },
          {
            title: "AR",
            key: "ar_range",
            width: 78,
            render: (_, r) => <ArRangeCell book={r} />,
          },
          {
            title: "蓝思值",
            dataIndex: "lexile",
            width: 106,
            render: (_, r) => <LexileValueCell book={r} />,
          },
          {
            title: "蓝思状态",
            key: "lexile_state",
            width: 84,
            render: (_, r) => <LexileStateCell book={r} />,
          },
          {
            title: "词数", dataIndex: "word_count", width: 68,
            sorter: true,
            sortOrder: sortField === "word_count" ? (sortOrder ?? null) : null,
            render: (v: number) => v.toLocaleString(),
          },
          {
            title: "副本", dataIndex: "copy_count", width: 68,
            sorter: true,
            sortOrder: sortField === "copy_count" ? (sortOrder ?? null) : null,
          },
          {
            title: "素材", key: "assets", width: 116,
            render: (_, r) => (
              <Space size={4}>
                <Tooltip title={r.cover_path ? "封面已传" : "封面未传"}>
                  <span className={`asset-chip${r.cover_path ? " asset-chip--on" : ""}`}>封</span>
                </Tooltip>
                <Tooltip title={r.audio_path ? "音频已传" : "音频未传"}>
                  <span className={`asset-chip${r.audio_path ? " asset-chip--on" : ""}`}>音</span>
                </Tooltip>
                <Tooltip title={`测验题 ${r.question_count} 道`}>
                  <span className={`asset-chip${r.question_count > 0 ? " asset-chip--on" : ""}`}>
                    题{r.question_count}
                  </span>
                </Tooltip>
              </Space>
            ),
          },
          {
            title: "状态", dataIndex: "status", width: 80,
            render: (s: number) => (s === 1 ? <Tag color="green">上架</Tag> : <Tag>下架</Tag>),
          },
          {
            // 批 266（甲方 2026-12-09）：录入时间 = books.create_time（后端 BookResponse 下发）
            title: "录入时间", dataIndex: "create_time", width: 118,
            render: (v: string) => (v ? dayjs(v).format("YYYY-MM-DD") : "—"),
          },
          ...(tab === "deleted"
            ? [{
                // 批 275：删除时间（历史行由迁移按 update_time 回填，近似值）
                title: "删除时间", dataIndex: "deleted_at", width: 118,
                render: (v: string) => (v ? dayjs(v).format("YYYY-MM-DD") : "—"),
              }]
            : []),
          {
            // 固定在右侧：表格列多时横向滚动，操作列永远可见（否则右边缘被裁一半）
            title: "操作", key: "op", width: 168, fixed: "right" as const,
            render: (_, r) => (
              <BookRowActions
                tab={tab}
                book={r}
                canRestore={canRestore}
                onDone={() => load(page)}
                onPurge={setPurgeTarget}
              />
            ),
          },
        ]}
      />
          <PaintHScrollbar target={tableContent} />
        </div>
        <PaintPagination current={page} pageSize={pageSize} total={total} onChange={onPageChange} />
      </ListCard>
      {/* 第一百九十五批：连续扫码入库（批 289 抽成组件 + 已在馆 ISBN 需确认） */}
      <ScanInboundDrawer
        open={scanOpen}
        onClose={() => setScanOpen(false)}
        onScan={scanInbound}
        scanCount={scanCount}
        scanLast={scanLast}
        scanBusy={scanBusy}
      />
      <Modal
        title="新书入库"
        open={createOpen}
        afterOpenChange={(open) => {
          // 第一百九十七批：打开即聚焦 ISBN，扫码枪直接扫；带着 ISBN 进来（扫码入库转新书）
          // 则把焦点交给书名，避免再扫一次把 ISBN 覆盖掉。
          if (!open) return;
          const hasIsbn = Boolean(form.getFieldValue("isbn"));
          setTimeout(() => {
            if (hasIsbn) titleRef.current?.focus();
            else isbnRef.current?.focus();
          }, 60);
        }}
        onOk={submitCreate}
        onCancel={() => {
          if (form.isFieldsTouched()) {
            Modal.confirm({
              title: "有未保存的修改",
              content: "确定放弃当前编辑内容？",
              okText: "放弃修改",
              okButtonProps: { danger: true },
              cancelText: "继续编辑",
              onOk: () => {
                setCreateOpen(false);
                form.resetFields();
              },
            });
          } else {
            setCreateOpen(false);
          }
        }}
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

      <Modal
        title="Excel 批量导入"
        open={importOpen}
        footer={null}
        onCancel={() => {
          setImportOpen(false);
          setImportResult(null);
        }}
        destroyOnHidden
      >
        <Typography.Paragraph type="secondary">
          列顺序：ISBN、书名、作者、AR 值、总词数、主题、适读阶段、副本数量。
          同 ISBN 再次导入 = 增加副本；错误行不影响其他行。
        </Typography.Paragraph>
        <Upload.Dragger
          accept=".xlsx,.xls"
          maxCount={1}
          showUploadList={false}
          disabled={importing}
          customRequest={async ({ file, onSuccess, onError }) => {
            setImporting(true);
            try {
              const result = await apiImportBooks(file as File);
              setImportResult(result);
              if (page === 1) load(1);
              else setPage(1);
              onSuccess?.(result);
            } catch (e) {
              message.error(e instanceof Error ? e.message : "导入失败");
              onError?.(e as Error);
            } finally {
              setImporting(false);
            }
          }}
        >
          <p className="ant-upload-drag-icon"><InboxOutlined /></p>
          <p className="ant-upload-text">{importing ? "导入中，请稍候…" : "点击或拖拽 Excel 文件到此处"}</p>
        </Upload.Dragger>
        {importResult && (
          <div style={{ marginTop: 16 }}>
            <Typography.Text>
              共 {importResult.total_rows} 行：成功 {importResult.success_count}，失败 {importResult.failed_count}
            </Typography.Text>
            {importResult.errors.length > 0 && (
              <div style={{ marginTop: 8, maxHeight: 200, overflow: "auto", background: "var(--color-bg-subtle)", border: "1px solid var(--color-border)", padding: 12, borderRadius: 12 }}>
                {importResult.errors.map((e, i) => (
                  <div key={i} style={{ color: "var(--color-danger)", fontSize: 13 }}>{e}</div>
                ))}
              </div>
            )}
          </div>
        )}
      </Modal>
      {inherited.length > 0 && (
        <InheritedCopiesModal
          copies={inherited}
          onClose={() => setInherited([])}
          onDone={() => load(page)}
        />
      )}
      <MediaImportModal
        open={mediaImportOpen}
        onClose={() => setMediaImportOpen(false)}
        onDone={() => load(1)}
      />
      <PurgeModal book={purgeTarget} onClose={() => setPurgeTarget(null)} onDone={() => load(page)} />
    </>
  );
}
