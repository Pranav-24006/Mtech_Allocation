from __future__ import annotations

from io import BytesIO, StringIO
from typing import Any

import pandas as pd
from fastapi import HTTPException


REQUIRED_COLUMNS = [
    "Email",
    "Roll Number",
    "Name",
    "GATE Score",
    "GATE Marks",
    "Subject 1",
    "Subject 2",
    "Subject 3",
    "Subject 4",
    "Choice 1",
    "Choice 2",
    "Choice 3",
    "Choice 4",
]
STUDENT_COLUMNS = ["Email", "Roll Number", "Name", "GATE Score", "GATE Marks"]
SUBJECT_COLUMNS = [f"Subject {number}" for number in range(1, 5)]
CHOICE_COLUMNS = [f"Choice {number}" for number in range(1, 5)]
FINAL_ALLOCATION_COLUMNS = [
    "Faculty Name",
    "Student 1 ID",
    "Student 2 ID",
]
ALLOCATION_EXPORT_COLUMNS = [
    "Rank",
    "Roll Number",
    "Name",
    "GATE Marks",
    "GATE Score",
    "Total Merit Score",
    *SUBJECT_COLUMNS,
    "Allocation Round",
    "faculty_id",
    "Assigned Faculty",
]
FACULTY_STUDENT_EXPORT_COLUMNS = [
    "Faculty ID",
    "Faculty",
    "Student ID (Roll Number)",
    "Student Name",
    "Allocation Round",
]


def _read_csv(contents: bytes, filename: str, allow_empty: bool = False) -> pd.DataFrame:
    if not filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Upload a .csv file.")
    try:
        frame = pd.read_csv(BytesIO(contents), dtype=str, keep_default_na=False)
    except (UnicodeDecodeError, pd.errors.ParserError) as error:
        raise HTTPException(status_code=400, detail="The uploaded CSV could not be read.") from error
    if frame.empty and not allow_empty:
        raise HTTPException(status_code=400, detail="The uploaded CSV has no student rows.")
    return frame


def _validate_students(frame: pd.DataFrame) -> pd.DataFrame:
    missing = [column for column in REQUIRED_COLUMNS if column not in frame.columns]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Missing required CSV columns: {', '.join(missing)}.",
        )
    result = frame[REQUIRED_COLUMNS].copy()
    for column in ("Email", "Roll Number", "Name"):
        result[column] = result[column].astype(str).str.strip()
        if result[column].eq("").any():
            raise HTTPException(status_code=400, detail=f"{column} cannot be blank.")
    if result["Roll Number"].duplicated().any():
        raise HTTPException(status_code=400, detail="Roll Number values must be unique in the uploaded CSV.")

    for column in ["GATE Score", "GATE Marks", *SUBJECT_COLUMNS]:
        values = result[column].astype(str).str.strip().replace("", "0")
        numeric = pd.to_numeric(values, errors="coerce")
        if numeric.isna().any():
            raise HTTPException(status_code=400, detail=f"{column} must contain numeric values or be blank.")
        if (numeric < 0).any():
            raise HTTPException(status_code=400, detail=f"{column} cannot be negative.")
        maximum = 1000 if column == "GATE Score" else 100 if column == "GATE Marks" else 25
        if (numeric > maximum).any():
            raise HTTPException(status_code=400, detail=f"{column} cannot exceed {maximum}.")
        result[column] = numeric

    for column in CHOICE_COLUMNS:
        result[column] = result[column].astype(str).str.strip()
    return result


def _faculty_lookup(faculty: list[dict[str, Any]]) -> tuple[dict[str, int], dict[int, str]]:
    name_to_id = {str(item["name"]): int(item["faculty_id"]) for item in faculty}
    id_to_name = {int(item["faculty_id"]): str(item["name"]) for item in faculty}
    return name_to_id, id_to_name


def _status_rows(
    faculty: list[dict[str, Any]],
    assigned_counts: dict[int, int],
) -> list[dict[str, Any]]:
    return [
        {
            "faculty_id": int(item["faculty_id"]),
            "Faculty": str(item["name"]),
            "Assigned Count": assigned_counts.get(int(item["faculty_id"]), 0),
            "Remaining Slots": max(
                int(item["max_capacity"]) - assigned_counts.get(int(item["faculty_id"]), 0),
                0,
            ),
        }
        for item in faculty
    ]


