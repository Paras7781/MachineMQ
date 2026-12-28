# MachinaIQ — Security, Privacy & Role-Based Access Control Architecture

## 1. Roles & Exact Permission Matrix

MachinaIQ enforces strict separation across three backend-verified roles. All permissions are enforced inside FastAPI middleware and route dependencies—UI hiding is purely cosmetic.

| Capability / Endpoint Group | `SUPER_ADMIN` (Platform Owner) | `CLIENT_ADMIN` (Company Admin) | `OPERATOR` (Shop Floor) |
| --- | :---: | :---: | :---: |
| Create / view client company metadata & aggregate counts | Allow | Deny (`403`) | Deny (`403`) |
| Manage demo / purchased licenses, expiry, suspension, reactivation, retention | Allow | Deny (`403`) | Deny (`403`) |
| Provision pending-activation Client Admin & resend activation link (no token/password returned) | Allow | Deny (`403`) | Deny (`403`) |
| View platform-level audit logs (`audit_scope = PLATFORM`, redacted) | Allow | Deny (`403`) | Deny (`403`) |
| Set / reset client password, retrieve hashes, impersonate client, or redirect verified email | **Deny (`403`)** | Own account / via private link only | Own account / via private link only |
| Export client operational ZIP (`GET /api/v1/admin/clients/{id}/export`) | **Deny (`403`)** | Use `/api/v1/workspace/export` | Deny (`403`) |
| View client operational dashboards, machines, jobs, spreadsheets, reports, schedules | **Deny (`403`)** | Allow (own company) | Authorized read only |
| Manage machines, categories, families, shifts, holidays, capacity exceptions | Deny (`403`) | Allow (own company) | Deny (`403`) |
| Create / edit / delete jobs, urgent insert, estimate revision, cancel, reattribute progress | Deny (`403`) | Allow (own company) | Deny (`403`) |
| Production execution: Start, Pause, Resume, Progress, Complete, Report Breakdown | Deny (`403`) | Allow (own company) | Allow (own company) |
| View assigned/company jobs, machines, queues, execution history, notifications, SSE | Deny (`403`) | Allow (own company) | Allow (own company) |
| Production planning writes, auto-schedule, rebalance, manual allocations, queue reorder | Deny (`403`) | Allow (own company) | Deny (`403`) |
| Capacity Checker evaluate / accept | Deny (`403`) | Allow (own company) | Evaluate read denied / Accept denied (`403`) |
| Spreadsheet View batch-save, XLSX/CSV export, Excel/CSV Import | Deny (`403`) | Allow (own company) | Deny (`403`) |
| Generate, download, delete management reports (XLSX / CSV / ZIP) | Deny (`403`) | Allow (own company) | Deny (`403`) |
| Company settings (`PUT /api/v1/settings`) & Sync client tokens | Deny (`403`) | Allow (own company) | Deny (`403`) |
| Company operational audit logs (`GET /api/v1/audit-logs`) | Deny (`403`) | Allow (own company) | Deny (`403`) |
| Manage company employees/operators (`GET/POST/PATCH /api/v1/workspace/users*`) | Deny (`403`) | Allow (own company, no `SUPER_ADMIN`) | Deny (`403`) |
| Self-service company data ZIP export (`GET /api/v1/workspace/export`) | Deny (`403`) | Allow (own company) | Deny (`403`) |
| Own password change, email change verification, active session list & revocation | Allow (own) | Allow (own) | Allow (own) |
| Public: Login, Activate Account, Forgot Password, Reset Password, Verify Email | Public | Public | Public |

## 2. Independent Account Activation & Password Recovery

- Passwords are always hashed with **Argon2id** (`time_cost=2, memory_cost=19456, parallelism=1`).
- Single-use tokens (`ACTIVATION`, `PASSWORD_RESET`, `EMAIL_VERIFICATION`) are generated with `secrets.token_urlsafe(32)`, salted with `SECRET_KEY`, and stored **only as SHA-256 hashes** in `account_tokens`.
- Creating a new client workspace or employee creates the account in `PENDING_ACTIVATION` state with an unusable random password hash. Login is blocked until the user activates their account privately and sets their own password.
- Tokens are **never** returned in HTTP responses, logged, or included in audit logs.
- Resending an activation link invalidates prior unused activation tokens for that user.
- `POST /api/v1/auth/forgot-password` is rate-limited and always returns a generic `200 OK` message to avoid account enumeration.
- Password resets revoke **all** active sessions (`auth_sessions`) for that user.
- Changing password revokes all **other** active sessions for that user.
- Email changes require the user's current password and send a verification link to the **new email address**; the account's active email is updated only after verification succeeds.

