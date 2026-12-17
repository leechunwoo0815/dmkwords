// tests/acceptanceBlockers.test.ts — 批 290A 验收阻断缺陷的源码级回归判据
//
// 这些是前端交互竞态/条件渲染（浏览器行为），Node 单测不挂 DOM；用源码结构断言
// 钉住修复点，防止后续重构把序号校验/条件分支/筛选门控改回去。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = (rel: string) => readFileSync(join(ROOT, "src", rel), "utf8");

test("S604 借阅台：scanMember 参与序号、refresh 不递增用户选择序号且校验当前目标", () => {
  const s = src("pages/CirculationDesk.tsx");
  assert.equal(
    (s.match(/\+\+openCardSeqRef\.current/g) ?? []).length,
    2,
    "只有 openCard 与 scanMember 可递增用户选择序号（refresh 不得递增）",
  );
  assert.ok(s.includes("openCardSeqRef.current === seqAtStart"), "refresh 必须核对发起时序号");
  assert.ok(s.includes("cardRef.current?.child_id === cur.child_id"), "refresh 必须核对当前孩子");
  assert.ok(
    s.indexOf("const seq = ++openCardSeqRef.current") < s.indexOf("apiChildCardByCode(code)"),
    "scanMember 必须在请求前拿到序号",
  );
});

test("S604 退款中心：联动退会详情独立序号 + 目标 id 校验 + 关闭作废", () => {
  const s = src("pages/RefundCenter.tsx");
  assert.ok(s.includes("linkSettleSeqRef"), "缺少联动详情独立序号");
  assert.ok(s.includes("linkTargetRef.current?.id === r.id"), "缺少目标 id 校验");
  assert.ok(s.includes("const closeLinkSettle = () =>"), "关闭必须作废旧请求");
  assert.ok(s.includes("onClose={closeLinkSettle}"));
});

test("S631 图书管理：已删除 tab 不发送隐藏的录入日期筛选（列表与导出两处）", () => {
  const s = src("pages/BookManage.tsx");
  const hits = s.match(/created_from: tab === "deleted" \? undefined/g) ?? [];
  assert.equal(hits.length, 2, "load 与 ExportBooksButton 都必须对 deleted tab 屏蔽 created_from");
  assert.equal(
    (s.match(/created_to: tab === "deleted" \? undefined/g) ?? []).length,
    2,
  );
});

test("S628 档案抽屉：订单行操作列 + child_id 时间线 + 流水/收款弹窗", () => {
  const s = src("pages/member/ChildProfileDrawer.tsx");
  assert.ok(s.includes("orderActions(r)"), "订单表必须复用统一操作矩阵");
  for (const label of ["确认收款", "取消", "退款", "查看凭证", "查看退款进度", "查看流水"]) {
    assert.ok(s.includes(label), `订单行操作缺少：${label}`);
  }
  assert.ok(s.includes("child_id: childId"), "时间线必须按 child_id 聚合");
  assert.ok(s.includes("<ConfirmPaymentModal"), "缺少确认收款弹窗");
  assert.ok(s.includes("<OrderTimelineModal"), "缺少订单流水弹窗");
});

test("S692 押金页：导出与列表共用 child_id/status 筛选；标准额列口径明确", () => {
  const s = src("pages/DepositManage.tsx");
  assert.ok(s.includes("child_id: childId"), "列表必须传 child_id");
  assert.ok(s.includes("status: status || undefined"), "导出必须传 status");
  assert.ok(s.includes("按孩子筛选"), "缺少独立孩子选择器");
  assert.ok(s.includes("初始标准额"), "标准额列应明确为初始标准额");
  const api = src("api/deposits.ts");
  assert.ok(api.includes('q.set("child_id"'), "导出 API 缺少 child_id");
  assert.ok(api.includes('q.set("status"'), "导出 API 缺少 status");
});

