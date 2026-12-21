import React, { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Bell,
  Calculator,
  CalendarDays,
  CalendarRange,
  ChevronLeft,
  ChevronRight,
  Clock,
  Cpu,
  FileSpreadsheet,
  GanttChartSquare,
  Gauge,
  History,
  LayoutDashboard,
  LogOut,
  Moon,
  PauseCircle,
  Settings,
  Sun,
  Trash2,
  Upload,
  Wrench,
  Zap,
} from "lucide-react";
import { useRealtimeSync } from "../hooks/useRealtime";
import { useAuth } from "../contexts/AuthContext";
import { apiFetch } from "../services/api";

interface NavItem {
  to: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}

const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Capacity Dashboard", icon: LayoutDashboard },
  { to: "/live-overview", label: "Shop Overview", icon: Activity },
  { to: "/machines", label: "Machines", icon: Cpu },
  { to: "/machine-capacity", label: "Machine Capacity", icon: Gauge },
  { to: "/capacity-checker", label: "Capacity Checker", icon: Calculator },
  { to: "/jobs", label: "Tool Jobs", icon: Wrench },
  { to: "/planning", label: "Production Planning", icon: CalendarRange },
  { to: "/schedule", label: "Gantt Schedule", icon: GanttChartSquare },
  { to: "/operator", label: "Operator Workspace", icon: Clock },
  { to: "/paused", label: "Paused Jobs", icon: PauseCircle },
  { to: "/urgent", label: "Urgent Jobs", icon: Zap },
  { to: "/calendar", label: "Capacity Calendar", icon: CalendarDays },
  { to: "/utilization", label: "Machine Utilization", icon: BarChart3 },
  { to: "/reports", label: "Reports", icon: FileSpreadsheet },
  { to: "/import", label: "Excel Import", icon: Upload },
  { to: "/audit", label: "Audit Logs", icon: History },
  { to: "/settings", label: "Settings", icon: Settings },
];

export interface PlanningContextState {
  planningYear: number;
  planningMonth: number;
  setPlanningYear: (y: number) => void;
  setPlanningMonth: (m: number) => void;
}

