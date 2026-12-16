import React, { Suspense, lazy, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "./hooks/useAuth";
import { AppLayout } from "./layouts/AppLayout";
import { LoginPage } from "./pages/LoginPage";

// Lazy-loaded pages for optimal industrial desktop startup performance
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
const UsersRolesPage = lazy(() => import("./pages/UsersRolesPage").then((m) => ({ default: m.UsersRolesPage })));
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

function ProtectedRoute({ permission, children }: { permission?: string; children: React.ReactNode }) {
  const { user, loading, hasPermission } = useAuth();
  if (loading) {
    return <div className="flex h-screen items-center justify-center text-sm text-slate-500">Loading MachinaIQ...</div>;
  }
  if (!user) {
    return <Navigate to="/login" replace />;
  }
  if (permission && !hasPermission(permission)) {
    return <div className="p-6 text-sm text-red-700">Access denied. You lack permission: {permission}</div>;
  }
  return <>{children}</>;
}

function AppRoutes() {
  const now = new Date();
  const [planningYear, setPlanningYear] = useState(now.getFullYear());
  const [planningMonth, setPlanningMonth] = useState(now.getMonth() + 1);

  return (
    <Suspense fallback={<div className="p-6 text-sm text-slate-500">Loading module...</div>}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          path="/"
          element={
            <ProtectedRoute>
              <AppLayout
                planningYear={planningYear}
                planningMonth={planningMonth}
                setPlanningYear={setPlanningYear}
                setPlanningMonth={setPlanningMonth}
              />
            </ProtectedRoute>
          }
        >
          <Route index element={<CapacityDashboardPage planningYear={planningYear} planningMonth={planningMonth} />} />
          <Route path="machine-capacity" element={<ProtectedRoute permission="machines:view"><MachineCapacityPage planningYear={planningYear} planningMonth={planningMonth} /></ProtectedRoute>} />
          <Route path="capacity-checker" element={<ProtectedRoute permission="planning:view"><CapacityCheckerPage /></ProtectedRoute>} />
          <Route path="live-overview" element={<ProtectedRoute permission="dashboard:view"><DashboardPage planningYear={planningYear} planningMonth={planningMonth} /></ProtectedRoute>} />
          <Route path="machines" element={<ProtectedRoute permission="machines:view"><MachinesPage /></ProtectedRoute>} />
          <Route path="jobs" element={<ProtectedRoute permission="jobs:view"><JobsPage /></ProtectedRoute>} />
          <Route path="planning" element={<ProtectedRoute permission="planning:view"><ProductionPlanningPage planningYear={planningYear} planningMonth={planningMonth} /></ProtectedRoute>} />
          <Route path="schedule" element={<ProtectedRoute permission="planning:view"><GanttSchedulePage /></ProtectedRoute>} />
          <Route path="operator" element={<ProtectedRoute permission="execution:view"><OperatorWorkspacePage planningYear={planningYear} planningMonth={planningMonth} /></ProtectedRoute>} />
          <Route path="paused" element={<ProtectedRoute permission="jobs:view"><JobsPage fixedStatus="PAUSED" /></ProtectedRoute>} />
          <Route path="urgent" element={<ProtectedRoute permission="jobs:view"><UrgentJobsPage /></ProtectedRoute>} />
          <Route path="calendar" element={<ProtectedRoute permission="calendar:view"><CapacityCalendarPage planningYear={planningYear} /></ProtectedRoute>} />
          <Route path="utilization" element={<ProtectedRoute permission="utilization:view"><UtilizationPage planningYear={planningYear} planningMonth={planningMonth} /></ProtectedRoute>} />
          <Route path="reports" element={<ProtectedRoute permission="reports:view"><ReportsPage planningYear={planningYear} planningMonth={planningMonth} /></ProtectedRoute>} />
          <Route path="import" element={<ProtectedRoute permission="imports:view"><ExcelImportPage /></ProtectedRoute>} />
          <Route path="users" element={<ProtectedRoute permission="users:view"><UsersRolesPage /></ProtectedRoute>} />
          <Route path="audit" element={<ProtectedRoute permission="audit:view"><AuditLogsPage /></ProtectedRoute>} />
          <Route path="settings" element={<ProtectedRoute permission="settings:view"><SettingsPage /></ProtectedRoute>} />
        </Route>
      </Routes>
    </Suspense>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>
  );
}

export default App;