## 3. Email Delivery Infrastructure & Required Render Environment Variables

Current codebase inspection found **no SMTP or transactional email provider configured**. MachinaIQ uses Python's standard-library `smtplib` + TLS/SSL (`backend/app/services/email_service.py`) with zero new runtime dependencies.

When SMTP is not configured:
- MachinaIQ **does not pretend emails were sent**.
- MachinaIQ **does not expose activation/recovery tokens to the Super Admin or API caller**.
- Responses honestly report `email_sent: false` and `delivery_status: "EMAIL_NOT_CONFIGURED"`.

Required environment variables to enable live email delivery on Render:

| Variable | Example / Default | Required | Purpose |
| --- | --- | :---: | --- |
| `APP_PUBLIC_URL` | `https://machinemq.onrender.com` | Yes | Base URL used inside emailed activation, reset, and verification links |
| `SMTP_HOST` | `smtp.resend.com` / `smtp.gmail.com` / `smtp-relay.brevo.com` | Yes | SMTP relay hostname |
| `SMTP_PORT` | `587` (STARTTLS) or `465` (SSL) | Yes | SMTP port |
| `SMTP_USERNAME` | *(secret)* | Yes | SMTP auth username / API user |
| `SMTP_PASSWORD` | *(secret)* | Yes | SMTP auth password / app password / API key |
| `SMTP_USE_TLS` | `true` | Optional | Enable STARTTLS (`587`) |
| `SMTP_USE_SSL` | `false` | Optional | Enable implicit TLS (`465`) |
| `SMTP_FROM_EMAIL` | `noreply@yourdomain.com` | Yes | Verified sender email address |
| `SMTP_FROM_NAME` | `MachinaIQ` | Optional | Sender display name |

## 4. Audit Log Separation

- `audit_logs.audit_scope` separates records strictly into:
  - **`PLATFORM`**: workspace creation, activation sent/resent/completed, license creation/extension/conversion, suspension/reactivation, retention updates, owner login, account recovery/email-change security events.
  - **`CLIENT`**: machine configuration, job CRUD, scheduling/planning, spreadsheets, execution status changes, employee management, sync operations, company data export.
- All audit payloads redact sensitive keys (`password`, `password_hash`, `token`, `activation_token`, `reset_token`, `email_verification_token`, `access_token`, `refresh_token`, `secret`, `secret_key`, `temporary_password`, `sync_token`, `activation_url`, `reset_url`, `verification_url`).
- Super Admin's `GET /api/v1/admin/audit-logs` strictly filters `audit_scope == 'PLATFORM'`.
- Client Admin's `GET /api/v1/audit-logs` strictly filters `company_id == actor.company_id AND audit_scope == 'CLIENT'`.

## 5. Privacy-Safe Support Provisions

Platform owners do **not** have impersonation, hidden bypasses, or emergency data-access backdoors. Support uses:
- Request correlation IDs (`X-Correlation-ID`) returned on every response.
- Redacted technical server logs (no passwords, tokens, cookies, or operational records).
- Isolated demonstration workspaces created strictly with synthetic data.
- Client-approved live screen-sharing sessions.
- Client-generated diagnostic exports performed by the Client Admin.

## 6. Infrastructure Privacy Limitations (Honest Disclosure)

Application-level RBAC and tenant scoping prevent the platform owner from viewing, modifying, or exporting client operational data **through the MachinaIQ application**.

However, **privileged infrastructure credentials** (Neon PostgreSQL owner connection strings, Render dashboard/environment access, unencrypted database backups, SMTP relay dashboards, and raw container logs) still grant technical access outside the application. MachinaIQ does **not** claim client-held zero-knowledge encryption.

Recommended operational controls without changing the current hosting architecture:
- Protect Render, Neon, GitHub, and SMTP accounts with strong unique passwords and hardware/app MFA.
- Limit database credentials to the least-privileged runtime role where feasible and store backups encrypted at rest in restricted storage.
- Rotate `SECRET_KEY`, `DATABASE_URL`, and SMTP credentials periodically and after any suspected exposure.
- Keep `DEFAULT` client's legacy password rotated privately via the forgot-password/change-password flow once SMTP is active, and revoke any unused historical sync tokens from **Settings → Desktop Sync**.
- Client-controlled application-level encryption is intentionally **deferred** pending separate approval and key-management design.
