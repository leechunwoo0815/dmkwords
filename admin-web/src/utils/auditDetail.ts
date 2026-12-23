// utils/auditDetail.ts — 审计日志「内容」列的中文可读格式化（批 306）
//
// 口径：
// - 只影响管理端页面展示；后端 `audit_logs.detail` 原样落库、API 原样返回、Excel 导出仍写原始 JSON。
// - 常用字段给中文名 + 单位（金额/字节/天数）+ 枚举翻译；`old/new` 对象只列变化字段。
// - 未知字段保留「原键：原值」，不为了好看丢审计信息；解析失败/空详情回落原文或「—」。
// - 静态标签/枚举表在 `auditDetailLabels.ts`（单文件 800 行红线）。

type JsonObject = Record<string, unknown>;

import {
  BOOK_STATUS_LABEL,
  BORROW_STATUS_LABEL,
  BYTES_KEYS,
  CARD_TYPE_LABEL,
  CHANNEL_LABEL,
  CONDITION_LABEL,
  COPY_STATUS_LABEL,
  DAY_KEYS,
  FIELD_LABEL,
  GATEWAY_STATE_LABEL,
  ID_KEYS,
  KEY_LABEL,
  MEMBER_STATUS_LABEL,
  MONEY_KEYS,
  NUM_TEXT_KEYS,
  OP_SLOT_MODE_LABEL,
  ORDER_TYPE_LABEL,
  PAGE_LABEL,
  PAY_METHOD_LABEL,
  QUESTION_TYPE_LABEL,
  REFUND_KIND_LABEL,
  REFUND_STATUS_LABEL,
  REF_TYPE_LABEL,
  REPORT_KIND_LABEL,
  RESERVATION_STATUS_LABEL,
  ROLE_LABEL,
  SCENE_LABEL,
  TASK_STATUS_LABEL,
} from "./auditDetailLabels.ts";

const DASH = "—";
const SEP = " · ";

