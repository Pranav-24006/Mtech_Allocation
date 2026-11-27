# M.Tech Supervisor Allocation

A stateless supervisor-allocation app: FastAPI and Pandas process uploaded CSVs in memory, React provides the admin dashboard, and PostgreSQL stores only the faculty catalogue.

## Features

- Faculty catalogue synchronized with the 41 present faculty listed by the [official NIT Durgapur CSE directory](https://nitdgp.ac.in/department/computer-science-engineering/faculty-1). The directory's official name labels are used without titles.
- CSV validation and exact faculty-name-to-ID resolution (no fuzzy matching).
- Students are ranked by a cumulative merit score: GATE Score + GATE Marks + the sum of subject marks selected with the dashboard checkboxes. Equal totals share a rank; CSV order is used only to resolve allocation conflicts when capacity is limited.
- Four preference rounds run sequentially. Every student's Choice 1 is considered before Choice 2, and only unallocated students continue to later rounds.
- Per-round allocation results, pending counts, and faculty capacity snapshots, with CSV exports for each round.
- Final pending-student and available-faculty reports, plus a reset control that restores every faculty capacity to 2.
- A compact final allocation CSV with exactly three columns: faculty name, student 1 ID, and student 2 ID. Student IDs are roll numbers; faculty with no assignments have blank student fields.
- A detailed faculty-student sheet listing student IDs, names, and allocation rounds.
- Phase-two allocation against capacity left by the uploaded phase-one allocation CSV.
- In-memory CSV downloads for allocations, the faculty-student sheet, pending students, available faculty, and faculty status.
- No student, preference, or allocation tables; no upload or result files are persisted.

## Requirements

- Python 3.11+
- Node.js 20+
- PostgreSQL 14+

## Local setup

1. Copy `.env.example` to `.env` and set `DATABASE_URL` to a PostgreSQL connection string.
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

The Vite development server proxies `/api` requests to the deployed API at `https://mtech-allocation.vercel.app` by default, so the local preview works without a local database. Student CSV uploads from this preview are sent to the hosted API for in-memory processing. To use a local API instead, set `API_PROXY_TARGET=http://localhost:8000` before starting Vite and start the backend as above. The API creates only the `faculty` table and synchronizes its rows with the official present-faculty roster at startup. Existing IDs are preserved when an existing seed name is renamed to its official directory name; non-current seed rows are removed.

## CSV format

The input file must have these headers:

`Email, Roll Number, Name, GATE Score, GATE Marks, Subject 1, Subject 2, Subject 3, Subject 4, Choice 1, Choice 2, Choice 3, Choice 4`

Scores and marks must be numeric when present. Blank marks count as zero for ranking. A blank or unrecognized faculty choice is skipped; choices are matched to faculty names exactly after trimming surrounding whitespace. Roll numbers must be unique within an upload.

For phase two, upload the pending students with their revised choices and the downloaded phase-one **Final Allocation List**. Faculty names in the compact allocation CSV are mapped to the current catalogue to recover capacity without saving student data on the server. Students already in that file cannot be allocated again. Earlier detailed allocation CSVs with `Roll Number` and `faculty_id` are also accepted.

Use [example-students.csv](./frontend/public/example-students.csv) to test Phase 1. It contains synthetic student data and demonstrates cumulative scoring, all four rounds, and a pending student. Choose the subject marks to include before running Phase 1; Phase 2 uses the same selection. The same file is available from the dashboard's “Download synthetic example CSV” link.

The **Reset capacities** control sets every faculty member's database `max_capacity` to 2. It affects future allocation runs only; it does not change any already-generated result CSVs. The reset endpoint currently has no admin authentication, like the rest of the app, so restrict access before exposing this dashboard to untrusted users.

## Deployment

The root `vercel.json` builds the Vite frontend from `frontend/`, serves it from `frontend/dist`, and routes `/api/*` to the FastAPI function in `api/index.py`. Import the repository as a single Vercel project and set `DATABASE_URL` in the project environment variables. Use a hosted PostgreSQL service reachable from Vercel; do not point it at a local database.

Source repository: <https://github.com/Pranav-24006/Mtech_Allocation>. The Vercel GitHub App must have access to this repository before importing it. Add a hosted PostgreSQL connection as the Vercel `DATABASE_URL` environment variable before using the deployed API.

## Data handling

Student CSV contents are read into memory to validate, score, allocate, and build the response/download CSVs. They are not written to disk, logged, cached, or inserted into PostgreSQL. Only `faculty` rows are persisted.
