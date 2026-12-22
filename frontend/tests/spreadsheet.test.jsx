import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import * as apiModule from "../src/services/api";
import { JobsPage } from "../src/pages/JobsPage";
import { CapacityCheckerPage } from "../src/pages/CapacityCheckerPage";
describe("In-App Spreadsheet View and Capacity Checker existing job selector", () => {
    beforeEach(() => {
        vi.restoreAllMocks();
    });
    it("switches JobsPage between Job Master and 9-column Spreadsheet View and supports adding a row", async () => {
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path, opts) => {
            if (path.startsWith("/machines/categories")) {
                return Promise.resolve([{ id: 1, code: "VMC", name: "VMC", sort_order: 1 }]);
            }
            if (path.startsWith("/machines")) {
                return Promise.resolve([
                    { id: 1, machine_code: "OKUMA-01", machine_name: "Okuma 1", category_id: 1, category_name: "VMC", daily_available_hours: 22, operational_status: "IDLE", is_active: true, supported_operations: [], sort_order: 1 },
                ]);
            }
            if (path.startsWith("/jobs/spreadsheet/batch-save") && opts?.method === "POST") {
                return Promise.resolve({
                    saved_count: 1,
                    created_count: 1,
                    updated_count: 0,
                    conflict_count: 0,
                    error_count: 0,
                    results: [],
                });
            }
            if (path.startsWith("/jobs/spreadsheet")) {
                return Promise.resolve({
                    rows: [
                        {
                            sr_no: 1,
                            job_id: 101,
                            job_number: "JOB-101",
                            job_order_no: "JO-501",
                            item_description: "Lower Die Block",
                            item_no: "1",
                            required_hr: 50,
                            completed_hrs: 20,
                            balance_hrs: 30,
                            overrun_hrs: 0,
                            work_status: "PAUSED",
                            machine_name: "Okuma 1",
                            machine_id: 1,
                            machine_code: "OKUMA-01",
                            priority: "NORMAL",
                            is_urgent: false,
                            sync_revision: 1,
                        },
                    ],
                    machines: [{ id: 1, machine_code: "OKUMA-01", machine_name: "Okuma 1" }],
                    valid_statuses: ["PENDING", "SCHEDULED", "RUNNING", "PAUSED", "COMPLETED", "CANCELLED"],
                    editable_statuses: ["PENDING", "SCHEDULED", "PAUSED", "COMPLETED", "CANCELLED"],
                    columns: [
                        "Sr no",
                        "Job order no",
                        "Item description",
                        "Item no",
                        "Required hr",
                        "Completed hrs",
                        "Balance Hrs",
                        "Work status",
                        "Machine name",
                    ],
                });
            }
            if (path.startsWith("/jobs")) {
                return Promise.resolve({
                    total: 1,
                    items: [
                        {
                            id: 101,
                            job_number: "JOB-101",
                            serial_number: "1",
                            job_order_no: "JO-501",
                            item_no: "1",
                            tool_name: "Lower Die Block",
                            operation_type: "VMC",
                            required_hours: 50,
                            completed_hours: 20,
                            remaining_hours: 30,
                            setup_hours: 0,
                            progress_pct: 40,
                            is_overrun: false,
                            overrun_hours: 0,
                            assigned_machine_id: 1,
                            assigned_machine_code: "OKUMA-01",
                            compatible_machine_ids: [1],
                            priority: "NORMAL",
                            status: "PAUSED",
                            awaiting_resume: false,
                            is_urgent: false,
                            sync_revision: 1,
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
        <MemoryRouter initialEntries={["/jobs"]}>
          <JobsPage />
        </MemoryRouter>
      </QueryClientProvider>);
        expect(await screen.findByRole("tab", { name: /Job Master/i })).toBeInTheDocument();
        const sheetTab = screen.getByRole("tab", { name: /Spreadsheet View/i });
        fireEvent.click(sheetTab);
        // Exact 9 columns rendered
        for (const label of [
            "Sr no",
            "Job order no",
            "Item description",
            "Item no",
            "Required hr",
            "Completed hrs",
            "Balance Hrs",
            "Work status",
            "Machine name",
        ]) {
            expect(await screen.findByText(label)).toBeInTheDocument();
        }
        expect(await screen.findByText("JO-501")).toBeInTheDocument();
        expect(screen.getByText("Lower Die Block")).toBeInTheDocument();
        // Add a new draft row
        fireEvent.click(screen.getByRole("button", { name: /Add Row/i }));
        await waitFor(() => {
            expect(screen.getByText("2")).toBeInTheDocument();
        });
        spy.mockRestore();
    });
    it("keeps original free-text Job Order entry in CapacityCheckerPage without existing-job dropdown", async () => {
        let acceptedPayload = null;
        const spy = vi.spyOn(apiModule, "apiFetch").mockImplementation((path, opts) => {
            if (path.startsWith("/machines/categories")) {
                return Promise.resolve([{ id: 1, code: "VMC", name: "VMC", sort_order: 1 }]);
            }
            if (path.startsWith("/machines")) {
                return Promise.resolve([
                    { id: 1, machine_code: "OKUMA-01", machine_name: "Okuma 1", category_id: 1, category_name: "VMC", daily_available_hours: 22, operational_status: "IDLE", is_active: true, supported_operations: [], sort_order: 1 },
                ]);
            }
            if (path === "/capacity/checker/evaluate") {
                const body = JSON.parse(opts.body);
                expect(body.job_order).toBe("JO-ORIG-55");
                expect(body.required_hours).toBe(24);
                return Promise.resolve({
                    job_order: body.job_order,
                    tool_name: body.tool_name,
                    required_hours: 24,
                    setup_hours: 0.5,
                    total_required_hours: 24.5,
                    earliest_start_date: body.earliest_start_date,
                    delivery_deadline: body.delivery_deadline,
                    compatible_machines_count: 1,
                    can_accept_within_deadline: true,
                    recommended_machine: {
                        machine_id: 1,
                        machine_code: "OKUMA-01",
                        machine_name: "Okuma 1",
                        category_name: "VMC",
                        operational_status: "IDLE",
                        window_net_capacity_hours: 100,
                        window_allocated_hours: 0,
                        window_available_hours: 100,
                        capacity_shortage_hours: 0,
                        can_meet_deadline: true,
                        earliest_slot_date: body.earliest_start_date,
                        estimated_completion_date: body.earliest_start_date,
                        current_utilization_pct: 0,
                        projected_utilization_pct: 24.5,
                        unavailability_reasons: [],
                        proposed_allocations: [{ date: body.earliest_start_date, hours: 24.5, day_remaining_after_hours: 0 }],
                        is_recommended: true,
                    },
                    candidates: [
                        {
                            machine_id: 1,
                            machine_code: "OKUMA-01",
                            machine_name: "Okuma 1",
                            category_name: "VMC",
                            operational_status: "IDLE",
                            window_net_capacity_hours: 100,
                            window_allocated_hours: 0,
                            window_available_hours: 100,
                            capacity_shortage_hours: 0,
                            can_meet_deadline: true,
                            earliest_slot_date: body.earliest_start_date,
                            estimated_completion_date: body.earliest_start_date,
                            current_utilization_pct: 0,
                            projected_utilization_pct: 24.5,
                            unavailability_reasons: [],
                            proposed_allocations: [{ date: body.earliest_start_date, hours: 24.5, day_remaining_after_hours: 0 }],
                            is_recommended: true,
                        },
                    ],
                });
            }
            if (path === "/capacity/checker/accept") {
                acceptedPayload = JSON.parse(opts.body);
                return Promise.resolve({ job_id: 99, job_number: "JOB-099", machine_code: "OKUMA-01", allocations_created: 1 });
            }
            return Promise.resolve([]);
        });
        const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
        render(<QueryClientProvider client={qc}>
        <MemoryRouter>
          <CapacityCheckerPage />
        </MemoryRouter>
      </QueryClientProvider>);
        expect(screen.queryByRole("button", { name: /Select Job Order/i })).not.toBeInTheDocument();
        const jobOrderInput = screen.getByLabelText(/Job Order \*/i);
        expect(jobOrderInput.tagName).toBe("INPUT");
        fireEvent.change(jobOrderInput, { target: { value: "JO-ORIG-55" } });
        fireEvent.click(screen.getByRole("button", { name: /Check Capacity & Feasibility/i }));
        const acceptBtn = await screen.findByRole("button", { name: /Confirm & Schedule on OKUMA-01/i });
        fireEvent.click(acceptBtn);
        expect(await screen.findByText(/Confirmed and scheduled Job Order 'JO-ORIG-55'/i)).toBeInTheDocument();
        expect(acceptedPayload?.existing_job_id).toBeUndefined();
        expect(acceptedPayload?.job_order).toBe("JO-ORIG-55");
        spy.mockRestore();
    });
});