def _allocate(
    students: pd.DataFrame,
    faculty: list[dict[str, Any]],
    prior_allocations: pd.DataFrame | None = None,
    selected_subjects: list[str] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, list[dict[str, Any]], list[dict[str, Any]]]:
    name_to_id, id_to_name = _faculty_lookup(faculty)
    scored = _validate_students(students)
    if selected_subjects is None:
        selected_subjects = SUBJECT_COLUMNS
    unknown_subjects = [subject for subject in selected_subjects if subject not in SUBJECT_COLUMNS]
    if unknown_subjects:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown subject columns: {', '.join(unknown_subjects)}.",
        )
    if not selected_subjects:
        raise HTTPException(status_code=400, detail="Select at least one subject mark for merit scoring.")
    selected_subjects = [subject for subject in SUBJECT_COLUMNS if subject in selected_subjects]
    scored["Total Merit Score"] = (
        scored["GATE Score"] + scored["GATE Marks"] + scored[selected_subjects].sum(axis=1)
    )
    scored = scored.sort_values("Total Merit Score", ascending=False, kind="mergesort")
    scored["Rank"] = scored["Total Merit Score"].rank(method="min", ascending=False).astype(int)

    assigned_by_roll: dict[str, int] = {}
    assignment_round_by_roll: dict[str, int] = {}
    counts: dict[int, int] = {}
    if prior_allocations is not None:
        required_prior = {"Roll Number", "faculty_id"}
        if not required_prior.issubset(prior_allocations.columns):
            raise HTTPException(
                status_code=400,
                detail="Phase-one allocation CSV must contain Roll Number and faculty_id columns.",
            )
        prior = prior_allocations[["Roll Number", "faculty_id"]].copy()
        prior["Roll Number"] = prior["Roll Number"].astype(str).str.strip()
        if prior["Roll Number"].duplicated().any():
            raise HTTPException(
                status_code=400,
                detail="Phase-one allocation CSV contains duplicate Roll Number values.",
            )
        for row in prior.itertuples(index=False):
            if pd.isna(row.faculty_id) or str(row.faculty_id).strip() == "":
                continue
            try:
                numeric_id = float(row.faculty_id)
            except (TypeError, ValueError) as error:
                raise HTTPException(status_code=400, detail="Phase-one faculty_id values must be integers.") from error
            if not numeric_id.is_integer():
                raise HTTPException(status_code=400, detail="Phase-one faculty_id values must be integers.")
            faculty_id = int(numeric_id)
            if faculty_id not in id_to_name:
                raise HTTPException(
                    status_code=400,
                    detail="Phase-one allocation CSV contains a faculty_id not present in the current catalogue.",
                )
            assigned_by_roll[str(row[0])] = faculty_id
            counts[faculty_id] = counts.get(faculty_id, 0) + 1
        if set(assigned_by_roll).intersection(set(scored["Roll Number"])):
            raise HTTPException(
                status_code=400,
                detail="Phase-two input includes students already allocated in phase one.",
            )
    for item in faculty:
        faculty_id = int(item["faculty_id"])
        if counts.get(faculty_id, 0) > int(item["max_capacity"]):
            raise HTTPException(
                status_code=400,
                detail="Phase-one allocations exceed a faculty member's current capacity.",
            )

    capacities = {
        int(item["faculty_id"]): int(item["max_capacity"])
        for item in faculty
    }
    rounds: list[dict[str, Any]] = []
    for round_number, choice in enumerate(CHOICE_COLUMNS, start=1):
        allocated_this_round: list[str] = []
        for _, student in scored.iterrows():
            roll_number = str(student["Roll Number"])
            if roll_number in assigned_by_roll:
                continue
            faculty_id = name_to_id.get(str(student[choice]))
            if faculty_id is None or counts.get(faculty_id, 0) >= capacities[faculty_id]:
                continue
            assigned_by_roll[roll_number] = faculty_id
            assignment_round_by_roll[roll_number] = round_number
            counts[faculty_id] = counts.get(faculty_id, 0) + 1
            allocated_this_round.append(roll_number)

        round_result = _allocation_frame(
            scored,
            assigned_by_roll,
            assignment_round_by_roll,
            id_to_name,
        )
        round_allocations = round_result[
            round_result["Roll Number"].isin(allocated_this_round)
        ].copy()
        round_status = _status_rows(faculty, counts)
        rounds.append(
            {
                "round": round_number,
                "choice": choice,
                "allocations": _records(round_allocations),
                "metrics": {
                    "allocated": len(round_allocations),
                    "pending": int((round_result["Status"] == "Pending").sum()),
                    "available_slots": sum(
                        int(row["Remaining Slots"]) for row in round_status
                    ),
                },
                "faculty_status": round_status,
            }
        )

    result = _allocation_frame(
        scored,
        assigned_by_roll,
        assignment_round_by_roll,
        id_to_name,
    )
    pending = result[result["Status"] == "Pending"].copy()

    status_counts = counts.copy()
    status = _status_rows(faculty, status_counts)
    if prior_allocations is not None:
        prior_assigned = prior_allocations[prior_allocations["faculty_id"].notna()].copy()
        prior_assigned["faculty_id"] = pd.to_numeric(prior_assigned["faculty_id"], errors="coerce")
        for row in prior_assigned.itertuples(index=False):
            faculty_id = int(row.faculty_id)
            status_counts[faculty_id] = max(status_counts.get(faculty_id, 0), counts.get(faculty_id, 0))
        status = _status_rows(faculty, status_counts)
    return result, pending, status, rounds