test("S695 扫码入库：取消（未改字段）也重置表单；查重页大小提高", () => {
  const s = src("pages/BookManage.tsx");
  assert.ok(s.includes("page_size: 50"), "扫码查重 page_size 不能仍是 5");
  // 手动打开/扫码转新书两处都应清理表单；取消重置在 BookCreateModal
  assert.ok(s.includes("form.resetFields();\n        form.setFieldsValue({ isbn })"), "扫码转新书先清残留");
  assert.ok(s.includes("form.resetFields();\n                setCreateOpen(true);"), "手动打开先清残留");
  const modal = src("pages/book/BookCreateModal.tsx");
  assert.ok(modal.includes("onClose();\n    form.resetFields();"), "未 touched 取消也必须 resetFields");
});

test("S602 管理端：登录/恢复会话先等媒体票再渲染用户态", () => {
  const s = src("auth.tsx");
  assert.equal(
    (s.match(/await refreshMediaTicket\(\)/g) ?? []).length,
    2,
    "启动恢复与登录两条路径都必须 await refreshMediaTicket",
  );
  assert.equal(
    (s.match(/void refreshMediaTicket\(\)/g) ?? []).length,
    1,
    "仅允许 8 分钟续票定时器 void 调用；登录/恢复必须 await",
  );
});

test("S614/S615 继承副本弹窗：一键标维护后保持弹窗，关闭才刷新", () => {
  const s = src("pages/book/InheritedCopiesModal.tsx");
  const markBlock = s.slice(s.indexOf("const markMaintenance"), s.indexOf("const closeModal"));
  assert.ok(!markBlock.includes("onDone()"), "markMaintenance 内不得立即 onDone");
  assert.ok(s.includes("const closeModal = () => {\n    onDone();\n    onClose();\n  };"));
});

test("S644 默认视图：只有实际应用默认视图才消耗标记", () => {
  const s = src("components/SavedViews.tsx");
  assert.ok(s.includes("const def = rows.find((v) => v.is_default);"));
  assert.ok(s.includes("if (def && claimDefaultViewApplication(user?.id, pageKey))"));
});

test("S647 家长建档/同号复活：刷新列表 + 恢复孩子时跳建档弹窗", () => {
  const modals = src("pages/member/ParentModals.tsx");
  assert.ok(modals.includes("export async function afterParentCreated"));
  assert.ok(modals.includes("apiListParentChildren(created.id)"));
  const page = src("pages/MemberManage.tsx");
  assert.ok(page.includes("void afterParentCreated(created, {"));
  assert.ok(page.includes("reload: () => { loadParents(parentPg.page); loadChildren(1); loadAttention(); }"));
});

test("S619 告警页 detail 可展开；S629 收款方式完整 + 今日新单用服务端 today", () => {
  const alerts = src("pages/OpsAlerts.tsx");
  assert.ok(alerts.includes("expandable={{"));
  assert.ok(alerts.includes("JSON.stringify(record.detail"));
  const filters = src("pages/member/OrderFilters.tsx");
  assert.ok(filters.includes("PAY_METHOD_OPTIONS"));
  assert.ok(!filters.includes("export const PAY_METHOD_LABEL"));
  const pay = src("constants/pay.ts");
  for (const v of ["alipay", "card", "wechat"]) assert.ok(pay.includes(`value: "${v}"`));
  const member = src("pages/MemberManage.tsx");
  assert.ok(member.includes("const todayStr = orderCounts.today || undefined;"));
  assert.ok(member.includes("today: c.today || \"\""));
});

test("S645 自定义单类型说明与备注字段分离；S649 审计今天快捷项", () => {
  const order = src("pages/member/OrderModals.tsx");
  assert.ok(order.includes('name="custom_remark"'));
  assert.ok(order.includes("[v.custom_remark, v.remark ? `备注：${v.remark}` : \"\"]"));
  const audit = src("pages/AuditLog.tsx");
  assert.ok(audit.includes('label: "今天"'));
});
