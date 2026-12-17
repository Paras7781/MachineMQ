import React from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AppLayout } from "../src/layouts/AppLayout";
import { CapacityDashboardPage } from "../src/pages/CapacityDashboardPage";
import { CapacityCalendarPage } from "../src/pages/CapacityCalendarPage";
import { MachinesPage } from "../src/pages/MachinesPage";
import { SettingsPage } from "../src/pages/SettingsPage";
import { StatusBadge, PriorityBadge, ProgressBar } from "../src/components/ui/Badges";
import { LiveTimer, formatHms } from "../src/components/ui/LiveTimer";

globalThis.ResizeObserver = class ResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
};

vi.mock("../src/hooks/useRealtime", () => ({
  useRealtimeSync: () => ({ connected: true, status: "connected" }),
}));

vi.mock("../src/services/api", () => ({
  apiFetch: vi.fn().mockImplementation((path: string) => {
    if (
      path === "/machines" ||
      path.startsWith("/machines?") ||
      path === "/machines/categories" ||
      path === "/calendar/shifts" ||
      path.startsWith("/calendar/holidays") ||
      path === "/calendar/exceptions" ||
      path === "/calendar/downtime"
    ) {
      return Promise.resolve([]);
    }
    if (path === "/settings") return Promise.resolve([]);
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
  it("renders unified AppLayout with all functional pages accessible and no login or user management", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <AppLayout
            planningYear={2026}
            planningMonth={12}
            setPlanningYear={vi.fn()}
            setPlanningMonth={vi.fn()}
          />
        </MemoryRouter>
      </QueryClientProvider>
    );
    expect(screen.getByText("MachinaIQ")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Capacity Dashboard" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Operator Workspace" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Production Planning" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Reports" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Settings" })).toBeInTheDocument();
    expect(screen.queryByText(/users & roles/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /logout|sign in/i })).not.toBeInTheDocument();
  });

  it("renders StatusBadge, PriorityBadge, and ProgressBar accurately", () => {
    render(
      <div>
        <StatusBadge status="RUNNING" />
        <PriorityBadge priority="URGENT" />
        <ProgressBar pct={60} />
      </div>
    );
    expect(screen.getByText("RUNNING")).toBeInTheDocument();
    expect(screen.getByText("URGENT")).toBeInTheDocument();
  });

  it("formats HH:MM:SS and computes server-authoritative LiveTimer", () => {
    expect(formatHms(3661)).toBe("01:01:01");
    const serverNow = "2026-12-06T10:05:30.000Z";
    const startedAt = "2026-12-06T10:00:00.000Z";
    render(
      <LiveTimer
        startedAtIso={startedAt}
        serverUtcNowIso={serverNow}
        priorElapsedSeconds={3600}
        showTotalElapsed={true}
      />
    );
    const timerEl = screen.getByTestId("live-session-timer");
    expect(timerEl.textContent).toContain("00:05:30");
    expect(timerEl.textContent).toContain("01:05:30");
  });

  it("renders CapacityDashboardPage empty database onboarding with Add Machine CTA", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <CapacityDashboardPage planningYear={2026} planningMonth={12} />
        </MemoryRouter>
      </QueryClientProvider>
    );
    expect(await screen.findByText(/No Machines Configured Yet/i)).toBeInTheDocument();
    expect(screen.getByText("No machines configured.")).toBeInTheDocument();
    expect(screen.queryByText(/All machines are ≥50% utilized/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add Machine/i })).toBeInTheDocument();
  });

  it("shows explicit inline validation when saving a machine with empty daily hours", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <MachinesPage />
        </MemoryRouter>
      </QueryClientProvider>
    );
    fireEvent.click(await screen.findByRole("button", { name: /Add Machine/i }));
    expect(screen.getByLabelText("Daily Available Hours")).toHaveValue(null);
    fireEvent.change(screen.getByPlaceholderText("e.g., CNC-01"), { target: { value: "M6" } });
    fireEvent.change(screen.getByPlaceholderText("Mazak VCN-530C"), { target: { value: "Test Mazak" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Machine/i }));
    expect(await screen.findByText(/Daily Available Hours is required/i)).toBeInTheDocument();
  });

  it("offers a blank shift form when no shifts are configured", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <CapacityCalendarPage planningYear={2026} />
        </MemoryRouter>
      </QueryClientProvider>
    );
    expect(await screen.findByText(/No shifts configured yet/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add Shift/i })).toBeDisabled();
    expect(screen.getByLabelText("Shift start time")).toHaveValue("");
  });

  it("renders settings while the settings query is initially empty", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <SettingsPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByRole("heading", { name: /Application & Report Policy Settings/i })).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(consoleError.mock.calls.some(([message]) => String(message).includes("Maximum update depth exceeded"))).toBe(false);
    consoleError.mockRestore();
  });
});

