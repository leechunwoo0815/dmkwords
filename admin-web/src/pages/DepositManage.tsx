import ListCard from "../components/ListCard";
import PageHead from "../components/PageHead";
import PaintEmpty from "../components/PaintEmpty";
import { cfgNum, money, useConfigs } from "../hooks/useConfigs";
import PaintPagination from "../components/PaintPagination";
import { useCallback, useEffect, useRef, useState } from "react";
import { DownloadOutlined } from "@ant-design/icons";
import {
  App as AntdApp,
  Button,
  Drawer,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";

import {
  apiCreateDepositOrder,
  apiCreateSupplementOrder,
  apiDeductDeposit,
  apiExportDepositLedgers,
  apiGetDepositLedgers,
  apiListDeposits,
  apiReissueDepositRefund,
  type Deposit,
  type DepositLedger,
} from "../api/deposits";
import { apiBorrowRecords } from "../api/circulation";
import { apiListChildren } from "../api/members";
import { useAuth } from "../auth";
import { usePaintPagination } from "../hooks/usePaintPagination";
import { PaintHScrollbar } from "../components/PaintHScrollbar";

const STATUS_LABEL: Record<string, string> = {
  unpaid: "未缴纳", paid: "已缴纳",
  partially_deducted: "部分扣除", fully_deducted: "全部扣除",
  refunding: "退款中", refunded: "已退款",
};
const STATUS_COLOR: Record<string, string> = {
  unpaid: "default", paid: "green",
  partially_deducted: "orange", fully_deducted: "red",
  refunding: "blue", refunded: "default",
};
const ENTRY_LABEL: Record<string, string> = {
  pay: "缴纳", deduct: "赔偿扣除", supplement: "补缴", refund: "退款",
};

export default function DepositManage() {
  const { configs, failed: configsFailed } = useConfigs();
  const { user } = useAuth();
  // X-03（2026-12-10）：押金退款被拒/终态后重新发起——后端仅超管，前端不制造必然 403 的入口
  const canReissue = user?.role === "superadmin";
  const { message } = AntdApp.useApp();
  const [deposits, setDeposits] = useState<Deposit[]>([]);
  const [total, setTotal] = useState(0);
  const { page, pageSize, setPage, onChange: onPageChange } = usePaintPagination();
  const [status, setStatus] = useState<string | undefined>();
  const [keyword, setKeyword] = useState("");
  // 批 290A（P0-12 / S692）：独立孩子选择器（同名孩子可按 child_id 精确区分），列表与导出共用
  const [childId, setChildId] = useState<number | undefined>();
  const [childLabel, setChildLabel] = useState("");
  const [childOptions, setChildOptions] = useState<{ value: number; label: string }[]>([]);
  const [childSearching, setChildSearching] = useState(false);
  const childSearchSeq = useRef(0);
  const childSearchTimer = useRef<number>();
  const searchChild = (kw: string) => {
    window.clearTimeout(childSearchTimer.current);
    const term = kw.trim();
    childSearchTimer.current = window.setTimeout(() => {
      const seq = ++childSearchSeq.current;
      setChildSearching(true);
      apiListChildren({ page: 1, page_size: 10, keyword: term || undefined })
        .then((r) => {
          if (seq !== childSearchSeq.current) return;
          setChildOptions(
            (r.items ?? []).map((c) => ({
              value: c.id,
              label: `${c.name}（${c.parent_name ?? ""} ${c.parent_phone ?? ""}）`,
            })),
          );
        })
        .catch(() => { // A1-ok: 孩子联想下拉候选失败只清空候选，不阻塞押金列表与导出，用户可重输重试
          if (seq === childSearchSeq.current) setChildOptions([]);
        })
        .finally(() => {
          if (seq === childSearchSeq.current) setChildSearching(false);
        });
    }, 300);
  };
  useEffect(() => {
    searchChild("");
    return () => window.clearTimeout(childSearchTimer.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const childSelectOptions =
    childId && !childOptions.some((o) => o.value === childId)
      ? [{ value: childId, label: childLabel || `孩子 #${childId}` }, ...childOptions]
      : childOptions;
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);
  // P2-62：列表取数失败标记（空表会骗人——运营以为"没有押金记录"）
  const [listError, setListError] = useState("");
  // B8（2026-10-28）：建单请求在途时禁用按钮——双击会各发一次（服务端在途闸会拦，但界面出错误 toast）
  const [creatingId, setCreatingId] = useState<number | null>(null);
  const [ledgerChild, setLedgerChild] = useState<Deposit | null>(null);
  const [ledgers, setLedgers] = useState<DepositLedger[]>([]);
  // P1-7（第九轮审查）：流水取数失败标记——原先失败时抽屉里留着**上一个孩子**的流水
  // （`await` 抛错后 setLedgers 没执行，旧数据原样在），且失败后显示「暂无流水」也是在说谎
  const [ledgerError, setLedgerError] = useState("");
  const [deductChild, setDeductChild] = useState<Deposit | null>(null);
  // B6（2026-10-31 第一百五十二批）：赔偿登记 in-flight 防重——antd 普通 Modal 的 OkBtn
  // 不做 promise→loading（那是 ConfirmDialog 专属），异步 onOk 期间可再点 → 双击双扣
  // （后端无幂等键）。守卫在首个 await 前置位才关得住双击窗口。
  const deductInFlight = useRef(false);
  // B1-5 幂等键：一次提交意图一个 key，成功后清空
  const deductRequestId = useRef<string>("");
  const [deductForm] = Form.useForm();
  const [deductCopies, setDeductCopies] = useState<{ value: number; label: string }[]>([]);
  const [deductCopiesLoading, setDeductCopiesLoading] = useState(false);
  const deductCopySeq = useRef(0);
  const [reissueChild, setReissueChild] = useState<Deposit | null>(null);
  const [reissueReason, setReissueReason] = useState("");
  const [reissueBusy, setReissueBusy] = useState(false);

  const doReissue = async () => {
    if (!reissueChild) return;
    const reason = reissueReason.trim();
    if (reason.length < 2) {
      message.warning("请填写重新发起原因（至少 2 个字，进审计）");
      return;
    }
    setReissueBusy(true);
    try {
      const rr = await apiReissueDepositRefund(reissueChild.child_id, reason);
      message.success(
        `已重新发起押金退款（单号 #${rr.id}，￥${Number(rr.amount).toLocaleString()}）；请到退款中心执行`,
      );
      setReissueChild(null);
      setReissueReason("");
      load(page);
    } catch (e) {
      message.error(e instanceof Error ? e.message : "重新发起失败");
    } finally {
      setReissueBusy(false);
    }
  };

  const load = useCallback(
    (targetPage: number) => {
      setLoading(true);
      setListError("");
      apiListDeposits({
        page: targetPage,
        page_size: pageSize,
        status,
        keyword: keyword || undefined,
        child_id: childId,
      })
        .then((r) => { setDeposits(r.items ?? []); setTotal(r.total); })
        .catch((e: Error) => { message.error(e.message); setDeposits([]); setListError(e.message); })
        .finally(() => setLoading(false));
    },
    [status, keyword, childId, pageSize, message]
  );

  useEffect(() => { load(page); }, [load, page]);

  const openLedgers = async (dep: Deposit) => {
    setLedgerChild(dep);
    setLedgers([]); // P1-7：先清空——否则抽屉在取数期间（或失败后）显示的是**上一个孩子**的流水
    setLedgerError("");
    try {
      setLedgers(await apiGetDepositLedgers(dep.child_id));
    } catch (e) {
      const msg = e instanceof Error ? e.message : "流水加载失败";
      setLedgerError(msg);
      message.error(msg);
    }
  };

  const openDeduct = (r: Deposit) => {
    deductForm.resetFields();
    deductRequestId.current = "";
    setDeductChild(r);
    setDeductCopies([]);
    setDeductCopiesLoading(true);
    const seq = ++deductCopySeq.current;
    apiBorrowRecords({ child_id: r.child_id, page_size: 100 })
      .then((res) => {
        if (seq !== deductCopySeq.current) return;
        const seen = new Set<number>();
        const opts = (res.items ?? [])
          .filter((it) => {
            if (seen.has(it.copy_id)) return false;
            seen.add(it.copy_id);
            return true;
          })
          .map((it) => ({
            value: it.copy_id,
            label: `${it.copy_code} · ${it.book_title}（${
              it.status === "active"
                ? "借出中"
                : it.status === "overdue"
                  ? "逾期"
                  : it.status === "lost"
                    ? "遗失"
                    : "已归还"
            }）`,
          }));
        setDeductCopies(opts);
      })
      // A1-ok: 关联副本下拉为可选审计关联，加载失败不阻塞赔偿登记，留空仍可提交
      .catch(() => {
        if (seq === deductCopySeq.current) setDeductCopies([]);
      })
      .finally(() => {
        if (seq === deductCopySeq.current) setDeductCopiesLoading(false);
      });
  };

  const closeDeduct = () => {
    deductCopySeq.current += 1;
    setDeductChild(null);
    setDeductCopiesLoading(false);
  };

  const exportLedgers = async () => {
    if (exporting) return;
    setExporting(true);
    try {
      await apiExportDepositLedgers({
        keyword: keyword || undefined,
        child_id: childId,
        status: status || undefined,
      });
      message.success("已导出押金台账（含监护人可读版）");
    } catch (e) {
      message.error(e instanceof Error ? e.message : "导出失败");
    } finally {
      setExporting(false);
    }
  };

  return (
    <>
      <PageHead
        title="押金与赔偿"
        desc={`押金按孩子独立（当前配置 ${money(cfgNum(configs, "deposit_amount", 1200))} 元/人）；「初始标准额」列为账户初始实缴金额；遗失损坏按原价赔偿、优先扣本人押金；不足部分记「待结清」并持续提醒。`}
        extra={
          <Button icon={<DownloadOutlined />} loading={exporting} onClick={() => void exportLedgers()}>
            导出押金台账
          </Button>
        }
      />
      {/* P2-55：配置没取到时金额是**默认值**——如实提示，别让运营照默认值办事 */}
      {configsFailed && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 12 }}>
          价格配置未取到：上方金额按默认值展示，可能与实际收费不一致——请刷新或到「系统配置」确认。
        </Typography.Text>
      )}

      <ListCard
        title="押金台账"
        count={`共 ${total} 条`}
        filter={
          <Space wrap>
            <Select
              showSearch
              allowClear
              loading={childSearching}
              placeholder="按孩子筛选（姓名/家长/手机号）"
              style={{ width: 250 }}
              value={childId}
              filterOption={false}
              onSearch={searchChild}
              onChange={(v) => {
                setChildId(v);
                setChildLabel(v ? (childSelectOptions.find((o) => o.value === v)?.label ?? "") : "");
                setPage(1);
              }}
              options={childSelectOptions}
            />
            <Input.Search
              placeholder="孩子姓名" allowClear style={{ width: 200 }}
              onSearch={(v) => { setKeyword(v); setPage(1); }}
            />
            <Select
              placeholder="押金状态" style={{ width: 130 }} value={status}
              onChange={(v) => { setStatus(v); setPage(1); }}
              // R9 sweep：押金状态筛选补显式「全部」（A4 口径，替 allowClear）
              options={[{ value: "", label: "全部" },
                ...Object.entries(STATUS_LABEL).map(([value, label]) => ({ value, label }))]}
            />
          </Space>
        }
      >

      {/* P2-62：取数失败**不许**渲染成空表（运营会以为"没有押金记录"） */}
      {listError && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {listError} · 列表未加载，不代表没有记录——请重试
          <Typography.Link onClick={() => load(page)} style={{ marginLeft: 8 }}>重试</Typography.Link>
        </Typography.Text>
      )}
      <Table<Deposit> locale={{ emptyText: listError ? null : <PaintEmpty character="cat" /> }}
        rowKey="id" loading={loading} dataSource={deposits} size="middle"
        pagination={false}
        columns={[
          { title: "孩子", dataIndex: "child_name", width: 110 },
          { title: "押金状态", dataIndex: "status", width: 110, render: (s: string) => <Tag color={STATUS_COLOR[s]}>{STATUS_LABEL[s] ?? s}</Tag> },
          { title: "可用余额", dataIndex: "available_amount", width: 110, render: (v: string) => <Typography.Text strong>￥{Number(v).toLocaleString()}</Typography.Text> },
          { title: "初始标准额", dataIndex: "amount", width: 110, render: (v: string) => `￥${Number(v).toLocaleString()}` },
          { title: "累计扣除", dataIndex: "deducted_amount", width: 100, render: (v: string) => `￥${Number(v).toLocaleString()}` },
          { title: "累计补缴", dataIndex: "supplemented_total", width: 100, render: (v: string) => `￥${Number(v).toLocaleString()}` },
          {
            title: "待结清", dataIndex: "unpaid_balance", width: 100,
            render: (v: string) => (Number(v) > 0 ? <Tag color="red">￥{Number(v).toLocaleString()}</Tag> : "—"),
          },
          {
            title: "操作", key: "op", fixed: "right" as const, width: 230,
            render: (_, r) => (
              <Space>
                {r.status === "unpaid" && (
                  <Button type="link" size="small" loading={creatingId === r.child_id}
                    disabled={creatingId !== null} onClick={async () => {
                    // P1-7：原先无 catch——接口挂掉时 promise 静默 reject，运营看到的是"点了没反应"
                    setCreatingId(r.child_id);
                    try {
                      const order = await apiCreateDepositOrder(r.child_id);
                      message.success(`押金订单已创建（￥${Number(order.amount).toLocaleString()}），请到「会员管理 → 订单」确认收款`);
                    } catch (e) {
                      message.error(e instanceof Error ? e.message : "创建押金订单失败");
                    } finally {
                      setCreatingId(null);
                    }
                  }}>缴押金</Button>
                )}
                {(r.status === "partially_deducted" || r.status === "fully_deducted") && (
                  <Button type="link" size="small" loading={creatingId === r.child_id}
                    disabled={creatingId !== null} onClick={async () => {
                    setCreatingId(r.child_id);
                    try {
                      const order = await apiCreateSupplementOrder(r.child_id);
                      message.success(`补缴订单已创建（￥${Number(order.amount).toLocaleString()}），确认收款后恢复全额`);
                    } catch (e) {
                      message.error(e instanceof Error ? e.message : "创建补缴订单失败");
                    } finally {
                      setCreatingId(null);
                    }
                  }}>补缴</Button>
                )}
                {(r.status === "paid" || r.status === "partially_deducted") && (
                  <Button type="link" size="small" onClick={() => openDeduct(r)}>
                    赔偿登记
                  </Button>
                )}
                {/* X-03：退款被拒/终态后重新发起（超管；有可退余额） */}
                {canReissue &&
                  (r.status === "paid" || r.status === "partially_deducted") &&
                  Number(r.available_amount) > 0 && (
                    <Button
                      type="link"
                      size="small"
                      onClick={() => {
                        setReissueReason("");
                        setReissueChild(r);
                      }}
                    >
                      重新发起退款
                    </Button>
                  )}
                <Button type="link" size="small" onClick={() => openLedgers(r)}>流水</Button>
              </Space>
            ),
          },
        ]}
       scroll={{ x: "max-content" }}/>
          <PaintHScrollbar auto />
        <PaintPagination current={page} pageSize={pageSize} total={total} onChange={onPageChange} />
      </ListCard>

      <Drawer
        title={`押金流水 — ${ledgerChild?.child_name ?? ""}`}
        open={ledgerChild !== null} onClose={() => setLedgerChild(null)} width={480}
      >
        {ledgerError ? (
          // P1-7：失败要说"未加载"，不能说"暂无"（同列表侧的 listError 口径）
          <Typography.Text type="warning" style={{ display: "block" }}>
            {ledgerError} · 流水未加载，不代表没有记录——请重试
            <Typography.Link
              onClick={() => ledgerChild && openLedgers(ledgerChild)}
              style={{ marginLeft: 8 }}
            >
              重试
            </Typography.Link>
          </Typography.Text>
        ) : ledgers.length === 0 ? (
          <Typography.Text type="secondary">暂无流水</Typography.Text>
        ) : (
          ledgers.map((l) => (
            <div key={l.id} style={{ padding: "10px 0", borderBottom: "1px dashed var(--color-border)" }}>
              <div style={{ display: "flex", justifyContent: "space-between" }}>
                <Tag color={l.entry_type === "deduct" ? "red" : l.entry_type === "pay" || l.entry_type === "supplement" ? "green" : "default"}>
                  {ENTRY_LABEL[l.entry_type] ?? l.entry_type}
                </Tag>
                <Typography.Text strong>￥{Number(l.amount).toLocaleString()}</Typography.Text>
              </div>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {l.reason} · 余额 ￥{Number(l.balance_after).toLocaleString()} · {l.create_time?.slice(0, 16)}
              </Typography.Text>
            </div>
          ))
        )}
      </Drawer>

      <Modal
        title={`赔偿登记 — ${deductChild?.child_name ?? ""}（可用余额 ￥${deductChild ? Number(deductChild.available_amount).toLocaleString() : 0}）`}
        open={deductChild !== null} okText="登记赔偿" cancelText="取消" destroyOnHidden
        onOk={async () => {
          if (!deductChild || deductInFlight.current) return;
          deductInFlight.current = true;
          // 同一次提交意图固定一个幂等键：重试沿用，成功后清空（下次登记是新的意图）
          if (!deductRequestId.current) {
            deductRequestId.current =
              typeof crypto !== "undefined" && "randomUUID" in crypto
                ? crypto.randomUUID()
                : `deduct-${Date.now()}-${Math.random().toString(16).slice(2)}`;
          }
          try {
            const v = await deductForm.validateFields();
            try {
              // B1-5：带幂等键——双击/超时重试不会扣两次钱（键在"这一次提交意图"内固定）
              const dep = await apiDeductDeposit(deductChild.child_id, {
                amount: String(v.amount),
                reason: v.reason,
                copy_id: v.copy_id ?? undefined,
                client_request_id: deductRequestId.current,
              });
              deductRequestId.current = "";
              message.success(`已扣除 ￥${v.amount.toLocaleString()}${Number(dep.unpaid_balance) > 0 ? `，待结清 ￥${Number(dep.unpaid_balance).toLocaleString()}` : ""}`);
              closeDeduct();
              load(page);
            } catch (e) {
              message.error(e instanceof Error ? e.message : "登记失败");
            }
          } finally {
            deductInFlight.current = false;
          }
        }}
        onCancel={closeDeduct}
      >
        <Typography.Paragraph type="secondary">
          请先与家长线下协商确定赔偿；登记后从该孩子的押金可用余额中扣除。
        </Typography.Paragraph>
        <Form form={deductForm} layout="vertical">
          <Form.Item name="amount" label="赔偿金额（元）" rules={[{ required: true }]}>
            <InputNumber min={0.01} precision={2} style={{ width: 200 }} placeholder="按图书原价" />
          </Form.Item>
          <Form.Item name="reason" label="事由（留痕）" rules={[{ required: true }]}>
            <Input.TextArea rows={2} placeholder="如：遗失《Dog Man》按原价赔偿" />
          </Form.Item>
          <Form.Item name="copy_id" label="关联副本（可选，便于追责）">
            <Select
              allowClear
              loading={deductCopiesLoading}
              placeholder={deductCopiesLoading ? "加载该孩子借阅副本中…" : "选择副本（可不选）"}
              options={deductCopies}
              style={{ width: "100%" }}
            />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="重新发起押金退款"
        open={reissueChild !== null}
        okText="确认发起"
        cancelText="取消"
        okButtonProps={{ danger: true, loading: reissueBusy }}
        onOk={() => void doReissue()}
        onCancel={() => {
          setReissueChild(null);
          setReissueReason("");
        }}
        destroyOnHidden
      >
        <Typography.Paragraph type="warning">
          仅用于押金退款被拒/终态后重新发起：会新建一张待执行押金退款单，并把押金置为「退款中」。
          已有进行中的押金退款单时后端会拒绝。
        </Typography.Paragraph>
        {reissueChild && (
          <Typography.Paragraph>
            {reissueChild.child_name} · 可退余额 ￥
            {Number(reissueChild.available_amount).toLocaleString()}
          </Typography.Paragraph>
        )}
        <Input.TextArea
          rows={3}
          maxLength={200}
          showCount
          value={reissueReason}
          onChange={(e) => setReissueReason(e.target.value)}
          placeholder="填写重新发起原因（至少 2 个字，进审计）"
        />
      </Modal>
    </>
  );
}