export function AppLayout({
  planningYear,
  planningMonth,
  setPlanningYear,
  setPlanningMonth,
}: PlanningContextState) {
  const queryClient = useQueryClient();
  const { user, logout } = useAuth();
  const [collapsed, setCollapsed] = useState(false);
  const demoInfo = user?.company && user.access_state === "ACTIVE_DEMO" ? user.company : null;
  const [darkMode, setDarkMode] = useState(false);
  const [showNotifs, setShowNotifs] = useState(false);
  const [nowStr, setNowStr] = useState("");
  const { connected, status: realtimeStatus } = useRealtimeSync(true);

  useEffect(() => {
    const updateClock = () => {
      const now = new Date();
      setNowStr(
        now.toLocaleString("en-IN", {
          day: "2-digit",
          month: "short",
          year: "numeric",
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        })
      );
    };
    updateClock();
    const t = setInterval(updateClock, 1000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", darkMode);
  }, [darkMode]);

  const { data: notifications = [] } = useQuery({
    queryKey: ["notifications"],
    queryFn: () => apiFetch<any[]>("/notifications"),
    refetchInterval: 30000,
  });

  const markReadMut = useMutation({
    mutationFn: () => apiFetch("/notifications/read-all", { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const deleteNotifMut = useMutation({
    mutationFn: (id: number) => apiFetch(`/notifications/${id}`, { method: "DELETE" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const clearNotifsMut = useMutation({
    mutationFn: (readOnly: boolean) => apiFetch(`/notifications?read_only=${readOnly}`, { method: "DELETE" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const unreadCount = notifications.filter((n) => !n.is_read).length;

  return (
    <div className="flex h-screen overflow-hidden bg-slate-100 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      {/* Collapsible Industrial Sidebar (All functional pages accessible without login) */}
      <aside
        className={`flex flex-col border-r border-navy-900 bg-navy-950 text-slate-200 transition-all duration-150 ${
          collapsed ? "w-16" : "w-60"
        }`}
      >
        <div className="flex h-14 items-center justify-between border-b border-navy-800 px-3">
          {!collapsed && (
            <div className="flex items-center gap-2">
              <div className="flex h-8 w-8 items-center justify-center rounded bg-blue-600 font-bold text-white">
                M
              </div>
              <div>
                <div className="text-sm font-bold tracking-tight text-white">MachinaIQ</div>
                <div className="text-[10px] uppercase tracking-wider text-slate-400">Shop Scheduler</div>
              </div>
            </div>
          )}
          <button
            type="button"
            onClick={() => setCollapsed((c) => !c)}
            className="rounded p-1.5 text-slate-400 hover:bg-navy-800 hover:text-white"
            aria-label="Toggle sidebar"
          >
            {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
          </button>
        </div>

        <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 py-2.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                className={({ isActive }) =>
                  `flex items-center gap-2.5 rounded px-2.5 py-2 text-xs font-medium transition-colors ${
                    isActive
                      ? "bg-navy-700 text-white shadow-xs"
                      : "text-slate-300 hover:bg-navy-900 hover:text-white"
                  }`
                }
                title={collapsed ? item.label : undefined}
              >
                <Icon className="h-4 w-4 shrink-0" />
                {!collapsed && <span className="truncate">{item.label}</span>}
              </NavLink>
            );
          })}
        </nav>

        <div className="border-t border-navy-800 p-2.5 text-[11px] text-slate-400">
          <div className="flex items-center gap-2 px-1">
            <span className={`h-2 w-2 rounded-full ${connected ? "bg-emerald-400" : "bg-amber-400"}`} />
            {!collapsed && (
              <span>
                {realtimeStatus === "connected"
                  ? "Connected"
                  : realtimeStatus === "reconnecting"
                  ? "Reconnecting — data may be outdated"
                  : "Disconnected — data may be outdated"}
              </span>
            )}
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex flex-1 flex-col overflow-hidden">
        {/* Industrial Header */}
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-slate-200 bg-white px-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-4">
            <div>
              <div className="text-sm font-semibold text-navy-900 dark:text-white">
                {user?.company?.company_name || "MachinaIQ Workspace"}
              </div>
              <div className="flex items-center gap-3 text-[11px] text-slate-500 dark:text-slate-400">
                <span className="tabular-nums">{nowStr}</span>
                <span>•</span>
                <span>{user?.company ? `${user.company.company_code} Workspace` : "Shop-Floor Capacity Workspace"}</span>
                {demoInfo && (
                  <>
                    <span>•</span>
                    <span
                      data-testid="demo-expiry-banner"
                      className="rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-800 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-200"
                    >
                      Demo: {demoInfo.days_remaining !== null && demoInfo.days_remaining !== undefined ? `${demoInfo.days_remaining}d remaining` : "Active"}
                      {demoInfo.expires_at ? ` (ends ${new Date(demoInfo.expires_at).toLocaleDateString("en-IN", { day: "2-digit", month: "short" })})` : ""}
                    </span>
                  </>
                )}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-3">
            {/* Planning Month Selector */}
            <div className="flex items-center gap-1.5 rounded border border-slate-300 bg-slate-50 px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-800">
              <span className="text-slate-500 dark:text-slate-400">Plan:</span>
              <select
                aria-label="Planning Month"
                value={planningMonth}
                onChange={(e) => setPlanningMonth(Number(e.target.value))}
                className="bg-transparent font-medium focus:outline-none"
              >
                {Array.from({ length: 12 }, (_, i) => i + 1).map((m) => (
                  <option key={m} value={m} className="dark:bg-slate-900">
                    {new Date(2026, m - 1, 1).toLocaleString("en-US", { month: "short" })}
                  </option>
                ))}
              </select>
              <select
                aria-label="Planning Year"
                value={planningYear}
                onChange={(e) => setPlanningYear(Number(e.target.value))}
                className="bg-transparent font-medium focus:outline-none"
              >
                {[2025, 2026, 2027, 2028].map((y) => (
                  <option key={y} value={y} className="dark:bg-slate-900">
                    {y}
                  </option>
                ))}
              </select>
            </div>

            {/* Dark Mode Toggle */}
            <button
              type="button"
              onClick={() => setDarkMode((d) => !d)}
              className="rounded border border-slate-200 p-1.5 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
              aria-label="Toggle theme"
            >
              {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>

            {/* Sign Out */}
            <button
              type="button"
              onClick={async () => {
                queryClient.clear();
                await logout();
              }}
              className="inline-flex items-center gap-1 rounded border border-slate-200 px-2 py-1.5 text-[11px] font-medium text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
              title="Sign Out"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Sign Out</span>
            </button>

            {/* Notification Bell */}
            <div className="relative">
              <button
                type="button"
                onClick={() => setShowNotifs((s) => !s)}
                className="relative rounded border border-slate-200 p-1.5 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                aria-label="Notifications"
              >
                <Bell className="h-4 w-4" />
                {unreadCount > 0 && (
                  <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-red-600 px-1 text-[10px] font-bold text-white">
                    {unreadCount}
                  </span>
                )}
              </button>
              {showNotifs && (
                <div className="absolute right-0 z-40 mt-2 w-80 max-w-[calc(100vw-2rem)] rounded-lg border border-slate-200 bg-white shadow-xl dark:border-slate-700 dark:bg-slate-900">
                  <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2 dark:border-slate-700">
                    <span className="text-xs font-semibold">Notifications</span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => markReadMut.mutate()}
                        className="text-[11px] font-medium text-blue-600 hover:underline dark:text-blue-400"
                      >
                        Mark all read
                      </button>
                      {notifications.length > 0 && (
                        <button
                          type="button"
                          onClick={() => clearNotifsMut.mutate(false)}
                          className="text-[11px] font-medium text-red-600 hover:underline dark:text-red-400"
                        >
                          Clear all
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="max-h-72 divide-y divide-slate-100 overflow-y-auto dark:divide-slate-800">
                    {notifications.length === 0 ? (
                      <div className="p-4 text-center text-xs text-slate-500">No notifications</div>
                    ) : (
                      notifications.map((n) => (
                        <div key={n.id} className={`flex items-start justify-between gap-2 p-2.5 text-xs ${n.is_read ? "opacity-70" : "bg-blue-50/40 dark:bg-navy-900/40"}`}>
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5 font-semibold">
                              {n.severity === "CRITICAL" && <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-red-600" />}
                              <span className="truncate">{n.title}</span>
                            </div>
                            <p className="mt-0.5 text-[11px] text-slate-600 dark:text-slate-400">{n.message}</p>
                          </div>
                          <button
                            type="button"
                            onClick={() => deleteNotifMut.mutate(n.id)}
                            aria-label={`Delete notification ${n.title}`}
                            title="Delete notification"
                            className="shrink-0 rounded p-1 text-slate-400 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/40"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        </header>

        {/* Page Body */}
        <main className="flex-1 overflow-y-auto p-4">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
