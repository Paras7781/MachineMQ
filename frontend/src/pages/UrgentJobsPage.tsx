import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Zap } from "lucide-react";
import { apiFetch } from "../services/api";
import { useAuth } from "../hooks/useAuth";
import { UrgentInsertModal } from "../components/ui/UrgentInsertModal";
import { JobsPage } from "./JobsPage";
import type { Machine, ToolJob } from "../types";

export function UrgentJobsPage() {
  const { hasPermission } = useAuth();
  const [open, setOpen] = useState(false);

  const { data: machines = [] } = useQuery({
    queryKey: ["machines"],
    queryFn: () => apiFetch<Machine[]>("/machines"),
  });

  const { data: jobsRes } = useQuery({
    queryKey: ["jobs", "for-urgent"],
    queryFn: () => apiFetch<{ items: ToolJob[] }>("/jobs?page_size=200"),
  });

  return (
    <div className="space-y-4">
      {hasPermission("execution:urgent_insert") && (
        <div className="flex items-center justify-between rounded-lg border border-orange-300 bg-orange-50 p-3 dark:border-orange-800 dark:bg-orange-950/30">
          <div className="text-xs text-orange-900 dark:text-orange-200">
            <strong>Urgent Job Interruption Workflow:</strong> Insert an urgent job on any active machine, pause the running job without losing hours, preview downstream shifts, and resume after completion.
          </div>
          <button
            type="button"
            onClick={() => setOpen(true)}
            className="inline-flex shrink-0 items-center gap-1.5 rounded bg-orange-600 px-3.5 py-2 text-xs font-bold text-white hover:bg-orange-700"
          >
            <Zap className="h-4 w-4" /> Insert Urgent Job
          </button>
        </div>
      )}

      <JobsPage fixedStatus="URGENT_ONLY" />

      {open && (
        <UrgentInsertModal
          open={open}
          onClose={() => setOpen(false)}
          machines={machines}
          jobs={jobsRes?.items || []}
        />
      )}
    </div>
  );
}