def _allocation_frame(
    scored: pd.DataFrame,
    assigned_by_roll: dict[str, int],
    assignment_round_by_roll: dict[str, int],
    id_to_name: dict[int, str],
) -> pd.DataFrame:
    result = scored.copy()
    result["faculty_id"] = result["Roll Number"].map(assigned_by_roll).astype("Int64")
    result["Allocation Round"] = result["Roll Number"].map(assignment_round_by_roll).astype("Int64")
    result["Assigned Faculty"] = result["faculty_id"].map(
        lambda value: id_to_name.get(int(value), "") if not pd.isna(value) else ""
    )
    result["Status"] = result["faculty_id"].map(lambda value: "Allocated" if not pd.isna(value) else "Pending")
    ordered_columns = [
        "Rank",
        "Email",
        "Roll Number",
        "Name",
        "GATE Score",
        "GATE Marks",
        "Total Merit Score",
        *SUBJECT_COLUMNS,
        *CHOICE_COLUMNS,
        "Allocation Round",
        "faculty_id",
        "Assigned Faculty",
        "Status",
    ]
    return result[ordered_columns]


def _csv_text(frame: pd.DataFrame, columns: list[str] | None = None) -> str:
    output = StringIO()
    selected = frame if columns is None else frame.reindex(columns=columns)
    selected.to_csv(output, index=False)
    return output.getvalue()


def _allocation_csv(frame: pd.DataFrame) -> str:
    return _csv_text(frame, ALLOCATION_EXPORT_COLUMNS)