function isObject(v: unknown): v is JsonObject {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function asText(v: unknown): string | null {
  if (v === null || v === undefined) return null;
  if (typeof v === "string") {
    const s = v.trim();
    return s ? s : null;
  }
  if (typeof v === "number") return Number.isFinite(v) ? String(v) : null;
  if (typeof v === "boolean") return v ? "是" : "否";
  return null;
}

function trimZero(s: string): string {
  return s.replace(/\.0+$/, "");
}

function moneyText(v: unknown): string | null {
  if (v === null || v === undefined) return null;
  if (typeof v === "string" && v.trim() === "") return null;
  const n = typeof v === "number" ? v : Number(String(v).trim());
  if (!Number.isFinite(n)) return asText(v);
  const abs = Math.abs(n);
  const hasCent = Math.round(abs * 100) % 100 !== 0;
  const body = abs.toLocaleString("zh-CN", {
    minimumFractionDigits: hasCent ? 2 : 0,
    maximumFractionDigits: 2,
  });
  return `${n < 0 ? "-" : ""}￥${body}`;
}

function bytesText(v: unknown): string | null {
  if (v === null || v === undefined) return null;
  const n = typeof v === "number" ? v : Number(String(v));
  if (!Number.isFinite(n)) return asText(v);
  const abs = Math.abs(n);
  if (abs < 1024) return `${trimZero(abs.toFixed(0))} B`;
  if (abs < 1024 * 1024) return `${trimZero((abs / 1024).toFixed(1))} KB`;
  return `${trimZero((abs / 1024 / 1024).toFixed(2))} MB`;
}

const SERIES_KEY_LABEL: Record<string, string> = {
  weekly: "排期",
  generated: "新建场次",
  updated: "同步场次",
  cancelled: "取消场次",
  protected: "保留场次",
};

function fieldLabel(action: string, key: string): string {
  if (key === "title") {
    if (action.startsWith("book.")) return "书名";
    if (action.startsWith("activity.") || action.startsWith("activity_series.")) return "活动名称";
  }
  return FIELD_LABEL[key] ?? KEY_LABEL[key] ?? key;
}

function keyLabel(action: string, key: string): string {
  if (key === "status" && action === "task.manual_run") return "执行结果";
  if (key === "success" && action === "refund.execute") return "结果";
  if (key === "name" && action.startsWith("saved_view.")) return "视图名称";
  if (key === "display_name" && action.startsWith("staff.")) return "显示名";
  if (key === "title" && action.startsWith("book.")) return "书名";
  if (key === "title" && action.startsWith("activity.")) return "活动名称";
  if (action.startsWith("activity_series.") && SERIES_KEY_LABEL[key]) {
    return SERIES_KEY_LABEL[key] as string;
  }
  if (key === "media_retained" && action.startsWith("book.")) return "媒体文件";
  return KEY_LABEL[key] ?? key;
}

function statusForAction(action: string, value: string): string {
  if (
    action === "child.member_expire" ||
    action === "member.transition_rejected" ||
    action === "child.mark_pending_evaluation"
  ) {
    return MEMBER_STATUS_LABEL[value] ?? value;
  }
  if (action === "borrow.overdue_mark") return BORROW_STATUS_LABEL[value] ?? value;
  if (action === "reservation.expire") return RESERVATION_STATUS_LABEL[value] ?? value;
  if (action === "copy.status" || action === "copy.report_damage") {
    return COPY_STATUS_LABEL[value] ?? value;
  }
  return value;
}

function scalarLabel(action: string, key: string, value: string): string {
  switch (key) {
    case "method":
      return PAY_METHOD_LABEL[value] ?? value;
    case "member_status":
      return MEMBER_STATUS_LABEL[value] ?? value;
    case "type":
    case "order_type":
      return ORDER_TYPE_LABEL[value] ?? value;
    case "kind":
      if (action.startsWith("refund.") || action === "order.refund_apply") {
        return REFUND_KIND_LABEL[value] ?? value;
      }
      if (action === "copy.report_damage") return CONDITION_LABEL[value] ?? value;
      if (action === "growth.report_generate") return REPORT_KIND_LABEL[value] ?? value;
      return value;
    case "condition":
      return CONDITION_LABEL[value] ?? value;
    case "mode":
      return OP_SLOT_MODE_LABEL[value] ?? value;
    case "role":
      return ROLE_LABEL[value] ?? value;
    case "question_type":
      return QUESTION_TYPE_LABEL[value] ?? value;
    case "scene":
      return SCENE_LABEL[value] ?? value;
    case "card_type":
      return CARD_TYPE_LABEL[value] ?? value;
    case "ref_type":
      return REF_TYPE_LABEL[value] ?? value;
    case "page":
      return PAGE_LABEL[value] ?? value;
    case "trigger":
      return value === "return_with_damage" ? "带损归还" : value;
    case "status":
      if (action === "staff.status") {
        return value === "1" || value === "active"
          ? "启用"
          : value === "0" || value === "disabled"
            ? "停用"
            : value;
      }
      if (action === "task.manual_run") return TASK_STATUS_LABEL[value] ?? value;
      if (action.startsWith("refund.")) return REFUND_STATUS_LABEL[value] ?? value;
      return value;
    case "state":
      return GATEWAY_STATE_LABEL[value.toUpperCase()] ?? value;
    case "from":
    case "to":
      return statusForAction(action, value);
    case "new_status":
    case "previous_status":
    case "old_status":
      return BOOK_STATUS_LABEL[value] ?? value;
    case "annual_fee_policy":
      return value === "no_refund" ? "年费不退" : value;
    case "channel":
      return CHANNEL_LABEL[value] ?? value;
    default:
      return value;
  }
}

function boolText(action: string, key: string, value: boolean): string {
  switch (key) {
    case "approve":
      return value ? "通过" : "拒绝";
    case "success":
      return value ? "成功" : "失败";
    case "media_retained":
      return value ? "保留" : "不保留";
    case "exclude_read":
      return value ? "排除" : "不排除";
    case "enabled":
      return value ? "开启" : "关闭";
    case "is_active":
      return value ? "启用" : "停用";
    default:
      if (action === "refund.execute" && key === "manual_override") return value ? "是" : "否";
      return value ? "是" : "否";
  }
}

function formatArray(action: string, key: string, arr: unknown[]): string | null {
  if (arr.length === 0) return "无";
  if (key === "fields") {
    const names = arr.map((v) => fieldLabel(action, String(v))).filter(Boolean);
    return names.length ? names.join("、") : null;
  }
  if (key === "missing_media") {
    return arr
      .map((v) => {
        const s = String(v);
        return s === "cover" ? "封面" : s === "audio" ? "音频" : s;
      })
      .join("、");
  }
  if (key === "warnings") {
    return arr.map((v) => asText(v) ?? String(v)).join("；");
  }
  if (key === "paths" || key === "restored_paths") {
    const first = arr.slice(0, 3).map((v) => asText(v) ?? String(v));
    return arr.length > 3 ? `${first.join("、")} 等 ${arr.length} 个` : first.join("、");
  }
  if (key === "settle_refunds") {
    return arr.map((v) => `#${String(v)}`).join("、");
  }
  if (key === "new_nodes") {
    return arr.map((v) => `#${String(v)}`).join("、");
  }
  if (key === "inherited_copies") {
    const first = arr.slice(0, 3).map((v) => {
      if (!isObject(v)) return asText(v) ?? String(v);
      const code = asText(v.copy_code) ?? "副本";
      const st = asText(v.status);
      const stCn = st ? (COPY_STATUS_LABEL[st] ?? st) : null;
      return stCn ? `${code}（${stCn}）` : code;
    });
    return arr.length > 3 ? `${first.join("、")} 等 ${arr.length} 个` : first.join("、");
  }
  if (key === "restored_children" || key === "cascaded_children") {
    return arr
      .map((v) => {
        if (!isObject(v)) return asText(v) ?? String(v);
        const name = asText(v.name);
        const id = asText(v.id);
        if (name && id) return `${name}（#${id}）`;
        return name ?? (id ? `#${id}` : "");
      })
      .join("、");
  }
  const joined = arr
    .map((v) => {
      if (isObject(v)) {
        const parts = Object.entries(v)
          .map(([k, val]) => `${keyLabel(action, k)}：${asText(val) ?? JSON.stringify(val)}`)
          .join(" ");
        return parts || JSON.stringify(v);
      }
      return asText(v) ?? String(v);
    })
    .filter((s) => s !== "")
    .join("、");
  return joined || null;
}

function fieldValue(action: string, key: string, value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "string" && value.trim() === "") return null;
  if (Array.isArray(value)) return formatArray(action, key, value);
  if (isObject(value)) return JSON.stringify(value);
  if (MONEY_KEYS.has(key)) return moneyText(value);
  if (BYTES_KEYS.has(key)) return bytesText(value);
  if (DAY_KEYS.has(key)) {
    const n = Number(value);
    return Number.isFinite(n) ? `${trimZero(n.toFixed(1))} 天` : asText(value);
  }
  if (key === "min_age_minutes") {
    const n = Number(value);
    return Number.isFinite(n) ? `${trimZero(n.toFixed(1))} 分钟` : asText(value);
  }
  if (key === "duration") {
    const n = Number(value);
    return Number.isFinite(n) ? `${trimZero(n.toFixed(1))} 秒` : asText(value);
  }
  if (typeof value === "boolean") return boolText(action, key, value);
  if (typeof value === "number") {
    if (ID_KEYS.has(key)) return `#${value}`;
    if (NUM_TEXT_KEYS.has(key)) return `${value.toLocaleString("zh-CN")}`;
    return scalarLabel(action, key, String(value));
  }
  const s = String(value).trim();
  if (!s) return null;
  if (ID_KEYS.has(key) && /^\d+$/.test(s)) return `#${s}`;
  return scalarLabel(action, key, s);
}

