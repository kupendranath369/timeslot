import * as Linking from "expo-linking";
import * as WebBrowser from "expo-web-browser";
import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { Platform } from "react-native";

import { api, setApiToken, setUnauthorizedHandler, TOKEN_KEY } from "@/src/api";
import { queryClient } from "@/src/query-client";
import { storage } from "@/src/utils/storage";

WebBrowser.maybeCompleteAuthSession();

export type Role = "employee" | "hod" | "manager" | "hr_admin" | "org_admin" | "principal" | "super_admin";
export type User = {
  id: string;
  org_id?: string | null;
  email: string;
  name: string;
  role: Role;
  roles?: Role[];
  authorized_departments?: string[];
  designation: string;
  department: string;
  employee_code: string;
  manager_id?: string | null;
  office_id: string;
  branch_id?: string;
  phone?: string;
  joining_date?: string;
  monthly_gross?: number;
  leave_balance?: { casual: number; sick: number; earned: number };
  active?: boolean;
  google_email?: string | null;
  google_linked?: boolean;
  has_password?: boolean;
  date_of_birth?: string;
  gender?: string;
  residential_address?: string;
  emergency_contact?: { name?: string; relation?: string; phone?: string };
  employee_category?: string;
  employment_type?: string;
  employment_status?: string;
  educational_qualifications?: string;
  professional_experience?: string;
  shift_id?: string;
  profile_photo_url?: string | null;
};

type AuthResponse = { access_token: string; user: User };

type AuthState = {
  ready: boolean;
  user: User | null;
  authError: string;
  googleBusy: boolean;
  clearAuthError: () => void;
  login: (identifier: string, password: string) => Promise<User>;
  activate: (employeeCode: string, email: string, activationCode: string, password: string) => Promise<User>;
  switchRole: (role: Role) => Promise<User>;
  refreshUser: () => Promise<void>;
  googleSignIn: () => Promise<void>;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

// One-time Google session ids already exchanged (several sources can surface the same deep link).
const sentSessionIds = new Set<string>();

function extractSessionId(url?: string | null) {
  const m = url?.match(/[?#&]session_id=([^&#]+)/);
  return m ? decodeURIComponent(m[1]) : null;
}

function cleanWebUrl() {
  if (Platform.OS !== "web" || typeof window === "undefined") return;
  const u = new URL(window.location.href);
  u.searchParams.delete("session_id");
  const hash = u.hash
    .replace(/^#/, "")
    .split("&")
    .filter((p) => p && !p.startsWith("session_id="))
    .join("&");
  u.hash = hash ? `#${hash}` : "";
  window.history.replaceState(window.history.state, "", u.toString());
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [user, setUser] = useState<User | null>(null);
  const [authError, setAuthError] = useState("");
  const [googleBusy, setGoogleBusy] = useState(false);

  const saveSession = useCallback(async (res: AuthResponse) => {
    setApiToken(res.access_token);
    await storage.secureSet(TOKEN_KEY, res.access_token);
    queryClient.clear();
    setAuthError("");
    setUser(res.user);
    return res.user;
  }, []);

  const logout = useCallback(async () => {
    setApiToken(null);
    await storage.secureRemove(TOKEN_KEY);
    queryClient.clear();
    setUser(null);
  }, []);

  const exchange = useCallback(
    async (sessionId: string) => {
      if (sentSessionIds.has(sessionId)) return false;
      sentSessionIds.add(sessionId);
      setGoogleBusy(true);
      try {
        await saveSession(await api<AuthResponse>("/auth/session", { body: { session_id: sessionId } }));
        cleanWebUrl();
        return true;
      } catch (e: any) {
        cleanWebUrl();
        setAuthError(e.message ?? "Google sign-in failed");
        return false;
      } finally {
        setGoogleBusy(false);
      }
    },
    [saveSession],
  );

  useEffect(() => {
    setUnauthorizedHandler(() => {
      logout();
    });
    (async () => {
      // A Google redirect wins over any stored session.
      let incoming: string | null = null;
      if (Platform.OS === "web" && typeof window !== "undefined") incoming = extractSessionId(window.location.href);
      else incoming = extractSessionId(await Linking.getInitialURL());
      if (incoming && (await exchange(incoming))) {
        setReady(true);
        return;
      }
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
    if (Platform.OS === "web") return;
    const sub = Linking.addEventListener("url", ({ url }) => {
      const id = extractSessionId(url);
      if (id) exchange(id);
    });
    return () => sub.remove();
  }, [logout, exchange]);

  const login = useCallback(
    async (identifier: string, password: string) => saveSession(await api<AuthResponse>("/auth/login", { body: { email: identifier, password } })),
    [saveSession],
  );

  const activate = useCallback(
    async (employeeCode: string, email: string, activationCode: string, password: string) =>
      saveSession(
        await api<AuthResponse>("/auth/activate", {
          body: { employee_code: employeeCode, email, activation_code: activationCode, password },
        }),
      ),
    [saveSession],
  );

  const switchRole = useCallback(
    async (role: Role) =>
      saveSession(await api<AuthResponse>("/auth/switch-role", { body: { role } })),
    [saveSession],
  );

  const refreshUser = useCallback(async () => {
    try {
      setUser(await api<User>("/auth/me"));
    } catch {}
  }, []);

  const googleSignIn = useCallback(async () => {
    setAuthError("");
    const redirectUrl = Platform.OS === "web" ? window.location.origin + "/" : Linking.createURL("");
    const authUrl = `https://auth.emergentagent.com/?redirect=${encodeURIComponent(redirectUrl)}`;
    if (Platform.OS === "web") {
      window.location.href = authUrl;
      return;
    }
    let captured: string | null = null;
    const sub = Linking.addEventListener("url", ({ url }) => {
      captured = url;
    });
    try {
      setGoogleBusy(true);
      const result = await WebBrowser.openAuthSessionAsync(authUrl, redirectUrl);
      const url = (result.type === "success" ? result.url : null) ?? captured ?? (await Linking.getInitialURL());
      const id = extractSessionId(url);
      if (id) await exchange(id);
    } catch {
      setAuthError("Couldn't open Google sign-in. Please try again.");
    } finally {
      sub.remove();
      setGoogleBusy(false);
    }
  }, [exchange]);

  const clearAuthError = useCallback(() => setAuthError(""), []);

  const value = useMemo(
    () => ({ ready, user, authError, googleBusy, clearAuthError, login, activate, switchRole, refreshUser, googleSignIn, logout }),
    [ready, user, authError, googleBusy, clearAuthError, login, activate, switchRole, refreshUser, googleSignIn, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