def _faculty_student_rows(
    allocations: pd.DataFrame,
    faculty_status: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    faculty_ids = (
        pd.to_numeric(allocations["faculty_id"], errors="coerce")
        if "faculty_id" in allocations
        else pd.Series(index=allocations.index, dtype="float64")
    )
    rows: list[dict[str, Any]] = []
    for faculty in faculty_status:
        faculty_id = int(faculty["faculty_id"])
        assigned = allocations.loc[faculty_ids == faculty_id]
        if "slot_number" in assigned:
            assigned = assigned.assign(
                _numeric_slot=pd.to_numeric(assigned["slot_number"], errors="coerce"),
                _numeric_rank=pd.to_numeric(assigned["Rank"], errors="coerce")
                if "Rank" in assigned
                else 0,
            ).sort_values(
                ["_numeric_slot", "_numeric_rank"],
                kind="mergesort",
                na_position="last",
            )
        elif "Rank" in assigned:
            assigned = assigned.assign(
                _numeric_rank=pd.to_numeric(assigned["Rank"], errors="coerce")
            ).sort_values("_numeric_rank", kind="mergesort", na_position="last")
        if assigned.empty:
            rows.append(
                {
                    "Faculty ID": faculty_id,
                    "Faculty": faculty["Faculty"],
                    "Student ID (Roll Number)": "",
                    "Student Name": "",
                    "Allocation Round": "",
                }
            )
            continue
        for _, student in assigned.iterrows():
            roll_number = student.get("Roll Number", "")
            student_name = student.get("Name", "")
            allocation_round = student.get("Allocation Round", "")
            rows.append(
                {
                    "Faculty ID": faculty_id,
                    "Faculty": faculty["Faculty"],
                    "Student ID (Roll Number)": "" if pd.isna(roll_number) else str(roll_number),
                    "Student Name": "" if pd.isna(student_name) else str(student_name),
                    "Allocation Round": (
                        ""
                        if pd.isna(allocation_round) or str(allocation_round).strip() == ""
                        else int(allocation_round)
                    ),
                }
            )
    return rows


def _final_allocation_rows(
    allocations: pd.DataFrame,
    faculty_status: list[dict[str, Any]],
) -> list[dict[str, str]]:
    students_by_faculty: dict[int, list[str]] = {}
    for row in _faculty_student_rows(allocations, faculty_status):
        student_id = row["Student ID (Roll Number)"]
        if student_id:
            students_by_faculty.setdefault(int(row["Faculty ID"]), []).append(student_id)

    rows = []
    for faculty in faculty_status:
        faculty_id = int(faculty["faculty_id"])
        assigned = students_by_faculty.get(faculty_id, [])
        if len(assigned) > 2:
            raise HTTPException(
                status_code=400,
                detail="The final allocation CSV supports a maximum of two students per faculty member.",
            )
        rows.append(
            {
                "Faculty Name": str(faculty["Faculty"]),
                "Student 1 ID": assigned[0] if assigned else "",
                "Student 2 ID": assigned[1] if len(assigned) > 1 else "",
            }
        )
    return rows


def _normalize_phase_one_allocations(
    frame: pd.DataFrame,
    faculty: list[dict[str, Any]],
) -> pd.DataFrame:
    if {"Roll Number", "faculty_id"}.issubset(frame.columns):
        return frame

    name_to_id, _ = _faculty_lookup(faculty)
    if set(FINAL_ALLOCATION_COLUMNS).issubset(frame.columns):
        rows = []
        for _, row in frame.iterrows():
            faculty_name = str(row["Faculty Name"]).strip()
            student_ids = [
                str(row[column]).strip()
                for column in FINAL_ALLOCATION_COLUMNS[1:]
                if str(row[column]).strip()
            ]
            if not student_ids:
                continue
            faculty_id = name_to_id.get(faculty_name)
            if faculty_id is None:
                raise HTTPException(
                    status_code=400,
                    detail="Phase-one allocation CSV contains a faculty name not present in the current catalogue.",
                )
            rows.extend(
                {
                    "Roll Number": student_id,
                    "faculty_id": faculty_id,
                    "Assigned Faculty": faculty_name,
                    "Status": "Allocated",
                }
                for student_id in student_ids
            )
        return pd.DataFrame(
            rows,
            columns=["Roll Number", "faculty_id", "Assigned Faculty", "Status"],
        )

    if {"Faculty ID", "Student ID (Roll Number)"}.issubset(frame.columns):
        rows = []
        for _, row in frame.iterrows():
            student_id = str(row["Student ID (Roll Number)"]).strip()
            if not student_id:
                continue
            rows.append(
                {
                    "faculty_id": row["Faculty ID"],
                    "Roll Number": student_id,
                    "Assigned Faculty": row.get("Faculty", ""),
                    "Name": row.get("Student Name", ""),
                    "Allocation Round": row.get("Allocation Round", ""),
                    "Status": "Allocated",
                }
            )
        return pd.DataFrame(
            rows,
            columns=[
                "faculty_id",
                "Roll Number",
                "Assigned Faculty",
                "Name",
                "Allocation Round",
                "Status",
            ],
        )

    raise HTTPException(
        status_code=400,
        detail=(
            "Phase-one allocation CSV must contain Roll Number and faculty_id, "
            "or Faculty Name, Student 1 ID, and Student 2 ID."
        ),
    )


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for row in frame.to_dict(orient="records"):
        records.append(
            {
                key: (
                    ""
                    if pd.isna(value)
                    else value.item()
                    if hasattr(value, "item")
                    else value
                )
                for key, value in row.items()
            }
        )
    return records


def allocate_phase_one(
    contents: bytes,
    filename: str,
    faculty: list[dict[str, Any]],
    selected_subjects: list[str] | None = None,
) -> dict[str, Any]:
    students = _validate_students(_read_csv(contents, filename))
    allocations, pending, status, rounds = _allocate(students, faculty, selected_subjects=selected_subjects)
    return _result_payload(allocations, pending, status, len(students), rounds=rounds)


def allocate_phase_two(
    pending_contents: bytes,
    pending_filename: str,
    phase_one_contents: bytes,
    phase_one_filename: str,
    faculty: list[dict[str, Any]],
    selected_subjects: list[str] | None = None,
) -> dict[str, Any]:
    pending_students = _validate_students(_read_csv(pending_contents, pending_filename))
    prior_frame = _normalize_phase_one_allocations(
        _read_csv(phase_one_contents, phase_one_filename, allow_empty=True),
        faculty,
    )
    return _allocate_phase_two_frames(
        pending_students,
        prior_frame,
        faculty,
        selected_subjects,
    )


def allocate_phase_two_with_prior(
    pending_contents: bytes,
    pending_filename: str,
    prior_allocations: list[dict[str, Any]],
    faculty: list[dict[str, Any]],
    selected_subjects: list[str] | None = None,
) -> dict[str, Any]:
    pending_students = _validate_students(_read_csv(pending_contents, pending_filename))
    prior_frame = pd.DataFrame(
        [
            {
                "Roll Number": row["student_id"],
                "faculty_id": row["faculty_id"],
                "Assigned Faculty": row.get("faculty_name", ""),
                "Allocation Round": row["allocation_round"],
                "slot_number": row["slot_number"],
                "Status": "Allocated",
            }
            for row in prior_allocations
        ],
        columns=[
            "Roll Number",
            "faculty_id",
            "Assigned Faculty",
            "Allocation Round",
            "slot_number",
            "Status",
        ],
    )
    return _allocate_phase_two_frames(
        pending_students,
        prior_frame,
        faculty,
        selected_subjects,
    )


def _allocate_phase_two_frames(
    pending_students: pd.DataFrame,
    prior_frame: pd.DataFrame,
    faculty: list[dict[str, Any]],
    selected_subjects: list[str] | None,
) -> dict[str, Any]:
    phase_two, pending, status, rounds = _allocate(
        pending_students,
        faculty,
        prior_frame,
        selected_subjects,
    )
    prior_allocated = prior_frame.copy()
    prior_allocated = prior_allocated[pd.to_numeric(prior_allocated["faculty_id"], errors="coerce").notna()]
    prior_allocated["Status"] = "Allocated"
    newly_allocated = phase_two[phase_two["Status"] == "Allocated"]
    if prior_allocated.empty:
        final = newly_allocated
    elif newly_allocated.empty:
        final = prior_allocated
    else:
        final = pd.concat([prior_allocated, newly_allocated], ignore_index=True)
    pending_columns = [column for column in pending.columns if column != "Status"]
    return _result_payload(
        final,
        pending,
        status,
        len(final) + len(pending),
        pending_columns,
        rounds,
    )


def _result_payload(
    allocations: pd.DataFrame,
    pending: pd.DataFrame,
    status: list[dict[str, Any]],
    total_students: int,
    pending_columns: list[str] | None = None,
    rounds: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    final_allocations = allocations[allocations["Status"] == "Allocated"].copy() if "Status" in allocations else allocations.copy()
    pending_data = pending.copy()
    if "Status" in pending_data:
        pending_data = pending_data.drop(columns=["Status"])
    if pending_columns:
        pending_data = pending_data[pending_columns]
    available_faculty = [row for row in status if int(row["Remaining Slots"]) > 0]
    faculty_student_allocations = _faculty_student_rows(final_allocations, status)
    final_allocation_rows = _final_allocation_rows(final_allocations, status)
    round_results = rounds or []
    downloads = {
        "allocations": _csv_text(
            pd.DataFrame(final_allocation_rows, columns=FINAL_ALLOCATION_COLUMNS)
        ),
        "faculty_student_allocations": _csv_text(
            pd.DataFrame(faculty_student_allocations, columns=FACULTY_STUDENT_EXPORT_COLUMNS)
        ),
        "pending": _csv_text(pending_data),
        "faculty_status": _csv_text(pd.DataFrame(status), ["Faculty", "Assigned Count", "Remaining Slots"]),
        "available_faculty": _csv_text(
            pd.DataFrame(available_faculty),
            ["Faculty", "Assigned Count", "Remaining Slots"],
        ),
    }
    for round_result in round_results:
        round_number = int(round_result["round"])
        round_allocations = pd.DataFrame(round_result["allocations"])
        downloads[f"round_{round_number}"] = _allocation_csv(round_allocations)
    return {
        "metrics": {
            "total_students": total_students,
            "allocated": len(final_allocations),
            "pending": len(pending_data),
            "available_slots": sum(int(row["Remaining Slots"]) for row in status),
        },
        "allocations": _records(final_allocations),
        "faculty_student_allocations": faculty_student_allocations,
        "pending": _records(pending_data),
        "faculty_status": status,
        "available_faculty": available_faculty,
        "rounds": round_results,
        "downloads": downloads,
    }
