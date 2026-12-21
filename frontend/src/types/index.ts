export interface MachineCategory {
  id: number;
  code: string;
  name: string;
  description?: string | null;
  sort_order: number;
}

export interface MachineFamily {
  id: number;
  name: string;
  code_prefix: string;
  name_prefix: string;
  next_sequence: number;
  suggested_code: string;
  suggested_name: string;
  machines_count: number;
}

export interface Machine {
  id: number;
  machine_code: string;
  machine_name: string;
  category_id: number;
  category_name: string;
  machine_family_id?: number | null;
  machine_family_name?: string | null;
  manufacturer?: string | null;
  model?: string | null;
  specifications?: string | null;
  machining_dimensions?: string | null;
  daily_available_hours: number;
  default_shift_config?: string | null;
  location?: string | null;
  operational_status: "IDLE" | "RUNNING" | "SETUP" | "MAINTENANCE" | "BREAKDOWN" | "OFFLINE" | string;
  is_active: boolean;
  supported_operations: string[];
  notes?: string | null;
  sort_order: number;
}

export interface ToolJob {
  id: number;
  job_number: string;
  serial_number: string;
  job_order_no?: string;
  item_no?: string;
  sync_revision?: number;
  tool_name: string;
  tool_number?: string | null;
  description?: string | null;
  customer_name?: string | null;
  project_name?: string | null;
  operation_type: string;
  required_hours: number;
  completed_hours: number;
  remaining_hours: number;
  allocated_hours?: number;
  future_planned_hours?: number;
  setup_hours: number;
  outstanding_setup_hours?: number;
  unallocated_hours?: number;
  is_under_scheduled?: boolean;
  progress_pct: number;
  is_overrun: boolean;
  overrun_hours: number;
  assigned_machine_id?: number | null;
  assigned_machine_code?: string | null;
  assigned_machine_name?: string | null;
  compatible_machine_ids: number[];
  assigned_operator_id?: number | null;
  assigned_operator_name?: string | null;
  priority: "LOW" | "NORMAL" | "HIGH" | "URGENT" | string;
  status: "PENDING" | "SCHEDULED" | "RUNNING" | "PAUSED" | "COMPLETED" | "CANCELLED" | string;
  awaiting_resume: boolean;
  is_urgent: boolean;
  planned_start_at?: string | null;
  planned_completion_at?: string | null;
  actual_start_at?: string | null;
  actual_completion_at?: string | null;
  delivery_deadline?: string | null;
  notes?: string | null;
  created_at: string;
  updated_at: string;
}

export interface DashboardOverview {
  company_name: string;
  timezone: string;
  server_time: string;
  server_utc_now: string;
  current_shift: string;
  planning_year: number;
  planning_month: number;
  kpis: {
    total_machines: number;
    running_machines: number;
    idle_machines: number;
    available_machines: number;
    maintenance_machines: number;
    breakdown_machines: number;
    offline_machines: number;
    total_jobs: number;
    pending_jobs: number;
    running_jobs: number;
    paused_jobs: number;
    urgent_jobs: number;
    completed_jobs: number;
    total_required_hours: number;
    completed_hours: number;
    remaining_hours: number;
    planned_utilization_pct: number | null;
    actual_utilization_pct: number | null;
  };
  machine_cards: Array<{
    machine_id: number;
    machine_code: string;
    machine_name: string;
    category_name: string;
    operational_status: string;
    tracking_mode: string;
    capacity_status: string;
    today_allocated_hours: number;
    today_available_hours: number;
    today_actual_hours?: number;
    last_updated_at: string;
    current_job: {
      id: number;
      job_number: string;
      tool_name: string;
      priority: string;
      required_hours: number;
      completed_hours: number;
      remaining_hours: number;
      is_overrun?: boolean;
      overrun_hours?: number;
      is_unplanned_execution?: boolean;
      progress_pct: number;
      assigned_operator_name?: string | null;
      estimated_completion?: string | null;
      session_id: number;
      started_at: string;
      current_session_elapsed_seconds: number;
      prior_elapsed_seconds: number;
      total_elapsed_seconds: number;
      total_elapsed_hours: number;
      last_updated_at: string;
    } | null;
    paused_job: {
      id: number;
      job_number: string;
      tool_name: string;
      required_hours: number;
      completed_hours: number;
      remaining_hours: number;
      is_overrun?: boolean;
      overrun_hours?: number;
      prior_elapsed_seconds: number;
    } | null;
    next_scheduled_job: {
      id: number;
      job_number: string;
      tool_name: string;
      status: string;
      priority: string;
      is_urgent?: boolean;
      remaining_hours: number;
    } | null;
    pending_urgent_job?: {
      id: number;
      job_number: string;
      tool_name: string;
      status: string;
      priority: string;
      remaining_hours: number;
    } | null;
    resume_blocked_by_urgent?: {
      job_id: number;
      job_number: string;
      tool_name: string;
      status: string;
      remaining_hours: number;
    } | null;
    awaiting_resume_job: {
      id: number;
      job_number: string;
      tool_name: string;
      completed_hours?: number;
      remaining_hours: number;
      is_overrun?: boolean;
      overrun_hours?: number;
      prior_elapsed_seconds?: number;
    } | null;
  }>;
  charts: {
    machine_utilization: Array<{
      machine_code: string;
      machine_name: string;
      planned_utilization_pct: number;
      actual_utilization_pct: number;
      available_hours: number;
      planned_hours: number;
      actual_hours: number;
    }>;
    required_vs_completed: Array<{
      job_number: string;
      tool_name: string;
      required_hours: number;
      completed_hours: number;
      remaining_hours: number;
    }>;
    job_status_distribution: Array<{ status: string; count: number }>;
    weekly_progress: Array<{ date: string; actual_hours: number }>;
    daily_capacity_vs_load: Array<{
      date: string;
      day: number;
      available_hours: number;
      planned_hours: number;
      actual_hours: number;
    }>;
    machine_heatmap: Array<{
      machine_code: string;
      machine_name: string;
      days: Array<{
        day: number;
        date: string;
        utilization_pct: number | null;
        capacity_status: string;
      }>;
    }>;
  };
  upcoming_deadlines: Array<{
    id: number;
    job_number: string;
    tool_name: string;
    status: string;
    priority: string;
    remaining_hours: number;
    delivery_deadline: string;
    is_overdue: boolean;
  }>;
  overloaded_machines: Array<{
    machine_id: number;
    machine_code: string;
    machine_name: string;
    date: string;
    planned_hours: number;
    available_hours: number;
    overload_hours: number;
  }>;
  recently_interrupted_jobs: Array<{
    id: number;
    interruption_type: string;
    interrupted_job_number: string | null;
    interrupted_tool_name: string | null;
    interrupting_job_number: string | null;
    reason: string;
    pre_pause_completed_hours: number;
    pre_pause_remaining_hours: number;
    interrupted_at: string;
    resumed_at: string | null;
  }>;
}

