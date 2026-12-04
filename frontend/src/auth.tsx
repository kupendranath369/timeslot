import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { api, setApiToken, setUnauthorizedHandler, TOKEN_KEY } from "@/src/api";
import { queryClient } from "@/src/query-client";
import { storage } from "@/src/utils/storage";

export type Role = "employee" | "manager" | "hr_admin";
export type User = {
  id: string;
  email: string;
  name: string;
  role: Role;
  designation: string;
  department: string;
  employee_code: string;
  manager_id?: string | null;
  office_id: string;
  phone?: string;
  joining_date?: string;
  monthly_gross?: number;
  leave_balance: { casual: number; sick: number; earned: number };
  active?: boolean;
};

type AuthState = {
  ready: boolean;
  user: User | null;
  login: (email: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [user, setUser] = useState<User | null>(null);

  const logout = useCallback(async () => {
    setApiToken(null);
    await storage.secureRemove(TOKEN_KEY);
    queryClient.clear();
    setUser(null);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      logout();
    });
    (async () => {
      const saved = await storage.secureGet(TOKEN_KEY, "");
      if (saved) {
        setApiToken(saved);
        try {
          setUser(await api<User>("/auth/me"));
        } catch {
          setApiToken(null);
          await storage.secureRemove(TOKEN_KEY);
        }
      }
      setReady(true);
    })();
  }, [logout]);

  const login = useCallback(async (email: string, password: string) => {
    const res = await api<{ access_token: string; user: User }>("/auth/login", { body: { email, password } });
    setApiToken(res.access_token);
    await storage.secureSet(TOKEN_KEY, res.access_token);
    queryClient.clear();
    setUser(res.user);
    return res.user;
  }, []);

  const value = useMemo(() => ({ ready, user, login, logout }), [ready, user, login, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
