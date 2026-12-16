from typing import Dict, List

ALL_PERMISSIONS: List[tuple[str, str, str]] = [
    ("dashboard:view", "Dashboard", "View production dashboard and KPIs"),
    ("machines:view", "Machines", "View machine master and live status"),
    ("machines:write", "Machines", "Create, edit, and deactivate machines"),
    ("machines:configure", "Machines", "Configure machine capacity and capabilities"),
    ("jobs:view", "Jobs", "View tool jobs and queues"),
    ("jobs:create", "Jobs", "Create new tool jobs"),
    ("jobs:edit", "Jobs", "Edit tool job details and assignments"),
    ("jobs:cancel", "Jobs", "Cancel tool jobs"),
    ("planning:view", "Planning", "View monthly production plans and Gantt schedules"),
    ("planning:edit", "Planning", "Edit daily machine allocations and reorder queues"),
    ("planning:approve_reschedule", "Planning", "Approve downstream rescheduling impacts"),
    ("planning:approve_overload", "Planning", "Authorize controlled machine overload"),
    ("execution:view", "Execution", "View operator workspace and execution history"),
    ("execution:operate", "Execution", "Start, update hours, pause, resume, and complete jobs"),
    ("execution:correct_history", "Execution", "Perform authorized corrections to historical progress"),
    ("execution:urgent_insert", "Execution", "Insert urgent interrupting jobs"),
    ("execution:approve_interruption", "Execution", "Approve urgent interruptions and exceptions"),
    ("execution:report_breakdown", "Execution", "Report machine breakdown or downtime"),
    ("calendar:view", "Calendar", "View shifts, holidays, and capacity calendar"),
    ("calendar:write", "Calendar", "Manage shifts, holidays, maintenance, and capacity exceptions"),
    ("utilization:view", "Utilization", "View machine, category, and shop utilization analytics"),
    ("reports:view", "Reports", "View generated reports and history"),
    ("reports:generate", "Reports", "Trigger manual report generation"),
    ("reports:download", "Reports", "Download Excel, CSV, and ZIP reports"),
    ("reports:configure", "Reports", "Configure report templates and regeneration policies"),
    ("imports:view", "Imports", "View Excel import batches and validation logs"),
    ("imports:execute", "Imports", "Upload and import Excel master schedule workbooks"),
    ("users:view", "Users", "View user directory"),
    ("users:manage", "Users", "Create, edit, deactivate users and reset passwords"),
    ("roles:view", "Roles", "View roles and permissions"),
    ("roles:manage", "Roles", "Manage role permission assignments"),
    ("audit:view", "Audit", "Search and view immutable audit logs"),
    ("settings:view", "Settings", "View application and company settings"),
    ("settings:manage", "Settings", "Modify application, backup, and company settings"),
    ("notifications:view", "Notifications", "View and acknowledge notifications"),
]

COMMON_VIEW_PERMISSIONS: List[str] = [
    "dashboard:view",
    "machines:view",
    "jobs:view",
    "planning:view",
    "execution:view",
    "calendar:view",
    "utilization:view",
    "reports:view",
    "imports:view",
    "audit:view",
    "settings:view",
    "notifications:view",
]

ROLE_DEFAULT_PERMISSIONS: Dict[str, List[str]] = {
    "ADMIN": [p[0] for p in ALL_PERMISSIONS],
    "PLANNER": sorted(
        set(
            COMMON_VIEW_PERMISSIONS
            + [
                "jobs:create",
                "jobs:edit",
                "jobs:cancel",
                "planning:edit",
                "planning:approve_reschedule",
                "planning:approve_overload",
                "execution:urgent_insert",
                "reports:generate",
                "reports:download",
            ]
        )
    ),
    "OPERATOR": sorted(
        set(
            COMMON_VIEW_PERMISSIONS
            + [
                "execution:operate",
                "execution:report_breakdown",
                "reports:download",
            ]
        )
    ),
    "SUPERVISOR": sorted(
        set(
            COMMON_VIEW_PERMISSIONS
            + [
                "jobs:edit",
                "planning:approve_reschedule",
                "planning:approve_overload",
                "execution:operate",
                "execution:correct_history",
                "execution:urgent_insert",
                "execution:approve_interruption",
                "execution:report_breakdown",
                "reports:download",
                "audit:view",
            ]
        )
    ),
    "VIEWER": sorted(
        set(
            COMMON_VIEW_PERMISSIONS
            + [
                "reports:download",
            ]
        )
    ),
}

