# MachinaIQ Security Test Report

## Executed checks

- `backend/tests/test_security.py::test_login_invalid_nonexistent_and_password_hash`: passed (invalid credentials, nonexistent user, password-hash verification).
- `backend/tests/test_security.py::test_role_permissions_search_injection_and_disabled_account`: passed (permission denials, SQL-like search input, disabled account).
- Additional backend and E2E role-gated access paths passed within the complete suites.
- Dynamic API responses are marked `Cache-Control: no-store`; browser requests use no-store caching.
- SSE authentication continues to use the HttpOnly cookie; access tokens are not passed in the EventSource query string in the current frontend.

## Not assessed

No external penetration test, TLS/certificate deployment, PostgreSQL-specific security test, production secret-management review, or LAN exposure test was performed. Docker/PostgreSQL and company deployment prerequisites remain blocked. These results are local automated checks, not a production security certification.
