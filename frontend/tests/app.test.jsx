import React from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AppLayout } from "../src/layouts/AppLayout";
import { AuthProvider } from "../src/contexts/AuthContext";
import { CapacityDashboardPage } from "../src/pages/CapacityDashboardPage";
import { CapacityCalendarPage } from "../src/pages/CapacityCalendarPage";
import { CapacityCheckerPage } from "../src/pages/CapacityCheckerPage";
import { MachinesPage } from "../src/pages/MachinesPage";
import { ProductionPlanningPage } from "../src/pages/ProductionPlanningPage";
import { JobsPage } from "../src/pages/JobsPage";
import { OperatorWorkspacePage } from "../src/pages/OperatorWorkspacePage";
import { ReportsPage } from "../src/pages/ReportsPage";
import { SettingsPage } from "../src/pages/SettingsPage";
import { formatIstDateTime, formatIstTime, toIstDatetimeLocalValue } from "../src/utils/time";
import * as apiModule from "../src/services/api";
import { StatusBadge, PriorityBadge, ProgressBar } from "../src/components/ui/Badges";
import { LiveTimer, formatHms } from "../src/components/ui/LiveTimer";
globalThis.ResizeObserver = class ResizeObserver {
    observe() { }
    unobserve() { }
    disconnect() { }
};
vi.mock("../src/hooks/useRealtime", () => ({
    useRealtimeSync: () => ({ connected: true, status: "connected" }),
}));
vi.mock("../src/services/api", () => ({
    apiFetch: vi.fn().mockImplementation((path) => {
        if (path === "/machines" ||
            path.startsWith("/machines?") ||
            path === "/machines/families" ||
            path === "/machines/categories" ||
            path === "/calendar/shifts" ||
            path.startsWith("/calendar/holidays") ||
            path === "/calendar/exceptions" ||
            path === "/calendar/downtime") {
            return Promise.resolve([]);
        }
        if (path === "/settings")
            return Promise.resolve([]);
        if (path === "/tools-catalog/tree")
            return Promise.resolve({ tools: [] });
        if (path.startsWith("/tools-catalog/groups"))
            return Promise.resolve({ groups: [] });
        if (path.startsWith("/tools-catalog/eligible-items"))
            return Promise.resolve({ items: [] });
        return Promise.resolve({
            period: "monthly",
            start_date: "2026-12-01",
            end_date: "2026-12-31",
            summary: {
                total_daily_capacity_hours: 0,
                total_weekly_capacity_hours: 0,
                total_monthly_capacity_hours: 0,
                gross_capacity_hours: 0,
                unavailable_hours: 0,
                net_available_capacity_hours: 0,
                allocated_machining_hours: 0,
                confirmed_productive_hours: 0,
                remaining_job_workload_hours: 0,
                unallocated_capacity_hours: 0,
                planned_utilization_pct: null,
                actual_utilization_pct: null,
                overloaded_machines_count: 0,
                underutilized_machines_count: 0,
            },
            machine_capacity_rows: [],
            overloaded_machines: [],
            underutilized_machines: [],
            estimated_job_completions: [],
            daily_capacity_series: [],
        });
    }),
}));
describe("MachinaIQ UI components", () => {
    it("renders unified AppLayout with all functional pages accessible, Sign Out, and no owner admin links", async () => {
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <AuthProvider>
          <MemoryRouter>
            <AppLayout planningYear={2026} planningMonth={12} setPlanningYear={vi.fn()} setPlanningMonth={vi.fn()}/>
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>);
        expect(screen.getByText("MachinaIQ")).toBeInTheDocument();
        expect(screen.getByRole("link", { name: "Capacity Dashboard" })).toBeInTheDocument();
        expect(screen.getByRole("link", { name: "Operator Workspace" })).toBeInTheDocument();
        expect(screen.getByRole("link", { name: "Production Planning" })).toBeInTheDocument();
        expect(screen.getByRole("link", { name: "Reports" })).toBeInTheDocument();
        expect(screen.getByRole("link", { name: "Settings" })).toBeInTheDocument();
        expect(screen.queryByText(/Super Admin|Owner Administration/i)).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: /Sign Out/i })).toBeInTheDocument();
    });
    it("renders StatusBadge, PriorityBadge, and ProgressBar accurately", () => {
        render(<div>
        <StatusBadge status="RUNNING"/>
        <PriorityBadge priority="URGENT"/>
        <ProgressBar pct={60}/>
      </div>);
        expect(screen.getByText("RUNNING")).toBeInTheDocument();
        expect(screen.getByText("URGENT")).toBeInTheDocument();
    });
    it("formats HH:MM:SS and computes server-authoritative LiveTimer", () => {
        expect(formatHms(3661)).toBe("01:01:01");
        const serverNow = "2026-12-06T10:05:30.000Z";
        const startedAt = "2026-12-06T10:00:00.000Z";
        render(<LiveTimer startedAtIso={startedAt} serverUtcNowIso={serverNow} priorElapsedSeconds={3600} showTotalElapsed={true}/>);
        const timerEl = screen.getByTestId("live-session-timer");
        expect(timerEl.textContent).toContain("00:05:30");
        expect(timerEl.textContent).toContain("01:05:30");
    });
    it("renders CapacityDashboardPage empty database onboarding with Add Machine CTA", async () => {
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter>
          <CapacityDashboardPage planningYear={2026} planningMonth={12}/>
        </MemoryRouter>
      </QueryClientProvider>);
        expect(await screen.findByText(/No Machines Configured Yet/i)).toBeInTheDocument();
        expect(screen.getByText("No machines configured.")).toBeInTheDocument();
        expect(screen.queryByText(/All machines are ≥50% utilized/i)).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: /Add Machine/i })).toBeInTheDocument();
    });
    it("shows explicit inline validation when saving a machine with empty daily hours", async () => {
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter>
          <MachinesPage />
        </MemoryRouter>
      </QueryClientProvider>);
        fireEvent.click(await screen.findByRole("button", { name: /Add Machine/i }));
        expect(screen.getByLabelText("Daily Available Hours")).toHaveValue(null);
        fireEvent.change(screen.getByPlaceholderText("e.g., CNC-01"), { target: { value: "M6" } });
        fireEvent.change(screen.getByPlaceholderText("Mazak VCN-530C"), { target: { value: "Test Mazak" } });
        fireEvent.click(screen.getByRole("button", { name: /Save Machine/i }));
        expect(await screen.findByText(/Daily Available Hours is required/i)).toBeInTheDocument();
    });
    it("offers a blank shift form when no shifts are configured", async () => {
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter>
          <CapacityCalendarPage planningYear={2026}/>
        </MemoryRouter>
      </QueryClientProvider>);
        expect(await screen.findByText(/No shifts configured yet/i)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /Add Shift/i })).toBeDisabled();
        expect(screen.getByLabelText("Shift start time")).toHaveValue("");
    });
    it("renders settings while the settings query is initially empty", async () => {
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        const consoleError = vi.spyOn(console, "error").mockImplementation(() => { });
        render(<QueryClientProvider client={qc}>
        <AuthProvider>
          <MemoryRouter>
            <SettingsPage />
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>);
        expect(await screen.findByRole("heading", { name: /Application & Report Policy Settings/i })).toBeInTheDocument();
        expect(screen.getByText(/My Account & Security/i)).toBeInTheDocument();
        expect(screen.getByText(/Team & Employee Accounts/i)).toBeInTheDocument();
        expect(screen.queryByText(/Optional Shared Workspace Passcode/i)).not.toBeInTheDocument();
        await new Promise((resolve) => setTimeout(resolve, 50));
        expect(consoleError.mock.calls.some(([message]) => String(message).includes("Maximum update depth exceeded"))).toBe(false);
        consoleError.mockRestore();
    });
    it("displays overrun hours, locked cells, future planned hours, and Recalculate Schedule controls", async () => {
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path) => {
            if (path.startsWith("/planning/monthly")) {
                return Promise.resolve({
                    year: 2026,
                    month: 12,
                    days_in_month: 31,
                    dates: ["2026-12-17"],
                    machines: [{ id: 5, machine_code: "M1", machine_name: "okuma 1", category_name: "Finish machining" }],
                    jobs: [
                        {
                            id: 8,
                            serial_number: "1",
                            job_number: "d321",
                            tool_name: "Core Plate",
                            required_hours: 100,
                            completed_hours: 30,
                            remaining_hours: 70,
                            overrun_hours: 0,
                            is_overrun: false,
                            required_future_hours: 70,
                            future_planned_hours: 68.5,
                            unallocated_hours: 1.5,
                            is_under_scheduled: true,
                            status: "PAUSED",
                            priority: "NORMAL",
                            is_urgent: false,
                            assigned_machine_id: 5,
                            assigned_machine_code: "M1",
                        },
                        {
                            id: 9,
                            serial_number: "2",
                            job_number: "d322",
                            tool_name: "Overrun Cavity",
                            required_hours: 50,
                            completed_hours: 66,
                            remaining_hours: 0,
                            overrun_hours: 16,
                            is_overrun: true,
                            future_planned_hours: 0,
                            status: "PAUSED",
                            priority: "NORMAL",
                            is_urgent: false,
                            assigned_machine_id: 5,
                            assigned_machine_code: "M1",
                        },
                    ],
                    allocations: { "8:5:2026-12-17": 22 },
                    locked_cells: ["8:5:2026-12-17"],
                    daily_summaries: [],
                });
            }
            if (path.startsWith("/jobs")) {
                return Promise.resolve({
                    items: [
                        {
                            id: 9,
                            job_number: "d322",
                            serial_number: "2",
                            tool_name: "Overrun Cavity",
                            operation_type: "General Machining",
                            required_hours: 50,
                            completed_hours: 66,
                            remaining_hours: 0,
                            future_planned_hours: 0,
                            setup_hours: 0.5,
                            progress_pct: 100,
                            is_overrun: true,
                            overrun_hours: 16,
                            assigned_machine_code: "M1",
                            compatible_machine_ids: [5],
                            priority: "NORMAL",
                            status: "PAUSED",
                            awaiting_resume: false,
                            is_urgent: false,
                            created_at: "2026-12-01T00:00:00Z",
                            updated_at: "2026-12-01T00:00:00Z",
                        },
                    ],
                });
            }
            return Promise.resolve([]);
        });
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter>
          <ProductionPlanningPage planningYear={2026} planningMonth={12}/>
          <JobsPage />
        </MemoryRouter>
      </QueryClientProvider>);
        expect(await screen.findByRole("button", { name: /Recalculate Schedule/i })).toBeInTheDocument();
        expect(screen.getByText("Future Planned Hours")).toBeInTheDocument();
        expect(screen.getByText("Unallocated Hours")).toBeInTheDocument();
        expect(screen.getByText("68.5h")).toBeInTheDocument();
        expect(screen.getByText("1.5h")).toBeInTheDocument();
        expect(screen.getAllByText("+16h over").length).toBeGreaterThanOrEqual(2);
        expect(screen.getByTitle("Locked manual allocation")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Complete" })).toBeInTheDocument();
        spy.mockRestore();
    });
    it("renders Edit/Delete buttons on shifts, assignments, holidays, exceptions, maintenance, and shows shift deletion dependency dialog", async () => {
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path) => {
            if (path === "/calendar/shifts") {
                return Promise.resolve([
                    {
                        id: 11,
                        code: "S1",
                        name: "Day Shift",
                        start_time: "08:00",
                        end_time: "18:00",
                        is_overnight: false,
                        break_minutes: 60,
                        net_capacity_hours: 9,
                        is_active: true,
                        assignments_count: 1,
                    },
                ]);
            }
            if (path === "/calendar/shifts/11/dependencies") {
                return Promise.resolve({
                    shift: { id: 11, code: "S1", name: "Day Shift", start_time: "08:00", end_time: "18:00", net_capacity_hours: 9 },
                    affected_assignments: [
                        { assignment_id: 21, machine_id: 1, machine_code: "M1", machine_name: "Okuma 1", day_of_week: 0, day_name: "Monday", is_working: true },
                    ],
                    alternative_shifts: [],
                });
            }
            if (path === "/calendar/machine-shifts") {
                return Promise.resolve([
                    { id: 21, machine_id: 1, machine_code: "M1", machine_name: "Okuma 1", shift_id: 11, shift_code: "S1", shift_name: "Day Shift", start_time: "08:00", end_time: "18:00", net_capacity_hours: 9, day_of_week: 0, day_name: "Monday", is_working: true },
                ]);
            }
            if (path.startsWith("/calendar/holidays")) {
                return Promise.resolve([
                    { id: 31, holiday_date: "2026-12-25", name: "Year End", holiday_type: "COMPANY", is_working_day: false },
                ]);
            }
            if (path === "/calendar/exceptions") {
                return Promise.resolve([
                    { id: 41, machine_id: 1, machine_code: "M1", exception_date: "2026-12-19", exception_type: "OVERTIME", delta_minutes: 120, delta_hours: 2, reason: "Extra" },
                ]);
            }
            if (path === "/calendar/downtime") {
                return Promise.resolve([
                    { id: 51, machine_id: 1, machine_code: "M1", downtime_type: "PLANNED_MAINTENANCE", start_at: "2026-12-20T08:00:00Z", end_at: "2026-12-20T10:00:00Z", duration_hours: 2, reason: "PM", is_resolved: false },
                ]);
            }
            if (path === "/machines") {
                return Promise.resolve([{ id: 1, machine_code: "M1", machine_name: "Okuma 1", category_name: "Finish", daily_available_hours: 22 }]);
            }
            return Promise.resolve([]);
        });
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter>
          <CapacityCalendarPage planningYear={2026}/>
        </MemoryRouter>
      </QueryClientProvider>);
        expect(await screen.findByRole("button", { name: "Edit shift S1" })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Delete shift S1" })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Edit assignment M1 Monday" })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Edit holiday Year End" })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Edit exception 41" })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Edit downtime 51" })).toBeInTheDocument();
        // Auto-calc net hours preview on create form: 08:00 -> 17:00 minus 30m break = 8.5h
        fireEvent.change(screen.getByLabelText("Shift start time"), { target: { value: "08:00" } });
        fireEvent.change(screen.getByLabelText("Shift end time"), { target: { value: "17:00" } });
        fireEvent.change(screen.getByLabelText("Shift break minutes"), { target: { value: "30" } });
        expect(screen.getByLabelText("Shift net hours")).toHaveValue(8.5);
        // Click Delete shift S1 -> dependency dialog displays affected machine M1 + Monday
        fireEvent.click(screen.getByRole("button", { name: "Delete shift S1" }));
        expect(await screen.findByText(/Delete Shift — Day Shift/i)).toBeInTheDocument();
        expect(screen.getByText(/assigned to 1 machine working-day slot/i)).toBeInTheDocument();
        spy.mockRestore();
    });
    it("formats naive UTC and zone-aware server timestamps consistently in Asia/Kolkata IST", () => {
        // 10:00:00 UTC == 03:30:00 pm IST
        expect(formatIstTime("2026-12-17T10:00:00")).toContain("03:30:00");
        expect(formatIstTime("2026-12-17T10:00:00")).toContain("IST");
        expect(formatIstDateTime("2026-12-17T10:00:00Z")).toContain("17 Dec 2026");
        expect(formatIstDateTime("2026-12-17T10:00:00Z")).toContain("IST");
    });
    it("renders OperatorWorkspacePage with Start Urgent Job, Resume blocked notice, Overrun and Unplanned indicators", async () => {
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path) => {
            if (path.startsWith("/dashboard/overview")) {
                return Promise.resolve({
                    planning_year: 2026,
                    planning_month: 12,
                    server_utc_now: "2026-12-17T10:00:00Z",
                    machine_cards: [
                        {
                            machine_id: 5,
                            machine_code: "M1",
                            machine_name: "Okuma 1",
                            category_name: "Finish machining",
                            operational_status: "IDLE",
                            daily_available_hours: 22,
                            today_available_hours: 22,
                            today_allocated_hours: 0,
                            today_actual_hours: 0,
                            today_utilization_pct: 0,
                            today_capacity_status: "AVAILABLE",
                            last_updated_at: "2026-12-17T10:00:00Z",
                            current_job: null,
                            paused_job: {
                                id: 8,
                                job_number: "D321",
                                tool_name: "Upper Die",
                                completed_hours: 30,
                                remaining_hours: 70,
                                is_overrun: false,
                                overrun_hours: 0,
                                prior_elapsed_seconds: 0,
                            },
                            pending_urgent_job: {
                                id: 10,
                                job_number: "777",
                                tool_name: "Urgent Block",
                                status: "SCHEDULED",
                                priority: "URGENT",
                                remaining_hours: 20,
                            },
                            resume_blocked_by_urgent: {
                                job_id: 10,
                                job_number: "777",
                                tool_name: "Urgent Block",
                                status: "SCHEDULED",
                                remaining_hours: 20,
                            },
                            next_scheduled_job: {
                                id: 10,
                                job_number: "777",
                                tool_name: "Urgent Block",
                                status: "SCHEDULED",
                                priority: "URGENT",
                                is_urgent: true,
                                remaining_hours: 20,
                            },
                            awaiting_resume_job: null,
                        },
                        {
                            machine_id: 6,
                            machine_code: "M2",
                            machine_name: "Okuma 2",
                            category_name: "Finish machining",
                            operational_status: "RUNNING",
                            daily_available_hours: 22,
                            today_available_hours: 22,
                            today_allocated_hours: 0,
                            today_actual_hours: 66,
                            today_utilization_pct: 0,
                            today_capacity_status: "AVAILABLE",
                            last_updated_at: "2026-12-17T10:00:00Z",
                            current_job: {
                                id: 9,
                                job_number: "D322",
                                tool_name: "Lower Die",
                                priority: "NORMAL",
                                required_hours: 50,
                                completed_hours: 66,
                                remaining_hours: 0,
                                is_overrun: true,
                                overrun_hours: 16,
                                is_unplanned_execution: true,
                                progress_pct: 132,
                                started_at: "2026-12-17T08:00:00Z",
                                prior_elapsed_seconds: 0,
                                current_session_elapsed_seconds: 7200,
                                total_elapsed_seconds: 7200,
                                estimated_completion_at: "2026-12-17T10:00:00Z",
                                last_updated_at: "2026-12-17T10:00:00Z",
                                operator_name: "Workspace Team",
                            },
                            paused_job: null,
                            pending_urgent_job: null,
                            resume_blocked_by_urgent: null,
                            next_scheduled_job: null,
                            awaiting_resume_job: null,
                        },
                    ],
                });
            }
            if (path === "/machines/5/queue") {
                return Promise.resolve({
                    queue: [
                        { queue_id: 11, position: 1, job_id: 10, job_number: "777", tool_name: "Urgent Block", priority: "URGENT", is_urgent: true, status: "SCHEDULED", required_hours: 20, completed_hours: 0, remaining_hours: 20 },
                        { queue_id: 8, position: 2, job_id: 8, job_number: "D321", tool_name: "Upper Die", priority: "NORMAL", is_urgent: false, status: "PAUSED", required_hours: 100, completed_hours: 30, remaining_hours: 70 },
                    ],
                });
            }
            return Promise.resolve([]);
        });
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <AuthProvider>
          <MemoryRouter>
            <OperatorWorkspacePage planningYear={2026} planningMonth={12}/>
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>);
        // M2 runs active overrun unplanned job first
        expect(await screen.findByText(/Unplanned \/ Extra Machining/i)).toBeInTheDocument();
        expect(screen.getAllByText(/132%/i).length).toBeGreaterThanOrEqual(1);
        expect(screen.getByText(/\+16h overrun/i)).toBeInTheDocument();
        // Switch to M1 to verify Urgent Ready CTA & locked Resume
        fireEvent.click(screen.getByRole("button", { name: /M1/i }));
        expect(await screen.findByRole("button", { name: /Start Urgent Job/i })).toBeInTheDocument();
        expect(screen.getByText(/Resume is locked until urgent job/i)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /Resume Job/i })).toBeDisabled();
        spy.mockRestore();
    });
    it("auto-suggests unique machine code and name when selecting existing family or adding new machine type", async () => {
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path) => {
            if (path.startsWith("/machines/families")) {
                return Promise.resolve([
                    {
                        id: 1,
                        name: "Okuma",
                        code_prefix: "OKUMA",
                        name_prefix: "Okuma",
                        next_sequence: 3,
                        suggested_code: "OKUMA-03",
                        suggested_name: "Okuma 3",
                        machines_count: 2,
                    },
                    {
                        id: 2,
                        name: "SNK",
                        code_prefix: "SNK",
                        name_prefix: "SNK",
                        next_sequence: 2,
                        suggested_code: "SNK-02",
                        suggested_name: "SNK 2",
                        machines_count: 1,
                    },
                ]);
            }
            if (path.startsWith("/machines/categories")) {
                return Promise.resolve([{ id: 1, code: "FINISH", name: "Finish machining", sort_order: 1 }]);
            }
            if (path.startsWith("/machines")) {
                return Promise.resolve([]);
            }
            return Promise.resolve([]);
        });
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter>
          <MachinesPage />
        </MemoryRouter>
      </QueryClientProvider>);
        fireEvent.click(await screen.findByRole("button", { name: /Add Machine/i }));
        expect(await screen.findByLabelText(/Machine Type \/ Family/i)).toBeInTheDocument();
        expect(await screen.findByDisplayValue("OKUMA-03")).toBeInTheDocument();
        expect(screen.getByPlaceholderText("Mazak VCN-530C")).toHaveValue("Okuma 3");
        fireEvent.change(screen.getByLabelText(/Machine Type \/ Family/i), { target: { value: "2" } });
        expect(screen.getByPlaceholderText("e.g., CNC-01")).toHaveValue("SNK-02");
        expect(screen.getByPlaceholderText("Mazak VCN-530C")).toHaveValue("SNK 2");
        fireEvent.click(screen.getByRole("button", { name: /\+ New Machine Type/i }));
        fireEvent.change(screen.getByLabelText("New machine type name"), { target: { value: "Haas VMC" } });
        expect(screen.getByPlaceholderText("e.g., CNC-01")).toHaveValue("HAAS-VMC-01");
        expect(screen.getByPlaceholderText("Mazak VCN-530C")).toHaveValue("Haas VMC 1");
        spy.mockRestore();
    });
    it("renders CapacityCheckerPage with Job Order label, searchable category/machine dropdowns, and category-filtered reset", async () => {
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path, opts) => {
            if (path.startsWith("/machines/categories")) {
                return Promise.resolve([
                    { id: 10, code: "VMC", name: "5-Axis VMC", sort_order: 1 },
                    { id: 20, code: "TURN", name: "Turning Lathe", sort_order: 2 },
                ]);
            }
            if (path === "/tools-catalog/tree")
                return Promise.resolve({ tools: [] });
            if (path.startsWith("/tools-catalog/groups"))
                return Promise.resolve({ groups: [] });
            if (path.startsWith("/machines")) {
                return Promise.resolve([
                    {
                        id: 1,
                        machine_code: "VMC-01",
                        machine_name: "Okuma 1",
                        category_id: 10,
                        category_name: "5-Axis VMC",
                        daily_available_hours: 20,
                        operational_status: "IDLE",
                        is_active: true,
                        supported_operations: [],
                        sort_order: 1,
                    },
                    {
                        id: 2,
                        machine_code: "TURN-01",
                        machine_name: "Mazak Turn",
                        category_id: 20,
                        category_name: "Turning Lathe",
                        daily_available_hours: 16,
                        operational_status: "IDLE",
                        is_active: true,
                        supported_operations: [],
                        sort_order: 2,
                    },
                ]);
            }
            if (path === "/capacity/checker/evaluate" && opts?.method === "POST") {
                const body = JSON.parse(opts.body);
                return Promise.resolve({
                    job_order: body.job_order,
                    tool_name: body.job_order,
                    total_required_hours: 24.5,
                    delivery_deadline: body.delivery_deadline,
                    compatible_machines_count: 1,
                    can_accept_within_deadline: true,
                    recommended_machine: {
                        machine_id: 1,
                        machine_code: "VMC-01",
                        machine_name: "Okuma 1",
                        estimated_completion_date: body.delivery_deadline,
                    },
                    candidates: [
                        {
                            machine_id: 1,
                            machine_code: "VMC-01",
                            machine_name: "Okuma 1",
                            category_name: "5-Axis VMC",
                            operational_status: "IDLE",
                            window_net_capacity_hours: 100,
                            window_allocated_hours: 20,
                            window_available_hours: 80,
                            capacity_shortage_hours: 0,
                            earliest_slot_date: body.earliest_start_date,
                            estimated_completion_date: body.delivery_deadline,
                            current_utilization_pct: 20,
                            projected_utilization_pct: 44.5,
                            can_meet_deadline: true,
                            is_recommended: true,
                            unavailability_reasons: [],
                            proposed_allocations: [],
                        },
                    ],
                });
            }
            return Promise.resolve([]);
        });
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter>
          <CapacityCheckerPage />
        </MemoryRouter>
      </QueryClientProvider>);
        expect(screen.getByLabelText(/Job Order \*/i)).toBeInTheDocument();
        expect(screen.queryByLabelText(/Tool Name/i)).not.toBeInTheDocument();
        // Open Available Machines dropdown and verify both machines appear initially
        fireEvent.click(await screen.findByRole("button", { name: "Available Machines" }));
        expect(await screen.findByText(/VMC-01 — Okuma 1/i)).toBeInTheDocument();
        expect(screen.getByText(/TURN-01 — Mazak Turn/i)).toBeInTheDocument();
        fireEvent.click(screen.getByText(/TURN-01 — Mazak Turn/i));
        // Change Required Specifications (Category) to 5-Axis VMC -> invalid TURN-01 auto-resets to All Eligible Machines
        fireEvent.click(screen.getByRole("button", { name: "Required Specifications" }));
        fireEvent.click(await screen.findByText("5-Axis VMC"));
        expect(screen.getByRole("button", { name: "Available Machines" })).toHaveTextContent("All Eligible Machines");
        // Select VMC-01 and evaluate
        fireEvent.click(screen.getByRole("button", { name: "Available Machines" }));
        expect(screen.queryByText(/TURN-01 — Mazak Turn/i)).not.toBeInTheDocument();
        fireEvent.click(screen.getByText(/VMC-01 — Okuma 1/i));
        fireEvent.change(screen.getByLabelText(/Job Order \*/i), { target: { value: "JO-2026-999" } });
        fireEvent.click(screen.getByRole("button", { name: /Check Capacity & Feasibility/i }));
        expect(await screen.findByText(/JO-2026-999/i)).toBeInTheDocument();
        expect(screen.getByText(/Planned Load:/i)).toBeInTheDocument();
        expect(screen.getByText(/Remaining Cap:/i)).toBeInTheDocument();
        spy.mockRestore();
    });
    it("opens delete confirmation dialogs across MachinesPage, JobsPage, and ReportsPage", async () => {
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path, opts) => {
            if (opts?.method === "DELETE") {
                return Promise.resolve({ deleted: true, mode: "deleted", machine_code: "M1", job_number: "J-1", file_name: "r.xlsx" });
            }
            if (path.startsWith("/machines/categories"))
                return Promise.resolve([{ id: 1, code: "FIN", name: "Finish", sort_order: 1 }]);
            if (path.startsWith("/machines/families"))
                return Promise.resolve([{ id: 1, name: "Okuma", code_prefix: "OKUMA", name_prefix: "Okuma", next_sequence: 2, suggested_code: "OKUMA-02", suggested_name: "Okuma 2", machines_count: 1 }]);
            if (path.startsWith("/machines")) {
                return Promise.resolve([
                    { id: 1, machine_code: "M1", machine_name: "Okuma 1", category_id: 1, category_name: "Finish", daily_available_hours: 20, operational_status: "IDLE", is_active: true, supported_operations: [], sort_order: 1 },
                ]);
            }
            if (path.startsWith("/jobs")) {
                return Promise.resolve({
                    total: 1,
                    items: [
                        { id: 7, job_number: "J-1", serial_number: "1", tool_name: "Die", operation_type: "Milling", required_hours: 10, completed_hours: 0, remaining_hours: 10, setup_hours: 0, progress_pct: 0, is_overrun: false, overrun_hours: 0, assigned_machine_id: 1, assigned_machine_code: "M1", compatible_machine_ids: [1], priority: "NORMAL", status: "PENDING", awaiting_resume: false, is_urgent: false, created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z" },
                    ],
                });
            }
            if (path.startsWith("/reports/history")) {
                return Promise.resolve([{ id: 9, report_format: "XLSX", data_revision: 1, generation_trigger: "manual", file_size_bytes: 2048, status: "COMPLETED", generated_at: "2026-12-01T00:00:00Z" }]);
            }
            if (path.startsWith("/reports/status"))
                return Promise.resolve({ queue_status: "IDLE", latest_reports: {} });
            if (path.startsWith("/analytics/reports"))
                return Promise.resolve({ rows: [] });
            return Promise.resolve([]);
        });
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        const { unmount: unmountMachines } = render(<QueryClientProvider client={qc}>
        <MemoryRouter><MachinesPage /></MemoryRouter>
      </QueryClientProvider>);
        fireEvent.click(await screen.findByRole("button", { name: /Delete machine M1/i }));
        expect(await screen.findByText(/Target: M1 — Okuma 1/i)).toBeInTheDocument();
        fireEvent.click(screen.getByRole("button", { name: /Confirm Delete/i }));
        expect(await screen.findByText(/Machine M1 deleted/i)).toBeInTheDocument();
        unmountMachines();
        const { unmount: unmountJobs } = render(<QueryClientProvider client={qc}>
        <MemoryRouter><JobsPage /></MemoryRouter>
      </QueryClientProvider>);
        fireEvent.click(await screen.findByRole("button", { name: /Delete job J-1/i }));
        expect(await screen.findByText(/Target: J-1 — Die/i)).toBeInTheDocument();
        unmountJobs();
        const { unmount: unmountReports } = render(<QueryClientProvider client={qc}>
        <MemoryRouter><ReportsPage planningYear={2026} planningMonth={12}/></MemoryRouter>
      </QueryClientProvider>);
        fireEvent.click(await screen.findByRole("button", { name: /Delete report XLSX v1/i }));
        expect(await screen.findByText(/Target: XLSX \(Rev v1\)/i)).toBeInTheDocument();
        unmountReports();
        spy.mockRestore();
    });
    it("formats datetime-local strings strictly in IST and requires late confirmation in CapacityCheckerPage", async () => {
        expect(toIstDatetimeLocalValue("2026-12-22T04:30:00Z")).toBe("2026-12-22T10:00");
        let acceptedPayload = null;
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path, opts) => {
            if (path.startsWith("/machines/categories")) {
                return Promise.resolve([{ id: 1, code: "FIN", name: "Finish Machining", sort_order: 1 }]);
            }
            if (path === "/tools-catalog/tree")
                return Promise.resolve({ tools: [] });
            if (path.startsWith("/tools-catalog/groups"))
                return Promise.resolve({ groups: [] });
            if (path.startsWith("/machines")) {
                return Promise.resolve([
                    { id: 1, machine_code: "OKUMA-01", machine_name: "Okuma 1", category_id: 1, category_name: "Finish Machining", daily_available_hours: 22, operational_status: "IDLE", is_active: true, supported_operations: [], sort_order: 1 },
                ]);
            }
            if (path === "/capacity/checker/evaluate") {
                return Promise.resolve({
                    job_order: "JO-TEST-001",
                    tool_name: "JO-TEST-001",
                    required_hours: 100,
                    setup_hours: 0.5,
                    total_required_hours: 100.5,
                    earliest_start_date: "2026-12-21",
                    delivery_deadline: "2026-12-27",
                    compatible_machines_count: 1,
                    can_accept_within_deadline: false,
                    recommended_machine: null,
                    best_available_machine: {
                        machine_id: 1,
                        machine_code: "OKUMA-01",
                        machine_name: "Okuma 1",
                        category_name: "Finish Machining",
                        operational_status: "IDLE",
                        window_net_capacity_hours: 128,
                        window_allocated_hours: 85,
                        window_available_hours: 43,
                        capacity_shortage_hours: 57.5,
                        can_meet_deadline: false,
                        deadline_status: "DEADLINE_MISSED",
                        expected_delay_days: 3,
                        earliest_slot_date: "2026-12-21",
                        estimated_completion_date: "2026-12-30",
                        current_utilization_pct: 66.4,
                        projected_utilization_pct: 100,
                        unavailability_reasons: ["Insufficient remaining capacity (57.5h shortfall)"],
                        proposed_allocations: [{ date: "2026-12-30", hours: 10.5, day_remaining_after_hours: 0 }],
                        is_recommended: false,
                        is_best_available_late: true,
                    },
                    candidates: [
                        {
                            machine_id: 1,
                            machine_code: "OKUMA-01",
                            machine_name: "Okuma 1",
                            category_name: "Finish Machining",
                            operational_status: "IDLE",
                            window_net_capacity_hours: 128,
                            window_allocated_hours: 85,
                            window_available_hours: 43,
                            capacity_shortage_hours: 57.5,
                            can_meet_deadline: false,
                            deadline_status: "DEADLINE_MISSED",
                            expected_delay_days: 3,
                            earliest_slot_date: "2026-12-21",
                            estimated_completion_date: "2026-12-30",
                            current_utilization_pct: 66.4,
                            projected_utilization_pct: 100,
                            unavailability_reasons: ["Insufficient remaining capacity (57.5h shortfall)"],
                            proposed_allocations: [{ date: "2026-12-30", hours: 10.5, day_remaining_after_hours: 0 }],
                            is_recommended: false,
                            is_best_available_late: true,
                        },
                    ],
                });
            }
            if (path === "/capacity/checker/accept") {
                acceptedPayload = JSON.parse(opts.body);
                return Promise.resolve({ job_id: 11, job_number: "JOB-011", machine_code: "OKUMA-01", allocations_created: 1 });
            }
            return Promise.resolve([]);
        });
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter><CapacityCheckerPage /></MemoryRouter>
      </QueryClientProvider>);
        fireEvent.change(screen.getByLabelText(/Job Order \*/i), { target: { value: "JO-TEST-001" } });
        fireEvent.click(screen.getByRole("button", { name: /Check Capacity & Feasibility/i }));
        expect(await screen.findByText(/Best Available — Deadline Not Met/i)).toBeInTheDocument();
        expect(screen.queryByText(/^Recommended$/i)).not.toBeInTheDocument();
        expect(screen.getByText(/\+3d/i)).toBeInTheDocument();
        const confirmBtn = screen.getByRole("button", { name: /Confirm & Schedule on OKUMA-01/i });
        expect(confirmBtn).toBeDisabled();
        const ackCheckbox = screen.getByRole("checkbox");
        fireEvent.click(ackCheckbox);
        expect(confirmBtn).toBeEnabled();
        fireEvent.click(confirmBtn);
        expect(await screen.findByText(/Confirmed and scheduled Job Order 'JO-TEST-001'/i)).toBeInTheDocument();
        expect(acceptedPayload?.confirm_late_delivery).toBe(true);
        spy.mockRestore();
    });
    it("supports Tools -> Item Description (no Item Type) and pre-job grouping by item descriptions with search & Select All", async () => {
        const tree = {
            tools: [
                {
                    id: 1,
                    name: "Draw",
                    descriptions: [
                        { id: 10, tool_id: 1, name: "Lower casting" },
                        { id: 11, tool_id: 1, name: "Upper casting" },
                        { id: 12, tool_id: 1, name: "Blank holder" },
                        { id: 13, tool_id: 1, name: "Lower buck" },
                        { id: 14, tool_id: 1, name: "Upper buck" },
                        { id: 15, tool_id: 1, name: "Lower die with D2" },
                        { id: 16, tool_id: 1, name: "Upper die with D2" },
                        { id: 17, tool_id: 1, name: "Blank holder with D2" },
                    ],
                },
            ],
        };
        let groups = [];
        let createdBody = null;
        let patchedBody = null;
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path, opts) => {
            if (path === "/tools-catalog/tree")
                return Promise.resolve(tree);
            if (path === "/tools-catalog/descriptions" && opts?.method === "POST") {
                const body = JSON.parse(opts.body);
                const created = { id: 18, tool_id: body.tool_id, name: body.name };
                tree.tools[0].descriptions = [...tree.tools[0].descriptions, created];
                return Promise.resolve(created);
            }
            if (path.startsWith("/tools-catalog/groups") && (!opts || opts.method === undefined)) {
                return Promise.resolve({ groups });
            }
            if (path === "/tools-catalog/groups" && opts?.method === "POST") {
                createdBody = JSON.parse(opts.body);
                const descList = tree.tools[0].descriptions.filter((d) => createdBody.catalog_item_description_ids.includes(d.id));
                const g = {
                    id: 50,
                    job_order_no: createdBody.job_order_no,
                    name: createdBody.name,
                    catalog_tool_id: createdBody.catalog_tool_id,
                    catalog_tool_name: "Draw",
                    descriptions_count: descList.length,
                    item_description_ids: descList.map((d) => d.id),
                    item_descriptions: descList,
                    members_count: 0,
                    job_ids: [],
                    members: [],
                };
                groups = [g];
                return Promise.resolve(g);
            }
            if (path === "/tools-catalog/groups/50" && opts?.method === "PATCH") {
                patchedBody = JSON.parse(opts.body);
                const descList = tree.tools[0].descriptions.filter((d) => patchedBody.catalog_item_description_ids.includes(d.id));
                const g = {
                    ...groups[0],
                    name: patchedBody.name,
                    descriptions_count: descList.length,
                    item_description_ids: descList.map((d) => d.id),
                    item_descriptions: descList,
                };
                groups = [g];
                return Promise.resolve(g);
            }
            if (path === "/tools-catalog/groups/50" && opts?.method === "DELETE") {
                groups = [];
                return Promise.resolve({ deleted: true, group_id: 50, name: "A1", jobs_preserved: true });
            }
            return Promise.resolve([]);
        });
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter><CapacityCheckerPage /></MemoryRouter>
      </QueryClientProvider>);
        // No Item Type field!
        expect(screen.queryByRole("button", { name: "Item Type" })).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Item Description" })).toBeDisabled();
        // Select Draw -> enables Item Description with descriptions
        fireEvent.click(await screen.findByRole("button", { name: "Tools" }));
        fireEvent.click(await screen.findByRole("option", { name: "Draw" }));
        expect(screen.getByRole("button", { name: "Item Description" })).toBeEnabled();
        // Enter Job Order (NO saved jobs exist!) -> Create New Group opens multi-select with all 8 Draw descriptions
        fireEvent.change(screen.getByLabelText(/Job Order \*/i), { target: { value: "JO-104" } });
        fireEvent.click(await screen.findByRole("button", { name: /Create New Group/i }));
        fireEvent.click(screen.getByRole("button", { name: "Select Items to Group" }));
        const listbox = await screen.findByRole("listbox", { name: "Group Item Description options" });
        expect(listbox.querySelectorAll('[role="option"]').length).toBe(8);
        // Search filters descriptions & Select All matching selects both die items
        fireEvent.change(screen.getByLabelText("Search item descriptions to group"), { target: { value: "die" } });
        expect(listbox.querySelectorAll('[role="option"]').length).toBe(2);
        fireEvent.click(screen.getByLabelText("Select All matching (2)"));
        // Clear search -> all 8 visible, toggle Select All (8) to verify select/deselect works
        fireEvent.click(screen.getByLabelText("Clear item description search"));
        expect(listbox.querySelectorAll('[role="option"]').length).toBe(8);
        fireEvent.click(screen.getByLabelText("Select All (8)"));
        // Submit group A1 with all 8 Draw descriptions
        fireEvent.change(screen.getByLabelText(/B\. Group Name/i), { target: { value: "A1" } });
        fireEvent.click(screen.getByRole("button", { name: "Create Group" }));
        expect(await screen.findByText(/Group: A1/i)).toBeInTheDocument();
        expect(createdBody).toEqual({
            job_order_no: "JO-104",
            name: "A1",
            catalog_tool_id: 1,
            catalog_item_description_ids: [15, 16, 10, 11, 12, 13, 14, 17],
        });
        expect(screen.getByText(/8 items • 0 linked jobs/i)).toBeInTheDocument();
        // Edit group -> rename to A2 and keep only Lower casting
        fireEvent.click(screen.getByRole("button", { name: "Edit Group" }));
        fireEvent.click(screen.getByRole("button", { name: "Select Items to Group" }));
        fireEvent.click(screen.getByLabelText("Select All (8)")); // deselect all
        fireEvent.click(screen.getByRole("option", { name: "Lower casting" }));
        fireEvent.change(screen.getByLabelText(/B\. Group Name/i), { target: { value: "A2" } });
        fireEvent.click(screen.getByRole("button", { name: "Save Group" }));
        expect(await screen.findByText(/Group: A2/i)).toBeInTheDocument();
        expect(patchedBody).toEqual({
            name: "A2",
            catalog_tool_id: 1,
            catalog_item_description_ids: [10],
        });
        // Remove group confirmation dialog -> preserves jobs and catalog descriptions
        fireEvent.click(screen.getByRole("button", { name: "Remove Group" }));
        expect(await screen.findByText(/Underlying jobs, catalog item descriptions, and machining hours will NOT be deleted/i)).toBeInTheDocument();
        spy.mockRestore();
    });
    it("displays clear HTTP 409 duplicate validation messages for Tools and Groups", async () => {
        // 1) Verify real apiFetch parses HTTP 409 JSON detail cleanly (bypass any earlier module spy)
        const realApi = await vi.importActual("../src/services/api");
        const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
            new Response(JSON.stringify({ detail: "Tool 'Draw' already exists in your workspace." }), {
                status: 409,
                headers: { "Content-Type": "application/json" },
            })
        );
        await expect(realApi.apiFetch("/tools-catalog/tools", { method: "POST", body: JSON.stringify({ name: "Draw" }) }))
            .rejects.toMatchObject({ status: 409, message: "Tool 'Draw' already exists in your workspace." });
        fetchSpy.mockRestore();

        // 2) Verify UI renders clear 409 validation messages (never generic server errors)
        const tree = {
            tools: [{ id: 1, name: "Draw", descriptions: [{ id: 10, tool_id: 1, name: "Lower casting" }] }],
        };
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path, opts) => {
            if (path === "/tools-catalog/tree")
                return Promise.resolve(tree);
            if (path === "/tools-catalog/tools" && opts?.method === "POST")
                return Promise.reject(new realApi.ApiError("Tool 'Draw' already exists in your workspace.", 409));
            if (path === "/tools-catalog/descriptions" && opts?.method === "POST")
                return Promise.reject(new realApi.ApiError("Item Description 'Lower casting' already exists under Tool 'Draw'.", 409));
            if (path === "/tools-catalog/groups" && opts?.method === "POST")
                return Promise.reject(new realApi.ApiError("Group 'A1' already exists for Job Order 'JO-DUP'.", 409));
            if (path.startsWith("/tools-catalog/groups"))
                return Promise.resolve({ groups: [] });
            return Promise.resolve([]);
        });
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter><CapacityCheckerPage /></MemoryRouter>
      </QueryClientProvider>);
        // Duplicate Tool 409 message
        fireEvent.click(await screen.findByRole("button", { name: "Add New Tool" }));
        fireEvent.change(screen.getByPlaceholderText("Enter tools name"), { target: { value: "Draw" } });
        fireEvent.click(screen.getByRole("button", { name: "Save" }));
        expect(await screen.findByText("Tool 'Draw' already exists in your workspace.")).toBeInTheDocument();
        // Cancel exits addMode keeping Tools listbox open -> select Draw, verify duplicate Item Description 409 message
        fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
        fireEvent.click(await screen.findByRole("option", { name: "Draw" }));
        fireEvent.click(screen.getByRole("button", { name: "Add New Item Description" }));
        fireEvent.change(screen.getByPlaceholderText("Enter item description name"), { target: { value: "Lower casting" } });
        fireEvent.click(screen.getByRole("button", { name: "Save" }));
        expect(await screen.findByText("Item Description 'Lower casting' already exists under Tool 'Draw'.")).toBeInTheDocument();
        // Duplicate Group 409 message
        fireEvent.change(screen.getByLabelText(/Job Order \*/i), { target: { value: "JO-DUP" } });
        fireEvent.click(screen.getByRole("button", { name: /Create New Group/i }));
        fireEvent.change(screen.getByLabelText(/B\. Group Name/i), { target: { value: "A1" } });
        fireEvent.click(screen.getByRole("button", { name: "Create Group" }));
        expect(await screen.findByText("Group 'A1' already exists for Job Order 'JO-DUP'.")).toBeInTheDocument();
        spy.mockRestore();
    });
});
