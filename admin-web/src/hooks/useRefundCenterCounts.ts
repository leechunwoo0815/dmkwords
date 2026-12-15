// hooks/useRefundCenterCounts.ts — 退款中心徽标数据源（S1，2026-12-01）
//
// 与退款中心页面**同一接口**（`/api/admin/refund-center/counts`：业务表 GROUP BY），
// 徽标与页面列表同源；原先走 `todo-counts`（通知表）导致"页面 1、徽标 0"。
// 刷新：挂载即拉 + 60s 轮询 + `wm13-todo-refresh` 事件（审核/执行后主动刷新）。
// 失败：置 failed（保留上次值，不覆盖成 0）——调用方据此隐藏徽标（U10 禁假 0）。
import { useEffect, useState } from "react";

import { apiRefundCenterCounts } from "../api/refunds";
import type { RefundCenterCounts } from "../api/refunds";

import { TODO_REFRESH_EVENT } from "./useTodoCounts";

/** `enabled=false`（无退款中心权限的角色）不发请求——该端点仅超管可读。 */
export function useRefundCenterCounts(enabled: boolean): {
  counts: RefundCenterCounts | null;
  failed: boolean;
} {
  const [counts, setCounts] = useState<RefundCenterCounts | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    const load = () => {
      apiRefundCenterCounts()
        .then((c) => {
          if (!alive) return;
          setCounts(c);
          setFailed(false);
        })
        .catch(() => {
          if (alive) setFailed(true);
        });
    };
    load();
    const timer = setInterval(load, 60000);
    window.addEventListener(TODO_REFRESH_EVENT, load);
    return () => {
      alive = false;
      clearInterval(timer);
      window.removeEventListener(TODO_REFRESH_EVENT, load);
    };
  }, [enabled]);

  return { counts, failed };
}
