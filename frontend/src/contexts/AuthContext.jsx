import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { apiFetch, ApiError } from "../services/api";
const AuthContext = createContext(null);
export function AuthProvider({ children }) {
    const [user, setUser] = useState(null);
    const [isLoading, setIsLoading] = useState(true);
    const [blockedInfo, setBlockedInfo] = useState(null);
    const refreshMe = useCallback(async () => {
        try {
            const me = await apiFetch("/auth/me");
            setUser(me);
            if (!me.is_super_admin &&
                me.company &&
                (me.access_state === "EXPIRED" || me.access_state === "SUSPENDED")) {
                setBlockedInfo({
                    detail: me.access_state === "SUSPENDED"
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
            }
            else {
                setBlockedInfo(null);
            }
        }
        catch {
            setUser(null);
        }
        finally {
            setIsLoading(false);
        }
    }, []);
    useEffect(() => {
        refreshMe();
        const onAuthReq = () => {
            setUser(null);
            setBlockedInfo(null);
        };
        const onBlocked = (ev) => {
            const detail = ev.detail;
            if (detail)
                setBlockedInfo(detail);
        };
        window.addEventListener("machinaiq:auth-required", onAuthReq);
        window.addEventListener("machinaiq:license-blocked", onBlocked);
        return () => {
            window.removeEventListener("machinaiq:auth-required", onAuthReq);
            window.removeEventListener("machinaiq:license-blocked", onBlocked);
        };
    }, [refreshMe]);
    const login = useCallback(async (username, password) => {
        try {
            const me = await apiFetch("/auth/login", {
                method: "POST",
                body: JSON.stringify({ username, password }),
            });
            setBlockedInfo(null);
            setUser(me);
            window.dispatchEvent(new CustomEvent("machinaiq:workspace-unlocked"));
            return me;
        }
        catch (err) {
            if (err instanceof ApiError &&
                err.status === 403 &&
                err.data &&
                (err.data.access_state === "EXPIRED" || err.data.access_state === "SUSPENDED")) {
                setBlockedInfo(err.data);
                setUser(null);
                return null;
            }
            throw err;
        }
    }, []);
    const logout = useCallback(async () => {
        try {
            await apiFetch("/auth/logout", { method: "POST" });
        }
        catch {
            // ignore errors during logout
        }
        setUser(null);
        setBlockedInfo(null);
    }, []);
    const clearBlocked = useCallback(() => setBlockedInfo(null), []);
    return (<AuthContext.Provider value={{ user, isLoading, blockedInfo, login, logout, refreshMe, clearBlocked }}>
      {children}
    </AuthContext.Provider>);
}
export function useAuth() {
    const ctx = useContext(AuthContext);
    if (!ctx) {
        throw new Error("useAuth must be used inside AuthProvider");
    }
    return ctx;
}
