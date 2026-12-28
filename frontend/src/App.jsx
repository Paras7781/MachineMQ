import React, { Suspense, lazy, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AppLayout } from "./layouts/AppLayout";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { LoginPage } from "./pages/LoginPage";
import { LicenseBlockedScreen } from "./pages/LicenseBlockedScreen";
import { ActivateAccountPage, ForgotPasswordPage, ResetPasswordPage, VerifyEmailPage } from "./pages/AccountTokenPages";
// Lazy-loaded functional pages for fast startup across shop-floor browsers
const AdminPanelPage = lazy(() => import("./pages/AdminPanelPage").then((m) => ({ default: m.AdminPanelPage })));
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
    const { user, isLoading, blockedInfo, logout } = useAuth();
    const now = new Date();
    const [planningYear, setPlanningYear] = useState(now.getFullYear());
    const [planningMonth, setPlanningMonth] = useState(now.getMonth() + 1);
    if (isLoading) {
        return (<div className="flex min-h-screen items-center justify-center bg-slate-100 text-sm font-medium text-slate-600 dark:bg-slate-950">
        Verifying workspace session...
      </div>);
    }
    if (blockedInfo) {
        return <LicenseBlockedScreen info={blockedInfo} onSignOut={async () => { queryClient.clear(); await logout(); }}/>;
    }
    if (!user) {
        return (<Routes>
          <Route path="/activate" element={<ActivateAccountPage />}/>
          <Route path="/forgot-password" element={<ForgotPasswordPage />}/>
          <Route path="/reset-password" element={<ResetPasswordPage />}/>
          <Route path="/verify-email" element={<VerifyEmailPage />}/>
          <Route path="*" element={<LoginPage />}/>
        </Routes>);
    }
    // Separate owner-only Super Admin Panel (never accessible by normal clients)
    if (user.is_super_admin) {
        return (<Suspense fallback={<div className="p-6 text-sm text-slate-500">Loading owner administration...</div>}>
        <Routes>
          <Route path="/admin" element={<AdminPanelPage />}/>
          <Route path="*" element={<Navigate to="/admin" replace/>}/>
        </Routes>
      </Suspense>);
    }
    return (<Suspense fallback={<div className="p-6 text-sm text-slate-500">Loading module...</div>}>
      <Routes>
        <Route path="/admin" element={<Navigate to="/" replace/>}/>
        <Route path="/verify-email" element={<VerifyEmailPage />}/>
        <Route path="/" element={<AppLayout planningYear={planningYear} planningMonth={planningMonth} setPlanningYear={setPlanningYear} setPlanningMonth={setPlanningMonth}/>}>
          <Route index element={<CapacityDashboardPage planningYear={planningYear} planningMonth={planningMonth}/>}/>
          <Route path="machine-capacity" element={<MachineCapacityPage planningYear={planningYear} planningMonth={planningMonth}/>}/>
          <Route path="capacity-checker" element={<CapacityCheckerPage />}/>
          <Route path="live-overview" element={<DashboardPage planningYear={planningYear} planningMonth={planningMonth}/>}/>
          <Route path="machines" element={<MachinesPage />}/>
          <Route path="jobs" element={<JobsPage />}/>
          <Route path="planning" element={<ProductionPlanningPage planningYear={planningYear} planningMonth={planningMonth}/>}/>
          <Route path="schedule" element={<GanttSchedulePage />}/>
          <Route path="operator" element={<OperatorWorkspacePage planningYear={planningYear} planningMonth={planningMonth}/>}/>
          <Route path="paused" element={<JobsPage fixedStatus="PAUSED"/>}/>
          <Route path="urgent" element={<UrgentJobsPage />}/>
          <Route path="calendar" element={<CapacityCalendarPage planningYear={planningYear}/>}/>
          <Route path="utilization" element={<UtilizationPage planningYear={planningYear} planningMonth={planningMonth}/>}/>
          <Route path="reports" element={<ReportsPage planningYear={planningYear} planningMonth={planningMonth}/>}/>
          <Route path="import" element={<ExcelImportPage />}/>
          <Route path="audit" element={<AuditLogsPage />}/>
          <Route path="settings" element={<SettingsPage />}/>
          <Route path="*" element={<Navigate to="/" replace/>}/>
        </Route>
      </Routes>
    </Suspense>);
}
export function App() {
    return (<QueryClientProvider client={queryClient}>
      <AuthProvider>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>);
}
export default App;
