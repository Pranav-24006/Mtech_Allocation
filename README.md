# M.Tech Supervisor Allocation

A supervisor-allocation app: FastAPI and Pandas process uploaded CSVs in memory, React provides the admin dashboard, and PostgreSQL stores the faculty catalogue plus protected, run-scoped allocation history containing assigned roll numbers only.

## Features

- Faculty catalogue synchronized with the 41 present faculty listed by the [official NIT Durgapur CSE directory](https://nitdgp.ac.in/department/computer-science-engineering/faculty-1). The directory's official name labels are used without titles.
- CSV validation and exact faculty-name-to-ID resolution (no fuzzy matching).
- Students are ranked by a cumulative merit score: GATE Score + GATE Marks + the sum of subject marks selected with the dashboard checkboxes. Equal totals share a rank; CSV order is used only to resolve allocation conflicts when capacity is limited.
- Four preference rounds run sequentially. Every student's Choice 1 is considered before Choice 2, and only unallocated students continue to later rounds.
- Per-round allocation results, pending counts, and faculty capacity snapshots, with CSV exports for each round.
- Final pending-student and available-faculty reports, plus a reset control that restores every faculty capacity to 2.
- A compact final allocation CSV with exactly three columns: faculty name, student 1 ID, and student 2 ID. Student IDs are roll numbers; faculty with no assignments have blank student fields.
- A detailed faculty-student sheet listing student IDs, names, and allocation rounds.
- Phase-two allocation appends to the selected saved run and uses capacity remaining in that run.
- Allocation history can be retrieved from the dashboard by selecting a saved run.
- Admin-token protection for allocation writes, capacity reset, and allocation-history reads.
- In-memory CSV downloads for allocations, the faculty-student sheet, pending students, available faculty, and faculty status.
- PostgreSQL stores assigned roll numbers, faculty IDs, allocation rounds, and run timestamps only. Student names, emails, marks, and preferences are never persisted.

## Requirements

- Python 3.11+
- Node.js 20+
- PostgreSQL 14+

## Local setup

1. Copy `.env.example` to `.env` and set `DATABASE_URL` to a PostgreSQL connection string. Set `ADMIN_API_TOKEN` to a strong private value; configure the same variable in Vercel's project environment.
2. To run the API locally, start PostgreSQL and configure `DATABASE_URL`, then start the API:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   uvicorn backend.app.main:app --reload
   ```

3. In another terminal, start the frontend:

   ```powershell
   cd frontend
   npm install
   npm run dev
   ```

The Vite development server proxies `/api` requests to the deployed API at `https://mtech-allocation.vercel.app` by default. Allocation requests require the admin token entered in the dashboard. To use a local API instead, set `API_PROXY_TARGET=http://localhost:8000` before starting Vite and start the backend as above. Startup creates or updates the `faculty`, `allocation_runs`, and `faculty_allocations` tables. Faculty IDs are preserved; faculty no longer in the active roster are deactivated rather than deleted so allocation history remains valid.

## CSV format

The input file must have these headers:

`Email, Roll Number, Name, GATE Score, GATE Marks, Subject 1, Subject 2, Subject 3, Subject 4, Choice 1, Choice 2, Choice 3, Choice 4`

Scores and marks must be numeric when present. Blank marks count as zero for ranking. A blank or unrecognized faculty choice is skipped; choices are matched to faculty names exactly after trimming surrounding whitespace. Roll numbers must be unique within an upload.

Each Phase 1 allocation creates a saved run. For Phase 2, upload the revised pending-student CSV and select the Phase 1 run in the dashboard; the service loads its saved assignments and capacity, then appends newly assigned roll numbers to that same run.

Use [example-students.csv](./frontend/public/example-students.csv) to test Phase 1. It contains synthetic student data and demonstrates cumulative scoring, all four rounds, and a pending student. Choose the subject marks to include before running Phase 1; Phase 2 uses the same selection. The same file is available from the dashboard's “Download synthetic example CSV” link.

The **Reset capacities** control sets active faculty `max_capacity` values to 2 for the next run. It does not delete or alter previous allocation history. A new Phase 1 submission always creates a separate run. Allocation, Phase 2, reset, and history endpoints require the configured admin token; if `ADMIN_API_TOKEN` is missing, protected API calls fail closed.

## Deployment

The root `vercel.json` builds the Vite frontend from `frontend/`, serves it from `frontend/dist`, and routes `/api/*` to the FastAPI function in `api/index.py`. Import the repository as a single Vercel project and set both `DATABASE_URL` and `ADMIN_API_TOKEN` in the project environment variables. Use a hosted PostgreSQL service reachable from Vercel; do not point it at a local database. Protected allocation/history routes stay unavailable until the admin token is configured.

Source repository: <https://github.com/Pranav-24006/Mtech_Allocation>. The Vercel GitHub App must have access to this repository before importing it. Add a hosted PostgreSQL connection as the Vercel `DATABASE_URL` environment variable before using the deployed API.

## Data handling

Student CSV contents are read into memory to validate, score, and allocate. PostgreSQL persists only allocated student roll numbers, their faculty IDs, allocation rounds, and run metadata. Names, emails, marks, preferences, pending students, and uploaded files are not persisted. Allocation-history APIs are protected by `ADMIN_API_TOKEN`; the dashboard keeps the token in memory only.
