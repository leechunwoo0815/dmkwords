import { useCallback, useEffect, useState } from "react";
import {
  App as AntdApp,
  Button,
  DatePicker,
  Input,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { DownloadOutlined } from "@ant-design/icons";
import dayjs, { type Dayjs } from "dayjs";
import ListCard from "../components/ListCard";
import PageHead from "../components/PageHead";

import PaintEmpty from "../components/PaintEmpty";
import PaintPagination from "../components/PaintPagination";

import { apiExportAuditLogs, apiListAuditLogs, type AuditLog } from "../api/admin";
import { usePaintPagination } from "../hooks/usePaintPagination";
import { PaintHScrollbar } from "../components/PaintHScrollbar";
import { fmtDateTime } from "../utils/datetime";

// P3 管理端族（2026-10-22 第一百一十二批）：原先只列 2 项（login / config.update），
// 后端实际写入 **67 个 action**（`publish_audit(action="…")` 字面量实测去重）→ 其余既**筛不出来**、
// 场景列还显示**裸英文**。本表与后端**逐一对齐**；新增 action 必须同步这里
// （守护用例 `tests/unit/test_audit8_p3_admin_labels_20261022.py` 钉住"后端 ⊆ 前端"）。
const ACTION_LABEL: Record<string, string> = {
  "login": "登录",
  "login_failed": "登录失败",
  "config.update": "配置变更",
  "config.reset": "配置恢复默认",
  "activity.cancel": "取消活动",
  "activity.cover": "活动封面",
  "activity.create": "创建活动",
  "activity.detail_blocks": "活动图文块",
  "activity.detail_image": "活动详情图",
  "activity.refund_review": "活动退款审核",
  "activity.signin": "活动签到",
  "activity.update": "编辑活动",
  "admin_notification.handle": "待办销项",
  "book.add_copies": "新增副本",
  "book.ar_band_fix": "AR 档位修正",
  "book.audio": "书目音频",
  "book.batch_toggle_status": "图书批量上下架",
  "book.cover": "书目封面",
  "book.create": "创建书目",
  "book.delete": "删除书目",
  "book.restore": "书目恢复",
  "book.import": "图书批量导入",
  "book.export": "图书导出",
  "book.purge": "永久删除书目",
  "book.purge_batch": "批量永久删除书目",
  "book.toggle_status": "书目上下架",
  "book.update": "编辑书目",
  "operation_slot.update": "运营位配置",
  "child.create": "建档孩子",
  "child.delete": "删除孩子",
  "child.restore": "恢复删除孩子",
  "child.archive": "归档孩子档案",
  "saved_view.create": "保存筛选视图",
  "saved_view.update": "更新筛选视图",
  "saved_view.delete": "删除筛选视图",
  "child.unarchive": "恢复归档孩子",
  "child.export_incomplete": "导出资料待补名单",
  "child.evaluate_approve": "评估通过（转正）",
  "child.mark_pending_evaluation": "置待评估",
  "child.update_profile": "编辑孩子档案",
  "child.member_expire": "会员到期自动落库",
  "circle.admin_like": "阅读圈点赞",
  "circle.admin_unlike": "阅读圈取消赞",
  "circle.delete_post": "删帖",
  "circle.pin": "置顶帖",
  "circle.unpin": "取消置顶",
  "circle.image_cleanup": "阅读圈卡片图清理",
  "circulation.borrow": "借书",
  "borrow.remind": "馆员催还",
  "borrow.overdue_mark": "逾期自动标记",
  "circulation.copy_unavailable_with_active_reservation": "副本不可用（有在用预约）",
  "circulation.renew": "续借",
  "circulation.reservation_settle_failed": "预约善后失败（需人工跟进）",
  "circulation.return": "还书",
  "copy.report_damage": "副本报损",
  "copy.status": "副本状态变更",
  "copy.void": "作废副本",
  "dead_letter.handle": "死信销项",
  "deposit.create_order": "创建押金单",
  "deposit.deduct": "押金扣除（赔偿）",
  "deposit.ledger_export": "导出押金台账",
  "deposit.pay": "押金收款确认",
  "deposit.refund_overdraft": "押金超额退款",
  "deposit.supplement_order": "创建补缴单",
  "growth.level_recalc": "等级重算",
  "growth.milestone_check": "里程碑检查",
  "growth.points_adjust": "积分调整",
  "growth.report_generate": "生成报告",
  "media.purge": "回收站清空",
  "media.purge_expired": "回收站到期清除",
  "media.restore": "媒体还原",
  "media.tmp_clean": "清理音频转码临时文件",
  "media.trash": "媒体移入回收站",
  "member.transition_rejected": "会员状态转移被拒",
  "notification.toggle_read": "消息已读切换",
  "observation.report_upload": "评估报告上传",
  "order.cancel": "取消订单",
  "order.confirm_payment": "确认收款",
  "order.create": "创建订单",
  "order.payment_callback": "支付回调",
  "order.refund_apply": "发起退款申请",
  "order.voucher": "上传收款凭证",
  "parent.create": "建档家长",
  "parent.delete": "删除家长",
  "parent.update": "编辑家长",
  "payment.anomaly": "支付异常留痕",
  "quiz.attempts_reset": "重置测验机会",
  "quiz.create": "创建测验",
  "quiz.delete": "删除测验",
  "quiz.toggle": "测验启停",
  "quiz.update": "编辑测验",
  "refund.execute": "执行退款",
  "refund.gateway_queried": "退款查单",
  "refund.gateway_query_failed": "退款查单失败",
  "refund.gateway_submitted": "退款提交网关",
  "refund.gateway_unknown": "退款网关结果未知",
  "refund.notify_state_skipped": "退款通知跳过",
  "refund.query_amount_mismatch": "退款查单金额不符",
  "refund.query_stale_result": "退款查单结果未采用（已换号）",
  "refund.notify_stale_ignored": "退款通知单号不符（已忽略）",
  "refund.submit_stale_ignored": "退款提交响应迟到（未采用）",
  "refund.query_amount_missing": "退款查单缺金额",
  "refund.review": "退款审核",
  "security.login_alert": "登录失败告警",
  "reservation.copy_switched": "预约改锁副本",
  "reservation.copy_unavailable_exception": "预约转异常",
  "reservation.cancel": "取消预约",
  "reservation.expire": "预约超时释放",
  "staff.create": "新建后台账号",
  "staff.reset_password": "重置密码",
  "staff.status": "启停账号",
  "staff.update": "编辑账号",
  "task.manual_run": "手动执行任务",
  "task_log.purge": "任务日志保留期清理",
  "transfer.annual_fee_no_refund": "转让年费不退留痕",
  "transfer.approve": "转让审核通过",
  "withdrawal.approve": "退会审核通过",
  "audit.export": "导出审计日志",
  "dashboard.export": "导出经营看板",
  "circulation.record_export": "导出借还记录",
  "deposit_refund.reissue": "重新发起押金退款",
  "refund.abandon": "废弃退款单",
  "notification.export_admin": "导出通知记录",
};

const ACTION_COLOR: Record<string, string> = {
  login: "default",
  "config.update": "blue",
  "config.reset": "blue",
  // 资金族红、状态机紫、内容族绿、系统族灰（只影响观感，未知 action 走 default）
  "deposit.pay": "red", "deposit.deduct": "red", "deposit.supplement_order": "red",
  "deposit.create_order": "red",
  "order.confirm_payment": "red", "order.payment_callback": "red", "refund.execute": "red",
  "refund.review": "red", "order.refund_apply": "red", "activity.refund_review": "red",
  "refund.abandon": "red", "deposit_refund.reissue": "orange",
  "withdrawal.approve": "purple", "transfer.approve": "purple", "child.evaluate_approve": "purple",
  "activity.signin": "green", "circle.pin": "green", "circle.delete_post": "green",
  // R11-07：catalog 封装层 `_audit` 的动作（book/copy/quiz）此前没有标签也没有颜色
  "book.create": "green", "book.update": "green", "book.delete": "green",
  "book.toggle_status": "green", "book.batch_toggle_status": "green", "book.add_copies": "green",
  "book.cover": "green", "book.audio": "green",
  "book.export": "gray", "book.purge": "red", "order.export": "gray", "book.purge_batch": "red",
  "deposit.ledger_export": "gray",
  "child.archive": "orange", "child.unarchive": "green",
  "child.export_incomplete": "gray",
  "child.member_expire": "orange", "borrow.overdue_mark": "orange",
  "reservation.expire": "orange",
  "saved_view.create": "gray", "saved_view.update": "gray", "saved_view.delete": "gray",
  "copy.status": "green", "copy.report_damage": "green", "copy.void": "red",
  "quiz.create": "green", "quiz.update": "green", "quiz.toggle": "green", "quiz.delete": "green",
  "media.tmp_clean": "gray", "media.trash": "gray", "media.purge": "gray", "media.restore": "gray",
  "media.purge_expired": "gray", "circle.image_cleanup": "gray", "task_log.purge": "gray",
};

// 对象类型同样与后端 `target_type="…"` 对齐（实测 21 个）
const TARGET_LABEL: Record<string, string> = {
  "activity": "活动",
  "admin_notification": "待办事项",
  "admin_user": "后台账号",
  "audit_log": "审计日志",
  "dashboard": "经营看板",
  "notifications": "通知记录",
  "book": "书目",
  "book_copy": "副本",
  "borrow": "借阅记录",
  "borrow_record": "借阅记录",
  "child": "孩子",
  "circle_post": "阅读圈帖子",
  "config": "配置",
  "dead_letter": "事件死信",
  "deposit": "押金账户",
  "enrollment": "活动报名",
  "media": "媒体文件",
  "notification": "站内消息",
  "operation_slot": "运营位",
  "order": "订单",
  "parent": "家长",
  "refund_request": "退款单",
  "reservation": "预约",
  "security": "安全",
  "saved_view": "筛选视图",
  "system_config": "系统配置",
  "task": "定时任务",
  "transfer": "转让申请",
};

/** detail JSON → 人话（配置变更渲染为「旧值 → 新值」） */
function renderDetail(log: AuditLog): string {
  if (log.action === "config.update" || log.action === "config.reset") {
    try {
      const d = JSON.parse(log.detail) as { old?: string; new?: string };
      const oldV = d.old === "true" ? "开启" : d.old === "false" ? "关闭" : d.old;
      const newV = d.new === "true" ? "开启" : d.new === "false" ? "关闭" : d.new;
      return `${oldV ?? "?"} → ${newV ?? "?"}`;
    } catch {
      /* 解析失败回落原始文本 */
    }
  }
  if (log.action === "login") return "登录成功";
  if (log.action === "login_failed") {
    // B-03：失败三类（未知用户名 / 密码错 / 账号禁用）+ 来源 IP，便于判断是不是口令喷洒
    const d = (log.detail ?? {}) as { username?: string; reason?: string; ip?: string };
    const why =
      d.reason === "unknown_user" ? "用户名不存在" : d.reason === "disabled" ? "账号已禁用" : "密码错误";
    return `登录失败（${why}）${d.ip ? ` · 来源 ${d.ip}` : ""}`;
  }
  return log.detail || "—";
}

/** target_type:target_id → 友好对象名（配置项显示中文，账号显示操作人自己） */
function renderTarget(log: AuditLog, configNames: Record<string, string>): string {
  if (log.target_type === "system_config") {
    return configNames[log.target_id] ?? log.target_id;
  }
  if (log.target_type === "admin_user") {
    return log.actor_name || "账号";
  }
  return log.target_id || "—";
}

export default function AuditLogPage() {
  const { message } = AntdApp.useApp();
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [total, setTotal] = useState(0);
  const { page, pageSize, setPage, onChange: onPageChange } = usePaintPagination();
  const [action, setAction] = useState<string | undefined>(undefined);
  // B-04（2026-12-04）：审计页原先只能按「谁/动作」筛，回答不了"这张订单昨天下午被谁动过"。
  // 补对象类型 + 关键词（操作人/对象标识/原因）+ 时间范围；筛选值进 URL 便于把链接发给同事。
  const [targetType, setTargetType] = useState<string | undefined>(undefined);
  const [keyword, setKeyword] = useState("");
  const [range, setRange] = useState<[Dayjs, Dayjs] | null>(null);
  const [exporting, setExporting] = useState(false);

  // Q8（2026-12-05）：导出**当前筛选**——文件末页脚会写明导出人/时间/同一组筛选条件
  const exportCurrent = async () => {
    setExporting(true);
    try {
      await apiExportAuditLogs({
        action,
        target_type: targetType,
        keyword: keyword || undefined,
        start: range ? range[0].startOf("day").toISOString() : undefined,
        end: range ? range[1].endOf("day").toISOString() : undefined,
      });
      message.success("已导出当前筛选（文件末含导出人与时间页脚）");
    } catch (e) {
      message.error(e instanceof Error ? e.message : "导出失败");
    } finally {
      setExporting(false);
    }
  };
  const [loading, setLoading] = useState(true);
  // P2-11（第九轮审查）：取数失败不许渲染成空表——审计页的空表等于"这段时间没人动过系统"
  // 这个**语义结论**，而实际可能只是接口失败（审计排查时会被误判）。照 RefundCenter 的范式。
  const [listError, setListError] = useState("");
  const [configNames, setConfigNames] = useState<Record<string, string>>({});

  useEffect(() => {
    import("../api/admin")
      .then(({ apiListConfigs }) => apiListConfigs())
      .then((configs) => {
        const map: Record<string, string> = {};
        for (const c of configs) map[c.config_key] = c.display_name || c.description || c.config_key;
        setConfigNames(map);
      })
      // T26 全量枚举处置：降级保留静默——失败时展示 config_key 原文（数据本体在），
      // 仅 display_name 美化缺失，不构成"假 0 误判"
      // A1-ok: 失败降级为 config_key 原文展示（数据本体在，仅 display_name 美化缺失，不构成假 0）
      .catch(() => undefined);
  }, []);

  const load = useCallback(
    (targetPage: number) => {
      setLoading(true);
      apiListAuditLogs({
        page: targetPage,
        page_size: pageSize,
        action,
        target_type: targetType,
        keyword: keyword || undefined,
        start: range ? range[0].startOf("day").toISOString() : undefined,
        end: range ? range[1].endOf("day").toISOString() : undefined,
      })
        .then((result) => {
          setLogs(result.items ?? []);
          setTotal(result.total);
          setListError("");
        })
        .catch((e: Error) => setListError(e.message || "日志加载失败"))
        .finally(() => setLoading(false));
    },
    [action, targetType, keyword, range, pageSize, message]
  );

  useEffect(() => {
    load(page);
  }, [load, page]);

  return (
    <>
      <PageHead
        title="审计日志"
        desc="敏感操作（登录 / 配置变更 / 资金操作 / 人工放行）的留痕记录；只读不可篡改。"
      />
      <ListCard
        title="操作记录"
        count={`共 ${total} 条`}
        filter={
        <Space wrap size={8}>
          <Select
            placeholder="按动作筛选"
            allowClear
            showSearch
            style={{ width: 170 }}
            value={action}
            onChange={(v) => {
              setAction(v);
              setPage(1);
            }}
            options={Object.entries(ACTION_LABEL).map(([value, label]) => ({ value, label }))}
          />
          <Select
            placeholder="对象类型"
            allowClear
            style={{ width: 140 }}
            value={targetType}
            onChange={(v) => {
              setTargetType(v);
              setPage(1);
            }}
            options={Object.entries(TARGET_LABEL).map(([value, label]) => ({ value, label }))}
          />
          <Input.Search
            placeholder="操作人 / 对象标识 / 原因"
            allowClear
            style={{ width: 220 }}
            onSearch={(v) => {
              setKeyword(v.trim());
              setPage(1);
            }}
          />
          <DatePicker.RangePicker
            value={range}
            // 批 290C（P2-14 / S649）：补「今天」快捷项（起止按服务器本地业务日折算）
            presets={[
              {
                label: "今天",
                value: [dayjs().startOf("day"), dayjs().endOf("day")],
              },
            ]}
            onChange={(v) => {
              setRange(v as [Dayjs, Dayjs] | null);
              setPage(1);
            }}
            allowClear
          />
          <Button icon={<DownloadOutlined />} loading={exporting} onClick={exportCurrent}>
            导出当前筛选
          </Button>
        </Space>
        }
      >
      {listError && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          {listError} · 本次刷新失败：列表可能不是最新的（不代表这段时间没有操作记录）——请重试
          <Typography.Link onClick={() => load(page)} style={{ marginLeft: 8 }}>重试</Typography.Link>
        </Typography.Text>
      )}
      <Table<AuditLog> locale={{ emptyText: listError ? null : <PaintEmpty character="bird" /> }}
        rowKey="id"
        loading={loading}
        dataSource={logs}
        size="middle"
        pagination={false}
        columns={[
          { title: "时间", dataIndex: "created_at", width: 170, render: fmtDateTime },
          { title: "操作人", dataIndex: "actor_name", width: 110 },
          {
            title: "动作",
            dataIndex: "action",
            width: 100,
            render: (a: string) => (
              <Tag color={ACTION_COLOR[a] ?? "default"}>{ACTION_LABEL[a] ?? a}</Tag>
            ),
          },
          {
            title: "对象",
            key: "target",
            width: 200,
            render: (_, r) => (
              <span>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {TARGET_LABEL[r.target_type] ?? r.target_type}
                </Typography.Text>
                <br />
                {renderTarget(r, configNames)}
              </span>
            ),
          },
          {
            title: "内容",
            key: "detail",
            render: (_, r) => renderDetail(r),
          },
          { title: "原因", dataIndex: "reason", ellipsis: true, width: 180 },
        ]}
       scroll={{ x: "max-content" }}/>
          <PaintHScrollbar auto />
        <PaintPagination current={page} pageSize={pageSize} total={total} onChange={onPageChange} />
      </ListCard>
    </>
  );
}
