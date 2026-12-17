// 认证上下文：登录 / 登出 / 启动时校验 token 并拉取权限
import { createContext, useCallback, useContext, useEffect, useState } from "react";

import { apiLogin, apiMe, type AdminUser } from "./api/admin";
import {
  clearMediaTicket,
  clearToken,
  getToken,
  refreshMediaTicket,
  setToken,
} from "./api/client";
import { establishAdminSession, restoreAdminSession } from "./utils/authSession";

interface AuthState {
  user: AdminUser | null;
  permissions: string[];
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AdminUser | null>(null);
  const [permissions, setPermissions] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!getToken()) {
      setLoading(false);
      return;
    }
    restoreAdminSession({
      apiMe,
      refreshMediaTicket,
      // 批 290B（P1-11 / S602）：等媒体票取回后再渲染用户态，避免首屏媒体请求带 ?token=
      // （refreshMediaTicket 内部吞错：取票失败照常进入页面，回退 token，不阻断登录）
      apply: (me) => {
        setUser(me.user);
        setPermissions(me.permissions);
      },
    })
      .catch((e) => {
        // 2026-12-08 审计 P2-12：`apiMe()` 任何失败都清 token——网差/服务器 5xx 会把
        // 有效登录态当成登出，用户被迫重新登录。只有**凭证失效**（401/403）才清。
        const status = (e as { status?: number }).status;
        if (status === 401 || status === 403) {
          clearToken();
        } else {
          console.warn("恢复登录态失败（网络/服务异常，保留 token）", e);
        }
        setUser(null);
      })
      .finally(() => setLoading(false));
  }, []);

  const login = useCallback(async (username: string, password: string) => {
    await establishAdminSession(
      {
        apiLogin,
        apiMe,
        setToken,
        refreshMediaTicket,
        // 批 290B（P1-11 / S602）：先等媒体短票到位再切到已登录态（首屏图片不先带 ?token=）
        apply: (me, result) => {
          setUser(result.user);
          setPermissions(me.permissions);
        },
      },
      { username, password },
    );
  }, []);

  // 媒体票据 10 分钟有效：每 8 分钟续一张（拿不到就继续用旧 token 兜底）
  useEffect(() => {
    if (!user) return;
    const timer = window.setInterval(() => void refreshMediaTicket(), 8 * 60 * 1000);
    return () => window.clearInterval(timer);
  }, [user]);

  const logout = useCallback(() => {
    clearToken();
    clearMediaTicket();
    setUser(null);
    setPermissions([]);
    window.location.href = "/login";
  }, []);

  return (
    <AuthContext.Provider value={{ user, permissions, loading, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth 必须在 AuthProvider 内使用");
  return ctx;
}

export function hasPermission(permissions: string[], code: string): boolean {
  return permissions.includes("*") || permissions.includes(code);
}
