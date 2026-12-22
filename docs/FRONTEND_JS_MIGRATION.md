# MachinaIQ — Frontend Technology Stack Migration (TypeScript → JavaScript / React.js)

**Branch:** `feat/frontend-javascript-migration` (branched from `main` @ `e534494`)  
**Scope:** Frontend-only conversion from React + TypeScript to **HTML5, CSS3, JavaScript (ES6+), and React.js (`.jsx` / `.js`)**.  
**Backend / Database:** Zero changes to Python/FastAPI code, REST/SSE contracts, PostgreSQL schema, Alembic migrations, auth, or Render/Neon configuration.

## 1. What Changed
- **37 files converted** using the TypeScript Compiler API (`jsx: Preserve`, `target: ESNext`, `module: ESNext`, zero diagnostics):
  - All `27` `.tsx` source files in `frontend/src/` → `.jsx`
  - All `3` runtime `.ts` source files (`hooks/useRealtime.js`, `services/api.js`, `utils/time.js`) → `.js`
  - All `3` frontend test files (`tests/app.test.jsx`, `tests/spreadsheet.test.jsx`, `tests/setup.js`) → `.jsx` / `.js`
  - `vite.config.ts` → `vite.config.js` (`setupFiles: "./tests/setup.js"`)
- **Removed TypeScript-only files & dependencies:**
  - Deleted `src/types/index.ts`, `src/vite-env.d.ts`, `tsconfig.json`, `tsconfig.tsbuildinfo`
  - Removed `typescript`, `@types/react`, `@types/react-dom` from `frontend/package.json` and regenerated `frontend/package-lock.json`
  - Updated `frontend/package.json` build script from `tsc -b && vite build` → `vite build`
- **Updated configs:**
  - `frontend/index.html`: `/src/main.tsx` → `/src/main.jsx`
  - `frontend/tailwind.config.js`: `content: ["./index.html", "./src/**/*.{js,jsx}"]`
  - `README.md` & `docs/ARCHITECTURE.md`: updated stack wording
- **Preserved unchanged:**
  - All 17 client pages, Super Admin Dashboard, Login, Demo Expiry, and Suspended screens
  - Exact Tailwind CSS, colors, layouts, typography, Recharts, Lucide icons, TanStack Table/Query, React Router
  - Original Capacity Checker free-text `Job Order *` field
  - In-app 9-column Spreadsheet View, import/export, real-time SSE, timers, and urgent job workflows

## 2. Production Build Parity
All 36 generated Vite production bundles match the pre-migration TypeScript build **byte-for-byte** (identical content hashes, including `index-BiDdCqKJ.css` `45.16 kB`, `index-C0uNKFvw.js` `269.95 kB`, `JobsPage-eJkJ0yyB.js` `112.54 kB`, `AdminPanelPage-CXKFvW6O.js` `30.13 kB`, and `CapacityCheckerPage-DpfynE8b.js` `18.57 kB`). Build time dropped from `11.68s` → `4.50s`.

## 3. Pre-Existing Backend Security Finding (Not Modified in This Branch)
During before/after Playwright isolation testing, a **pre-existing** missing `company_id` filter was observed on `main` (`e534494`) inside `backend/app/api/v1/capacity.py`:
- Lines `147`, `158`, `210` (`GET /api/v1/capacity/dashboard`): missing `Machine.company_id == current_user.company_id` / `ToolJob.company_id == current_user.company_id` (causes `Remaining Job Workload` & upcoming job list on `/` to include other tenants' jobs).
- Line `354` (`GET /api/v1/capacity/machines`): missing `Machine.company_id == current_user.company_id`.
- Line `452` (`POST /api/v1/capacity/checker/accept`): missing `Machine.company_id == current_user.company_id`.

Per strict frontend-only migration scope, **`backend/` was left untouched** on this branch. Fix this in a separate approved backend security hotfix before onboarding multiple live client tenants.
