import React, { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bell,
  CalendarRange,
  ChevronLeft,
  ChevronRight,
  Cpu,
  FileSpreadsheet,
  LayoutDashboard,
  LogOut,
  Moon,
  Settings,
  Sun,
  Wrench,
} from "lucide-react";
import { useAuth } from "../hooks/useAuth";
import { useRealtimeSync } from "../hooks/useRealtime";
import { apiFetch } from "../services/api";

interface NavItem {
  to: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  matchPrefixes: string[];
}

const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, matchPrefixes: ["/", "/live-overview"] },
  { to: "/machines", label: "Machines", icon: Cpu, matchPrefixes: ["/machines", "/machine-capacity", "/calendar", "/utilization"] },
  { to: "/jobs", label: "Jobs", icon: Wrench, matchPrefixes: ["/jobs", "/operator", "/urgent", "/paused"] },
  { to: "/planning", label: "Planning", icon: CalendarRange, matchPrefixes: ["/planning", "/capacity-checker", "/schedule"] },
  { to: "/reports", label: "Reports", icon: FileSpreadsheet, matchPrefixes: ["/reports", "/import"] },
];

interface SubTabGroup {
  prefixes: string[];
  tabs: { to: string; label: string }[];
}

const SUB_TAB_GROUPS: SubTabGroup[] = [
  {
    prefixes: ["/machines", "/machine-capacity", "/calendar", "/utilization"],
    tabs: [
      { to: "/machines", label: "Machine Master" },
      { to: "/machine-capacity", label: "Machine Capacity" },
      { to: "/calendar", label: "Calendar & Downtime" },
      { to: "/utilization", label: "Utilization" },
    ],
  },
  {
    prefixes: ["/jobs", "/operator", "/urgent", "/paused"],
    tabs: [
      { to: "/jobs", label: "All Jobs" },
      { to: "/operator", label: "Live Production" },
      { to: "/urgent", label: "Urgent Jobs" },
      { to: "/paused", label: "Paused Jobs" },
    ],
  },
  {
    prefixes: ["/planning", "/capacity-checker", "/schedule"],
    tabs: [
      { to: "/planning", label: "Monthly Planning Grid" },
      { to: "/capacity-checker", label: "Capacity Checker" },
      { to: "/schedule", label: "Machine Schedule (Gantt)" },
    ],
  },
  {
    prefixes: ["/reports", "/import"],
    tabs: [
      { to: "/reports", label: "Reports & Downloads" },
      { to: "/import", label: "Optional Excel Import" },
    ],
  },
  {
    prefixes: ["/settings", "/audit", "/users"],
    tabs: [
      { to: "/settings", label: "Company Settings" },
      { to: "/audit", label: "Audit Logs" },
      { to: "/users", label: "Users & Roles" },
    ],
  },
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
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const [collapsed, setCollapsed] = useState(false);
  const [darkMode, setDarkMode] = useState(false);
  const [showNotifs, setShowNotifs] = useState(false);
  const [nowStr, setNowStr] = useState("");
  const { connected, status: realtimeStatus } = useRealtimeSync(Boolean(user));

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
    enabled: Boolean(user),
    refetchInterval: 30000,
  });

  const markReadMut = useMutation({
    mutationFn: () => apiFetch("/notifications/read-all", { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const unreadCount = notifications.filter((n) => !n.is_read).length;

  const visibleNav = NAV_ITEMS;
  const activeSubGroup = SUB_TAB_GROUPS.find((g) => g.prefixes.includes(location.pathname));

  const isNavItemActive = (item: NavItem) =>
    item.to === "/" ? location.pathname === "/" || location.pathname === "/live-overview" : item.matchPrefixes.includes(location.pathname);

  const handleLogout = async () => {
    await logout();
    navigate("/login");
  };

  return (
    <div className="flex h-screen overflow-hidden bg-slate-100 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      {/* Collapsible Industrial Sidebar */}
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

        <nav className="flex-1 space-y-1 overflow-y-auto px-2 py-3">
          {visibleNav.map((item) => {
            const Icon = item.icon;
            const active = isNavItemActive(item);
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                className={`flex items-center gap-2.5 rounded px-2.5 py-2.5 text-xs font-medium transition-colors ${
                  active
                    ? "bg-navy-700 text-white shadow-xs"
                    : "text-slate-300 hover:bg-navy-900 hover:text-white"
                }`}
                title={collapsed ? item.label : undefined}
              >
                <Icon className="h-4 w-4 shrink-0" />
                {!collapsed && <span className="truncate">{item.label}</span>}
              </NavLink>
            );
          })}
        </nav>

        <div className="space-y-2 border-t border-navy-800 p-2.5 text-[11px] text-slate-400">
          <NavLink
            to="/settings"
            className={`flex items-center gap-2.5 rounded px-2 py-1.5 text-xs font-medium transition-colors ${
              ["/settings", "/audit", "/users"].includes(location.pathname)
                ? "bg-navy-700 text-white"
                : "text-slate-300 hover:bg-navy-900 hover:text-white"
            }`}
            title={collapsed ? "Settings" : undefined}
          >
            <Settings className="h-4 w-4 shrink-0" />
            {!collapsed && <span>Settings</span>}
          </NavLink>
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
                Precision Mechanical Works
              </div>
              <div className="flex items-center gap-3 text-[11px] text-slate-500 dark:text-slate-400">
                <span className="tabular-nums">{nowStr}</span>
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
                <div className="absolute right-0 z-40 mt-2 w-80 rounded-lg border border-slate-200 bg-white shadow-xl dark:border-slate-700 dark:bg-slate-900">
                  <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2 dark:border-slate-700">
                    <span className="text-xs font-semibold">Notifications</span>
                    <button
                      type="button"
                      onClick={() => markReadMut.mutate()}
                      className="text-[11px] font-medium text-blue-600 hover:underline dark:text-blue-400"
                    >
                      Mark all read
                    </button>
                  </div>
                  <div className="max-h-72 divide-y divide-slate-100 overflow-y-auto dark:divide-slate-800">
                    {notifications.length === 0 ? (
                      <div className="p-4 text-center text-xs text-slate-500">No notifications</div>
                    ) : (
                      notifications.map((n) => (
                        <div key={n.id} className={`p-2.5 text-xs ${n.is_read ? "opacity-70" : "bg-blue-50/40 dark:bg-navy-900/40"}`}>
                          <div className="flex items-center gap-1.5 font-semibold">
                            {n.severity === "CRITICAL" && <AlertTriangle className="h-3.5 w-3.5 text-red-600" />}
                            <span>{n.title}</span>
                          </div>
                          <p className="mt-0.5 text-[11px] text-slate-600 dark:text-slate-400">{n.message}</p>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* User Profile */}
            <div className="flex items-center gap-2 border-l border-slate-200 pl-3 dark:border-slate-700">
              <div className="text-right">
                <div className="text-xs font-semibold leading-tight">{user?.full_name}</div>
                <div className="text-[10px] text-slate-500 dark:text-slate-400">
                  {user?.employee_id} • {user?.roles.join(", ")}
                </div>
              </div>
              <button
                type="button"
                onClick={handleLogout}
                className="rounded border border-slate-200 p-1.5 text-slate-600 hover:bg-red-50 hover:text-red-700 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-red-950"
                title="Logout"
              >
                <LogOut className="h-4 w-4" />
              </button>
            </div>
          </div>
        </header>

        {/* Page Body */}
        <main className="flex-1 overflow-y-auto p-4">
          {activeSubGroup && (
            <div className="mb-3 flex flex-wrap gap-1.5 border-b border-slate-200 pb-2 dark:border-slate-800">
              {activeSubGroup.tabs.map((tab) => (
                <NavLink
                  key={tab.to}
                  to={tab.to}
                  className={({ isActive }) =>
                    `rounded px-3 py-1 text-xs font-semibold transition-colors ${
                      isActive
                        ? "bg-navy-800 text-white"
                        : "bg-white text-slate-600 hover:bg-slate-200 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
                    }`
                  }
                >
                  {tab.label}
                </NavLink>
              ))}
            </div>
          )}
          <Outlet />
        </main>
      </div>
    </div>
  );
}

