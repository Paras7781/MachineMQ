import React, { Suspense, lazy, useEffect, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AppLayout } from "./layouts/AppLayout";
import { apiFetch, getWorkspaceAccessToken, setWorkspaceAccessToken } from "./services/api";

// Lazy-loaded functional pages for fast startup across shop-floor browsers
const CapacityDashboardPage = lazy(() => import("./pages/CapacityDashboardPage").then((m) => ({ default: m.CapacityDashboardPage })));
const MachineCapacityPage = lazy(() => import("./pages/MachineCapacityPage").then((m) => ({ default: m.MachineCapacityPage })));
const CapacityCheckerPage = lazy(() => import("./pages/CapacityCheckerPage").then((m) => ({ default: m.CapacityCheckerPage })));
const DashboardPage = lazy(() => import("./pages/DashboardPage").then((m) => ({ default: m.DashboardPage })));
const MachinesPage = lazy(() => import("./pages/MachinesPage").then((m) => ({ default: m.MachinesPage })));
const JobsPage = lazy(() => import("./pages/JobsPage").then((m) => ({ default: m.JobsPage })));
const ProductionPlanningPage = lazy(() => import("./pages/ProductionPlanningPage").then((m) => ({ default: m.ProductionPlanningPage })));
const GanttSchedulePage = lazy(() => import("./pages/GanttSchedulePage").then((m) => ({ default: m.GanttSchedulePage })));
const OperatorWorkspacePage = lazy(() => import("./pages/OperatorWorkspacePage").then((m) => ({ default: m.OperatorWorkspacePage })));
const UrgentJobsPage = lazy(() => import("./pages/UrgentJobsPage").then((m) => ({ default: m.UrgentJobsPage })));
const CapacityCalendarPage = lazy(() => import("./pages/CapacityCalendarPage").then((m) => ({ default: m.CapacityCalendarPage })));
const UtilizationPage = lazy(() => import("./pages/UtilizationPage").then((m) => ({ default: m.UtilizationPage })));
const ReportsPage = lazy(() => import("./pages/ReportsPage").then((m) => ({ default: m.ReportsPage })));
const ExcelImportPage = lazy(() => import("./pages/ExcelImportPage").then((m) => ({ default: m.ExcelImportPage })));
const AuditLogsPage = lazy(() => import("./pages/AuditLogsPage").then((m) => ({ default: m.AuditLogsPage })));
const SettingsPage = lazy(() => import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage })));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      retry: 1,
    },
  },
});

function AppRoutes() {
  const now = new Date();
  const [planningYear, setPlanningYear] = useState(now.getFullYear());
  const [planningMonth, setPlanningMonth] = useState(now.getMonth() + 1);
  const [locked, setLocked] = useState(false);
  const [passcodeInput, setPasscodeInput] = useState("");
  const [unlockErr, setUnlockErr] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const checkLock = () => {
      apiFetch<{ passcode_enabled: boolean; unlocked?: boolean }>("/workspace/security")
        .then((res) => {
          if (active && res?.passcode_enabled && res.unlocked === false && !getWorkspaceAccessToken()) {
            setLocked(true);
          } else if (active && res?.passcode_enabled && res.unlocked === undefined && !getWorkspaceAccessToken()) {
            setLocked(true);
          }
        })
        .catch(() => {
          // Do not block UI if endpoint not yet reachable in unit tests
        });
    };
    checkLock();
    const onLocked = () => setLocked(true);
    window.addEventListener("machinaiq:workspace-locked", onLocked);
    return () => {
      active = false;
      window.removeEventListener("machinaiq:workspace-locked", onLocked);
    };
  }, []);

  if (locked) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-100 p-4 dark:bg-slate-950">
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            setUnlockErr(null);
            try {
              const res = await apiFetch<{ unlocked: boolean; access_token: string }>("/workspace/unlock", {
                method: "POST",
                body: JSON.stringify({ passcode: passcodeInput }),
              });
              setWorkspaceAccessToken(res.access_token || "");
              setLocked(false);
              setPasscodeInput("");
              window.dispatchEvent(new CustomEvent("machinaiq:workspace-unlocked"));
              queryClient.invalidateQueries();
            } catch (err: any) {
              setUnlockErr(err?.message || "Invalid workspace passcode");
            }
          }}
          className="w-full max-w-sm rounded-lg border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900"
        >
          <h1 className="text-base font-bold text-navy-950 dark:text-white">MachinaIQ Shared Workspace</h1>
          <p className="mt-1 text-xs text-slate-500">Enter the company workspace passcode to continue.</p>
          {unlockErr && <div className="mt-3 rounded border border-red-300 bg-red-50 p-2 text-xs text-red-700">{unlockErr}</div>}
          <input
            type="password"
            value={passcodeInput}
            onChange={(e) => setPasscodeInput(e.target.value)}
            placeholder="Workspace passcode"
            className="mt-3 w-full rounded border border-slate-300 px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-800"
            autoFocus
          />
          <button
            type="submit"
            className="mt-3 w-full rounded bg-navy-800 py-2 text-xs font-semibold text-white hover:bg-navy-700"
          >
            Unlock Shared Workspace
          </button>
        </form>
      </div>
    );
  }

  return (
    <Suspense fallback={<div className="p-6 text-sm text-slate-500">Loading module...</div>}>
      <Routes>
        <Route
          path="/"
          element={
            <AppLayout
              planningYear={planningYear}
              planningMonth={planningMonth}
              setPlanningYear={setPlanningYear}
              setPlanningMonth={setPlanningMonth}
            />
          }
        >
          <Route index element={<CapacityDashboardPage planningYear={planningYear} planningMonth={planningMonth} />} />
          <Route path="machine-capacity" element={<MachineCapacityPage planningYear={planningYear} planningMonth={planningMonth} />} />
          <Route path="capacity-checker" element={<CapacityCheckerPage />} />
          <Route path="live-overview" element={<DashboardPage planningYear={planningYear} planningMonth={planningMonth} />} />
          <Route path="machines" element={<MachinesPage />} />
          <Route path="jobs" element={<JobsPage />} />
          <Route path="planning" element={<ProductionPlanningPage planningYear={planningYear} planningMonth={planningMonth} />} />
          <Route path="schedule" element={<GanttSchedulePage />} />
          <Route path="operator" element={<OperatorWorkspacePage planningYear={planningYear} planningMonth={planningMonth} />} />
          <Route path="paused" element={<JobsPage fixedStatus="PAUSED" />} />
          <Route path="urgent" element={<UrgentJobsPage />} />
          <Route path="calendar" element={<CapacityCalendarPage planningYear={planningYear} />} />
          <Route path="utilization" element={<UtilizationPage planningYear={planningYear} planningMonth={planningMonth} />} />
          <Route path="reports" element={<ReportsPage planningYear={planningYear} planningMonth={planningMonth} />} />
          <Route path="import" element={<ExcelImportPage />} />
          <Route path="audit" element={<AuditLogsPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </Suspense>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  );
}

export default App;
