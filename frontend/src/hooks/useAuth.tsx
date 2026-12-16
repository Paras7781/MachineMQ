import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { apiFetch, setAccessToken } from "../services/api";
import type { UserSummary } from "../types";

interface AuthContextValue {
  user: UserSummary | null;
  loading: boolean;
  login: (usernameOrEmp: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  hasPermission: (perm: string) => boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<UserSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const authGeneration = useRef(0);

  useEffect(() => {
    let active = true;
    const generation = authGeneration.current;
    apiFetch<UserSummary>("/auth/me")
      .then((u) => {
        if (active && generation === authGeneration.current) setUser(u);
      })
      .catch(() => {
        if (active && generation === authGeneration.current) setUser(null);
      })
      .finally(() => {
        if (active && generation === authGeneration.current) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const login = useCallback(async (usernameOrEmp: string, password: string) => {
    const generation = ++authGeneration.current;
    try {
      const res = await apiFetch<{ access_token: string; user: UserSummary }>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ username_or_employee_id: usernameOrEmp, password }),
      });
      if (generation === authGeneration.current) {
        setAccessToken(res.access_token);
        setUser(res.user);
      }
    } finally {
      if (generation === authGeneration.current) setLoading(false);
    }
  }, []);

  const logout = useCallback(async () => {
    ++authGeneration.current;
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } finally {
      setAccessToken(null);
      setUser(null);
    }
  }, []);

  const hasPermission = useCallback(
    (perm: string) => {
      if (!user) return false;
      return user.permissions.includes(perm);
    },
    [user]
  );

  return (
    <AuthContext.Provider value={{ user, loading, login, logout, hasPermission }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

