import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { apiFetch, ApiError, BlockedLicenseInfo } from "../services/api";

export interface CompanyLicense {
  company_id: number;
  company_code: string;
  company_name: string;
  timezone: string;
  license_type: "DEMO" | "PURCHASED";
  license_status: "ACTIVE" | "SUSPENDED";
  access_state: "ACTIVE_DEMO" | "ACTIVE_PURCHASED" | "EXPIRED" | "SUSPENDED";
  is_lifetime: boolean;
  trial_started_at?: string | null;
  license_starts_at?: string | null;
  expires_at?: string | null;
  days_remaining?: number | null;
  suspended_at?: string | null;
  suspension_reason?: string | null;
  retention_days: number;
}

export interface AuthUser {
  id: number;
  username: string;
  full_name: string;
  email?: string | null;
  employee_id: string;
  is_super_admin: boolean;
  must_change_password: boolean;
  owner_contact?: string;
  access_state: "OWNER_ADMIN" | "ACTIVE_DEMO" | "ACTIVE_PURCHASED" | "EXPIRED" | "SUSPENDED";
  company: CompanyLicense | null;
}

interface AuthContextValue {
  user: AuthUser | null;
  isLoading: boolean;
  blockedInfo: BlockedLicenseInfo | null;
  login: (username: string, password: string) => Promise<AuthUser | null>;
  logout: () => Promise<void>;
  refreshMe: () => Promise<void>;
  clearBlocked: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [blockedInfo, setBlockedInfo] = useState<BlockedLicenseInfo | null>(null);

  const refreshMe = useCallback(async () => {
    try {
      const me = await apiFetch<AuthUser>("/auth/me");
      setUser(me);
      if (
        !me.is_super_admin &&
        me.company &&
        (me.access_state === "EXPIRED" || me.access_state === "SUSPENDED")
      ) {
        setBlockedInfo({
          detail:
            me.access_state === "SUSPENDED"
              ? `Access for ${me.company.company_name} is currently suspended.`
              : `Your ${me.company.license_type === "DEMO" ? "demo" : "license"} has expired.`,
          access_state: me.access_state,
          license_type: me.company.license_type,
          company_name: me.company.company_name,
          company_code: me.company.company_code,
          expires_at: me.company.expires_at,
          suspension_reason: me.company.suspension_reason,
          retention_days: me.company.retention_days,
          owner_contact: me.owner_contact,
        });
      } else {
        setBlockedInfo(null);
      }
    } catch {
      setUser(null);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    refreshMe();
    const onAuthReq = () => {
      setUser(null);
      setBlockedInfo(null);
    };
    const onBlocked = (ev: Event) => {
      const detail = (ev as CustomEvent<BlockedLicenseInfo>).detail;
      if (detail) setBlockedInfo(detail);
    };
    window.addEventListener("machinaiq:auth-required", onAuthReq);
    window.addEventListener("machinaiq:license-blocked", onBlocked);
    return () => {
      window.removeEventListener("machinaiq:auth-required", onAuthReq);
      window.removeEventListener("machinaiq:license-blocked", onBlocked);
    };
  }, [refreshMe]);

  const login = useCallback(async (username: string, password: string): Promise<AuthUser | null> => {
    try {
      const me = await apiFetch<AuthUser & { access_token?: string }>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      setBlockedInfo(null);
      setUser(me);
      window.dispatchEvent(new CustomEvent("machinaiq:workspace-unlocked"));
      return me;
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.status === 403 &&
        err.data &&
        (err.data.access_state === "EXPIRED" || err.data.access_state === "SUSPENDED")
      ) {
        setBlockedInfo(err.data as BlockedLicenseInfo);
        setUser(null);
        return null;
      }
      throw err;
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch {
      // ignore errors during logout
    }
    setUser(null);
    setBlockedInfo(null);
  }, []);

  const clearBlocked = useCallback(() => setBlockedInfo(null), []);

  return (
    <AuthContext.Provider value={{ user, isLoading, blockedInfo, login, logout, refreshMe, clearBlocked }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
