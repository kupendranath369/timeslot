import * as Linking from "expo-linking";
import * as WebBrowser from "expo-web-browser";
import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { Platform } from "react-native";

import { api, clearResourceTokenCache, getApiToken, setApiToken, setUnauthorizedHandler, TOKEN_KEY } from "@/src/api";
import { queryClient } from "@/src/query-client";
import { connectivity } from "@/src/utils/connectivity";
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
  prefix?: string;
  date_of_birth?: string;
  gender?: string;
  blood_group?: string;
  address?: {
    house_flat?: string;
    street_locality?: string;
    city_town_village?: string;
    district?: string;
    state?: string;
    pin_code?: string;
  };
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
  googleEnabled: boolean;
  clearAuthError: () => void;
  login: (identifier: string, password: string, orgCode?: string) => Promise<User>;
  applySession: (res: AuthResponse) => Promise<User>;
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

const GOOGLE_CLIENT_ID = (process.env.EXPO_PUBLIC_GOOGLE_CLIENT_ID ?? "").trim();

function extractIdToken(url?: string | null) {
  const m = url?.match(/[?#&]id_token=([^&#]+)/);
  return m ? decodeURIComponent(m[1]) : null;
}

function cleanWebUrl() {
  if (Platform.OS !== "web" || typeof window === "undefined") return;
  const u = new URL(window.location.href);
  u.searchParams.delete("session_id");
  u.searchParams.delete("id_token");
  const hash = u.hash
    .replace(/^#/, "")
    .split("&")
    .filter((p) => p && !p.startsWith("session_id=") && !p.startsWith("id_token=") && !p.startsWith("state="))
    .join("&");
  u.hash = hash ? `#${hash}` : "";
  window.history.replaceState(window.history.state, "", u.toString());
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [user, setUser] = useState<User | null>(null);
  const [authError, setAuthError] = useState("");
  const [googleBusy, setGoogleBusy] = useState(false);

  const clearWebPendingPunchAttempts = () => {
    if (Platform.OS !== "web" || typeof window === "undefined" || !window.sessionStorage) return;
    try {
      const toRemove: string[] = [];
      for (let i = 0; i < window.sessionStorage.length; i++) {
        const k = window.sessionStorage.key(i);
        if (k && k.startsWith("clockin_pending_punch_attempt_")) toRemove.push(k);
      }
      for (const k of toRemove) window.sessionStorage.removeItem(k);
    } catch {}
  };

  const saveSession = useCallback(async (res: AuthResponse) => {
    clearResourceTokenCache();
    clearWebPendingPunchAttempts();
    await queryClient.cancelQueries();
    queryClient.clear();
    setApiToken(res.access_token);
    await storage.secureSet(TOKEN_KEY, res.access_token);
    setAuthError("");
    setUser(res.user);
    return res.user;
  }, []);

  const logout = useCallback(async () => {
    try {
      await api("/auth/logout", { method: "POST" });
    } catch {}
    clearResourceTokenCache();
    clearWebPendingPunchAttempts();
    setApiToken(null);
    await storage.secureRemove(TOKEN_KEY);
    await queryClient.cancelQueries();
    queryClient.clear();
    setUser(null);
    // On web, replace current history entry with a clean reload to /login so
    // browser Back/Forward cannot expose any transient DOM or toast from the prior session.
    if (Platform.OS === "web" && typeof window !== "undefined" && window.location.pathname !== "/login") {
      window.location.replace("/login");
    }
  }, []);

  const exchangeGoogleIdToken = useCallback(
    async (idToken: string) => {
      if (sentSessionIds.has(idToken)) return false;
      sentSessionIds.add(idToken);
      setGoogleBusy(true);
      try {
        await saveSession(await api<AuthResponse>("/auth/google", { body: { id_token: idToken } }));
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
        } catch (err: any) {
          // Only clear stored session on explicit auth rejection (401/403); preserve token on transient cold-start/offline errors
          const st = err?.status ?? 0;
          if (st === 401 || st === 403) {
            setApiToken(null);
            await storage.secureRemove(TOKEN_KEY);
          }
        }
      }
      setReady(true);
    })();
    const unsubRecovery = connectivity.onRecovered(() => {
      if (getApiToken()) {
        api<User>("/auth/me")
          .then((u) => setUser(u))
          .catch(() => {});
      }
    });
    if (Platform.OS === "web") {
      return () => unsubRecovery();
    }
    const sub = Linking.addEventListener("url", ({ url }) => {
      const id = extractSessionId(url);
      if (id) exchange(id);
    });
    return () => {
      unsubRecovery();
      sub.remove();
    };
  }, [logout, exchange]);

  const login = useCallback(
    async (identifier: string, password: string, orgCode?: string) =>
      saveSession(
        await api<AuthResponse>("/auth/login", {
          body: { email: identifier, password, ...(orgCode?.trim() ? { org_code: orgCode.trim() } : {}) },
        }),
      ),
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
    if (!GOOGLE_CLIENT_ID) {
      setAuthError("Google sign-in is not configured. Please sign in with your email and password.");
      return;
    }
    if (Platform.OS === "web" && typeof window !== "undefined") {
      const redirectUri = `${window.location.origin}/login`;
      const nonce = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      const params = new URLSearchParams({
        client_id: GOOGLE_CLIENT_ID,
        redirect_uri: redirectUri,
        response_type: "id_token",
        scope: "openid email profile",
        nonce,
        prompt: "select_account",
      });
      window.location.href = `https://accounts.google.com/o/oauth2/v2/auth?${params.toString()}`;
      return;
    }
    setAuthError("Use email and password on mobile until native Google OAuth redirect is configured.");
  }, []);

  useEffect(() => {
    if (Platform.OS !== "web" || typeof window === "undefined") return;
    const idTok = extractIdToken(window.location.href);
    if (idTok) {
      Promise.resolve().then(() => exchangeGoogleIdToken(idTok));
    }
  }, [exchangeGoogleIdToken]);

  const clearAuthError = useCallback(() => setAuthError(""), []);

  const value = useMemo(
    () => ({ ready, user, authError, googleBusy, googleEnabled: !!GOOGLE_CLIENT_ID, clearAuthError, login, applySession: saveSession, activate, switchRole, refreshUser, googleSignIn, logout }),
    [ready, user, authError, googleBusy, clearAuthError, login, saveSession, activate, switchRole, refreshUser, googleSignIn, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
