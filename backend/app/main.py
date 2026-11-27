import os
import hmac
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from backend.app.allocation import (
    allocate_phase_one,
    allocate_phase_two_with_prior,
)
from backend.app.database import (
    append_allocation_assignments,
    create_allocation_run,
    engine,
    fetch_allocation_run,
    fetch_allocation_runs,
    fetch_faculty,
    initialize_faculty_table,
    reset_faculty_capacities,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize_faculty_table()
    yield
    engine.dispose()


app = FastAPI(title="M.Tech Supervisor Allocation API", version="1.0.0", lifespan=lifespan)

origins = [
    origin.strip()
    for origin in os.getenv("FRONTEND_ORIGINS", "http://localhost:5173").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)


def _require_admin(authorization: Annotated[str | None, Header()] = None) -> None:
    expected_token = os.getenv("ADMIN_API_TOKEN")
    if not expected_token:
        raise HTTPException(
            status_code=503,
            detail="Admin API is not configured. Set ADMIN_API_TOKEN before using allocation features.",
        )
    scheme, separator, supplied_token = (authorization or "").partition(" ")
    if (
        not separator
        or scheme.lower() != "bearer"
        or not hmac.compare_digest(supplied_token, expected_token)
    ):
        raise HTTPException(
            status_code=401,
            detail="A valid admin token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _faculty_or_error() -> list[dict[str, object]]:
    try:
        faculty = fetch_faculty()
    except SQLAlchemyError as error:
        raise HTTPException(status_code=503, detail="Faculty database is unavailable.") from error
    if not faculty:
        raise HTTPException(status_code=503, detail="Faculty catalogue is empty.")
    return faculty


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/faculty")
def faculty_catalogue() -> dict[str, list[dict[str, object]]]:
    return {"faculty": _faculty_or_error()}


@app.post("/api/faculty/reset-capacity", dependencies=[Depends(_require_admin)])
def reset_capacity() -> dict[str, list[dict[str, object]]]:
    try:
        faculty = reset_faculty_capacities()
    except SQLAlchemyError as error:
        raise HTTPException(status_code=503, detail="Faculty database is unavailable.") from error
    if not faculty:
        raise HTTPException(status_code=503, detail="Faculty catalogue is empty.")
    return {"faculty": faculty}


@app.post("/api/allocate", dependencies=[Depends(_require_admin)])
async def allocate(
    file: Annotated[UploadFile, File()],
    selected_subjects: Annotated[list[str] | None, Form()] = None,
) -> dict[str, object]:
    faculty = _faculty_or_error()
    contents = await file.read()
    result = allocate_phase_one(
        contents,
        file.filename or "",
        faculty,
        selected_subjects,
    )
    try:
        result["allocation_run_id"] = create_allocation_run(result["allocations"])
    except SQLAlchemyError as error:
        raise HTTPException(status_code=503, detail="Could not save allocation history.") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return result


@app.post("/api/allocate/phase-two", dependencies=[Depends(_require_admin)])
async def allocate_again(
    pending_file: Annotated[UploadFile, File()],
    allocation_run_id: Annotated[int, Form()],
    selected_subjects: Annotated[list[str] | None, Form()] = None,
) -> dict[str, object]:
    faculty = _faculty_or_error()
    try:
        prior_run = fetch_allocation_run(allocation_run_id)
    except SQLAlchemyError as error:
        raise HTTPException(status_code=503, detail="Allocation history is unavailable.") from error
    if prior_run is None:
        raise HTTPException(status_code=404, detail="Allocation run was not found.")
    pending_contents = await pending_file.read()
    result = allocate_phase_two_with_prior(
        pending_contents,
        pending_file.filename or "",
        prior_run["allocations"],
        faculty,
        selected_subjects,
    )
    prior_student_ids = {row["student_id"] for row in prior_run["allocations"]}
    new_allocations = [
        row for row in result["allocations"]
        if row["Roll Number"] not in prior_student_ids
    ]
    try:
        append_allocation_assignments(allocation_run_id, new_allocations)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except SQLAlchemyError as error:
        raise HTTPException(status_code=503, detail="Could not save allocation history.") from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    result["allocation_run_id"] = allocation_run_id
    return result


@app.get("/api/allocation-runs", dependencies=[Depends(_require_admin)])
def allocation_runs() -> dict[str, list[dict[str, object]]]:
    try:
        return {"runs": fetch_allocation_runs()}
    except SQLAlchemyError as error:
        raise HTTPException(status_code=503, detail="Allocation history is unavailable.") from error


@app.get("/api/allocation-runs/{allocation_run_id}", dependencies=[Depends(_require_admin)])
def allocation_run_details(allocation_run_id: int) -> dict[str, object]:
    try:
        run = fetch_allocation_run(allocation_run_id)
    except SQLAlchemyError as error:
        raise HTTPException(status_code=503, detail="Allocation history is unavailable.") from error
    if run is None:
        raise HTTPException(status_code=404, detail="Allocation run was not found.")

    grouped: dict[int, dict[str, object]] = {}
    for allocation in run["allocations"]:
        faculty_id = int(allocation["faculty_id"])
        row = grouped.setdefault(
            faculty_id,
            {
                "faculty_id": faculty_id,
                "Faculty Name": allocation["faculty_name"],
                "Student 1 ID": "",
                "Student 2 ID": "",
            },
        )
        slot = int(allocation["slot_number"])
        row[f"Student {slot} ID"] = allocation["student_id"]
    return {
        "allocation_run_id": run["allocation_run_id"],
        "created_at": run["created_at"],
        "allocations": list(grouped.values()),
    }