function opSlotValue(key: string, value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (key === "book_ids") {
    if (!Array.isArray(value)) return null;
    return value.length ? value.map((id) => `#${String(id)}`).join("、") : "未配置";
  }
  if (key === "enabled") return value ? "开启" : "关闭";
  if (key === "exclude_read") return value ? "排除" : "不排除";
  if (key === "mode") return OP_SLOT_MODE_LABEL[String(value)] ?? String(value);
  if (key === "ar_window") return `±${trimZero(Number(value).toFixed(1))}`;
  if (key === "display_limit") return `${String(value)} 本`;
  if (key === "note") {
    const s = asText(value);
    return s ?? "（空）";
  }
  return fieldValue("operation_slot.update", key, value);
}

function sameValue(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

function diffObjects(action: string, oldObj: JsonObject, newObj: JsonObject): string {
  const keys = Array.from(new Set([...Object.keys(oldObj), ...Object.keys(newObj)]));
  const parts: string[] = [];
  for (const key of keys) {
    if (sameValue(oldObj[key], newObj[key])) continue;
    const oldV = oldObj[key];
    const newV = newObj[key];
    const label = fieldLabel(action, key);
    const fmt = (v: unknown): string => {
      if (v === null || v === undefined || (typeof v === "string" && v.trim() === "")) {
        return "（空）";
      }
      const out =
        action === "operation_slot.update"
          ? opSlotValue(key, v)
          : action === "book.update"
            ? fieldValue(action, key, v)
            : fieldValue(action, key, v);
      return out ?? "—";
    };
    parts.push(`${label}：${fmt(oldV)} → ${fmt(newV)}`);
  }
  return parts.length ? parts.join(SEP) : "无字段变化";
}

function diffDetail(action: string, oldV: unknown, newV: unknown): string {
  if (isObject(oldV) && isObject(newV)) return diffObjects(action, oldV, newV);
  const oldText = oldV === null || oldV === undefined || oldV === "" ? "—" : statusForAction(action, String(oldV));
  const newText = newV === null || newV === undefined || newV === "" ? "—" : statusForAction(action, String(newV));
  const label =
    action === "child.member_expire" || action === "member.transition_rejected"
      ? "会员状态"
      : "状态";
  return `${label}：${oldText} → ${newText}`;
}

function specialDetail(action: string, d: JsonObject): string | null {
  if (action === "login") return "登录成功";
  if (action === "login_failed") {
    const why =
      d.reason === "unknown_user" ? "用户名不存在" : d.reason === "disabled" ? "账号已禁用" : "密码错误";
    const username = asText(d.username);
    const ip = asText(d.ip);
    return [
      username ? `用户名：${username}` : null,
      `原因：${why}`,
      ip ? `来源 IP：${ip}` : null,
    ]
      .filter(Boolean)
      .join(SEP);
  }
  if (action === "config.update" || action === "config.reset") {
    const map = (v: unknown) => {
      const s = asText(v);
      if (s === "true") return "开启";
      if (s === "false") return "关闭";
      return s ?? "?";
    };
    return `${map(d.old)} → ${map(d.new)}`;
  }
  if (action === "task_log.purge") {
    const deleted = Number(d.deleted ?? 0);
    const keep = Number(d.keep_days ?? 0);
    const keepFailed = Number(d.keep_failed_days ?? 0);
    return `清理 ${deleted.toLocaleString("zh-CN")} 条过期日志（成功/跳过保留 ${keep} 天、失败保留 ${keepFailed} 天）`;
  }
  if (action === "refund.review") {
    const approve = d.approve === true ? "通过" : d.approve === false ? "拒绝" : null;
    return [
      approve ? `审核结果：${approve}` : null,
      moneyText(d.amount) ? `金额：${moneyText(d.amount)}` : null,
      d.kind ? `类型：${REFUND_KIND_LABEL[String(d.kind)] ?? String(d.kind)}` : null,
    ]
      .filter(Boolean)
      .join(SEP);
  }
  if (action === "refund.execute") {
    const success = d.success === true ? "成功" : d.success === false ? "失败" : null;
    const parts = [
      success ? `执行结果：${success}` : null,
      moneyText(d.amount) ? `金额：${moneyText(d.amount)}` : null,
      d.kind ? `类型：${REFUND_KIND_LABEL[String(d.kind)] ?? String(d.kind)}` : null,
      asText(d.channel) ? `渠道：${CHANNEL_LABEL[String(d.channel)] ?? String(d.channel)}` : null,
      typeof d.manual_override === "boolean"
        ? `人工放行：${d.manual_override ? "是" : "否"}`
        : null,
      asText(d.gateway_note) ? `网关说明：${asText(d.gateway_note)}` : null,
      asText(d.out_refund_no) ? `退款单号：${asText(d.out_refund_no)}` : null,
      asText(d.gateway_refund_id) ? `网关退款单号：${asText(d.gateway_refund_id)}` : null,
    ];
    return parts.filter(Boolean).join(SEP);
  }
  return null;
}

function formatGeneric(action: string, d: JsonObject): string {
  const parts: string[] = [];
  const hasOld = "old" in d;
  const hasNew = "new" in d;
  const hasFromTo = "from" in d && "to" in d;
  if (hasOld && hasNew && !hasFromTo) {
    parts.push(diffDetail(action, d.old, d.new));
  }
  for (const [key, value] of Object.entries(d)) {
    if (key === "old" || key === "new") continue;
    if (key === "inherited_copies" && "inherited_count" in d) continue;
    const val = fieldValue(action, key, value);
    if (val === null || val === "") continue;
    parts.push(`${keyLabel(action, key)}：${val}`);
  }
  return parts.filter(Boolean).join(SEP);
}

/**
 * 审计日志 detail → 页面「内容」列中文摘要。
 * 解析失败/非对象 → 原文（去掉首尾空白）；空详情 → 「—」。
 */
export function formatAuditDetail(action: string, rawDetail: string | null | undefined): string {
  const raw = (rawDetail ?? "").trim();
  if (!raw) return DASH;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return raw;
  }
  if (!isObject(parsed)) return raw;
  const special = specialDetail(action, parsed);
  if (special) return special;
  const text = formatGeneric(action, parsed);
  return text || DASH;
}
