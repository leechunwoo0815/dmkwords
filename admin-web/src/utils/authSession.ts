// utils/authSession.ts — 管理端登录/恢复会话的初始化顺序（批 293 / P2-10）
//
// S602（2026-12-09 批 262）：必须先拿到媒体短票再进入已登录态，首屏媒体请求才带 ?ticket=。
// 抽成可注入依赖的纯异步函数，单测直接验证「refresh 未完成前不得 apply」。
export interface AdminMeLike {
  user: unknown;
  permissions: string[];
}

export async function restoreAdminSession<M extends AdminMeLike>(deps: {
  apiMe: () => Promise<M>;
  refreshMediaTicket: () => Promise<void>;
  apply: (me: M) => void;
}): Promise<M> {
  const me = await deps.apiMe();
  await deps.refreshMediaTicket();
  deps.apply(me);
  return me;
}

export async function establishAdminSession<M extends AdminMeLike, R extends { token: string }>(
  deps: {
    apiLogin: (credentials: { username: string; password: string }) => Promise<R>;
    apiMe: () => Promise<M>;
    setToken: (token: string) => void;
    refreshMediaTicket: () => Promise<void>;
    apply: (me: M, result: R) => void;
  },
  credentials: { username: string; password: string },
): Promise<M> {
  const result = await deps.apiLogin(credentials);
  deps.setToken(result.token);
  const me = await deps.apiMe();
  await deps.refreshMediaTicket();
  deps.apply(me, result);
  return me;
}
