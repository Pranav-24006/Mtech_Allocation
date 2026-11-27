import unittest
from io import StringIO

import pandas as pd
from fastapi import HTTPException

from backend.app.allocation import (
    allocate_phase_one,
    allocate_phase_two,
    allocate_phase_two_with_prior,
)


FACULTY = [
    {"faculty_id": 1, "name": "Faculty A", "specialization": "Not specified", "max_capacity": 2},
    {"faculty_id": 2, "name": "Faculty B", "specialization": "Not specified", "max_capacity": 2},
]
CSV_COLUMNS = [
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


def student(roll, gate_score, gate_marks, choices, name=None):
    return {
        "Email": f"{roll.lower()}@example.test",
        "Roll Number": roll,
        "Name": name or roll,
        "GATE Score": gate_score,
        "GATE Marks": gate_marks,
        "Subject 1": 10,
        "Subject 2": 10,
        "Subject 3": 10,
        "Subject 4": 10,
        **{f"Choice {index + 1}": choices[index] if index < len(choices) else "" for index in range(4)},
    }


def csv_bytes(rows):
    output = StringIO()
    pd.DataFrame(rows, columns=CSV_COLUMNS).to_csv(output, index=False)
    return output.getvalue().encode("utf-8")


class AllocationTests(unittest.TestCase):
    def test_rounds_finish_choice_one_before_filling_choice_two_by_rank(self):
        rows = [
            student("S1", 900, 90, ["Faculty A"]),
            student("S2", 800, 90, ["Faculty A"]),
            student("S3", 700, 90, ["Faculty A", "Faculty B"]),
            student("S4", 600, 90, ["Faculty A", "Faculty B"]),
            student("S5", 500, 90, ["Unknown Faculty"]),
        ]

        result = allocate_phase_one(
            csv_bytes(rows),
            "students.csv",
            FACULTY,
        )

        assigned = {row["Roll Number"]: row["Assigned Faculty"] for row in result["allocations"]}
        self.assertEqual(assigned, {"S1": "Faculty A", "S2": "Faculty A", "S3": "Faculty B", "S4": "Faculty B"})
        self.assertEqual([row["Roll Number"] for row in result["pending"]], ["S5"])
        self.assertEqual(
            [[row["Roll Number"] for row in allocation_round["allocations"]] for allocation_round in result["rounds"]],
            [["S1", "S2"], ["S3", "S4"], [], []],
        )
        self.assertEqual([allocation_round["metrics"]["pending"] for allocation_round in result["rounds"]], [3, 1, 1, 1])
        self.assertEqual(result["faculty_status"][0]["Remaining Slots"], 0)
        self.assertEqual(result["faculty_status"][1]["Remaining Slots"], 0)
        self.assertEqual(result["available_faculty"], [])
        final_sheet = pd.read_csv(
            StringIO(result["downloads"]["allocations"]),
            dtype=str,
            keep_default_na=False,
        )
        self.assertEqual(list(final_sheet.columns), ["Faculty Name", "Student 1 ID", "Student 2 ID"])
        self.assertEqual(
            final_sheet.set_index("Faculty Name").loc["Faculty A"].tolist(),
            ["S1", "S2"],
        )
        self.assertEqual(
            final_sheet.set_index("Faculty Name").loc["Faculty B"].tolist(),
            ["S3", "S4"],
        )
        self.assertIn("Faculty ID,Faculty,Student ID (Roll Number)", result["downloads"]["faculty_student_allocations"])
        self.assertIn("Faculty,Assigned Count,Remaining Slots", result["downloads"]["available_faculty"])
        self.assertIn("Rank,Roll Number,Name", result["downloads"]["round_3"])

    def test_faculty_student_sheet_lists_ids_and_empty_faculty_rows(self):
        result = allocate_phase_one(
            csv_bytes([student("STUDENT-1", 800, 90, ["Faculty A"], "Student One")]),
            "students.csv",
            FACULTY,
        )
        sheet = pd.read_csv(
            StringIO(result["downloads"]["faculty_student_allocations"]),
            dtype=str,
            keep_default_na=False,
        )

        self.assertEqual(len(sheet), len(FACULTY))
        assigned = sheet[sheet["Faculty"] == "Faculty A"].iloc[0]
        unassigned = sheet[sheet["Faculty"] == "Faculty B"].iloc[0]
        self.assertEqual(assigned["Faculty ID"], "1")
        self.assertEqual(assigned["Student ID (Roll Number)"], "STUDENT-1")
        self.assertEqual(assigned["Student Name"], "Student One")
        self.assertEqual(assigned["Allocation Round"], "1")
        self.assertEqual(unassigned["Faculty ID"], "2")
        self.assertEqual(unassigned["Student ID (Roll Number)"], "")
        final_sheet = pd.read_csv(
            StringIO(result["downloads"]["allocations"]),
            dtype=str,
            keep_default_na=False,
        )
        self.assertEqual(
            list(final_sheet.columns),
            ["Faculty Name", "Student 1 ID", "Student 2 ID"],
        )
        self.assertEqual(final_sheet.iloc[0].tolist(), ["Faculty A", "STUDENT-1", ""])
        self.assertEqual(final_sheet.iloc[1].tolist(), ["Faculty B", "", ""])

    def test_ranking_uses_cumulative_score_not_component_priority(self):
        rows = [
            student("HIGH-GATE", 900, 10, ["Faculty A"]),
            student("HIGH-TOTAL", 800, 100, ["Faculty A"]),
        ]
        rows[0]["Subject 1"] = 0
        rows[1]["Subject 1"] = 0
        rows[0]["Subject 2"] = 25
        rows[1]["Subject 1"] = 25
        result = allocate_phase_one(
            csv_bytes(rows),
            "students.csv",
            FACULTY,
            selected_subjects=["Subject 1"],
        )

        all_students = result["allocations"] + result["pending"]
        by_roll = {row["Roll Number"]: row for row in all_students}
        self.assertEqual(by_roll["HIGH-TOTAL"]["Total Merit Score"], 925)
        self.assertEqual(by_roll["HIGH-GATE"]["Total Merit Score"], 910)
        self.assertEqual(by_roll["HIGH-TOTAL"]["Rank"], 1)
        self.assertEqual(by_roll["HIGH-GATE"]["Rank"], 2)

    def test_subject_checkboxes_control_which_marks_are_summed(self):
        rows = [
            student("SUBJECT-1", 100, 50, ["Faculty A"]),
            student("SUBJECT-2", 120, 50, ["Faculty A"]),
        ]
        for row in rows:
            row["Subject 1"] = 0
            row["Subject 2"] = 0
        rows[0]["Subject 1"] = 25
        rows[1]["Subject 2"] = 25
        subject_one_result = allocate_phase_one(
            csv_bytes(rows),
            "students.csv",
            FACULTY,
            selected_subjects=["Subject 1"],
        )
        subject_two_result = allocate_phase_one(
            csv_bytes(rows),
            "students.csv",
            FACULTY,
            selected_subjects=["Subject 2"],
        )

        subject_one_rows = subject_one_result["allocations"] + subject_one_result["pending"]
        subject_two_rows = subject_two_result["allocations"] + subject_two_result["pending"]
        self.assertEqual(
            {row["Roll Number"]: row["Rank"] for row in subject_one_rows},
            {"SUBJECT-1": 1, "SUBJECT-2": 2},
        )
        self.assertEqual(
            {row["Roll Number"]: row["Rank"] for row in subject_two_rows},
            {"SUBJECT-1": 2, "SUBJECT-2": 1},
        )

    def test_merit_scoring_requires_valid_subject_selection(self):
        contents = csv_bytes([student("STUDENT", 800, 80, ["Faculty A"])])
        for selected_subjects in ([], ["Subject 5"]):
            with self.subTest(selected_subjects=selected_subjects):
                with self.assertRaises(HTTPException):
                    allocate_phase_one(
                        contents,
                        "students.csv",
                        FACULTY,
                        selected_subjects=selected_subjects,
                    )

    def test_exact_ranking_ties_preserve_csv_order(self):
        rows = [
            student("FIRST", 800, 80, ["Faculty A"]),
            student("SECOND", 800, 80, ["Faculty A"]),
        ]
        result = allocate_phase_one(
            csv_bytes(rows),
            "students.csv",
            [{**FACULTY[0], "max_capacity": 1}],
        )

        self.assertEqual(result["allocations"][0]["Roll Number"], "FIRST")
        pending = result["pending"][0]
        self.assertEqual(result["allocations"][0]["Rank"], 1)
        self.assertEqual(pending["Rank"], 1)

    def test_phase_two_subtracts_phase_one_capacity_and_merges_allocations(self):
        phase_one = allocate_phase_one(
            csv_bytes([
                student("FIRST-A", 900, 80, ["Faculty A"]),
                student("FIRST-B", 850, 80, ["Faculty A"]),
                student("FIRST-C", 800, 80, ["Faculty B"]),
            ]),
            "students.csv",
            FACULTY,
        )
        phase_one_bytes = phase_one["downloads"]["allocations"].encode("utf-8")
        phase_two = allocate_phase_two(
            csv_bytes([
                student("NEXT", 800, 80, ["Faculty A", "Faculty B"]),
                student("LAST", 700, 80, ["Faculty A"]),
            ]),
            "pending.csv",
            phase_one_bytes,
            "phase-one.csv",
            FACULTY,
        )

        self.assertEqual(phase_two["metrics"]["allocated"], 4)
        self.assertEqual(phase_two["metrics"]["pending"], 1)
        self.assertEqual(
            {row["Roll Number"] for row in phase_two["allocations"]},
            {"FIRST-A", "FIRST-B", "FIRST-C", "NEXT"},
        )
        self.assertEqual(phase_two["faculty_status"][0]["Assigned Count"], 2)
        self.assertEqual(phase_two["faculty_status"][1]["Assigned Count"], 2)
        faculty_student_rows = phase_two["faculty_student_allocations"]
        self.assertEqual(
            {row["Student ID (Roll Number)"] for row in faculty_student_rows if row["Student ID (Roll Number)"]},
            {"FIRST-A", "FIRST-B", "FIRST-C", "NEXT"},
        )

    def test_duplicate_roll_numbers_are_rejected(self):
        rows = [student("DUP", 800, 80, ["Faculty A"]), student("DUP", 700, 70, ["Faculty B"])]
        with self.assertRaises(HTTPException):
            allocate_phase_one(csv_bytes(rows), "students.csv", FACULTY)

    def test_phase_two_accepts_a_header_only_phase_one_allocation_csv(self):
        first_run = allocate_phase_one(
            csv_bytes([student("WAITING", 800, 80, ["Unlisted Faculty"])]),
            "students.csv",
            FACULTY,
        )
        result = allocate_phase_two(
            csv_bytes([student("WAITING", 800, 80, ["Faculty A"])]),
            "pending.csv",
            first_run["downloads"]["allocations"].encode("utf-8"),
            "empty-phase-one.csv",
            FACULTY,
        )

        self.assertEqual(result["metrics"]["allocated"], 1)
        self.assertEqual(result["allocations"][0]["Roll Number"], "WAITING")

    def test_phase_two_still_accepts_legacy_detailed_allocation_csv(self):
        phase_one = pd.DataFrame([{"Roll Number": "PREVIOUS", "faculty_id": 1}])
        phase_two = allocate_phase_two(
            csv_bytes([student("NEXT", 700, 70, ["Faculty A"])]),
            "pending.csv",
            phase_one.to_csv(index=False).encode("utf-8"),
            "legacy-phase-one.csv",
            FACULTY,
        )

        self.assertEqual(phase_two["metrics"]["allocated"], 2)
        self.assertEqual(phase_two["faculty_status"][0]["Assigned Count"], 2)

    def test_phase_two_can_continue_from_saved_allocation_records(self):
        phase_two = allocate_phase_two_with_prior(
            csv_bytes([student("NEXT", 700, 70, ["Faculty A"])]),
            "pending.csv",
            [
                {
                    "student_id": "PREVIOUS",
                    "faculty_id": 1,
                    "faculty_name": "Faculty A",
                    "allocation_round": 1,
                    "slot_number": 1,
                }
            ],
            FACULTY,
        )

        self.assertEqual(phase_two["metrics"]["allocated"], 2)
        self.assertEqual(phase_two["faculty_status"][0]["Assigned Count"], 2)
        final_sheet = pd.read_csv(
            StringIO(phase_two["downloads"]["allocations"]),
            dtype=str,
            keep_default_na=False,
        )
        self.assertEqual(
            final_sheet.set_index("Faculty Name").loc["Faculty A"].tolist(),
            ["PREVIOUS", "NEXT"],
        )

    def test_phase_two_ignores_blank_rows_in_legacy_faculty_sheet(self):
        phase_one = pd.DataFrame(
            [
                {"Faculty ID": 1, "Faculty": "Faculty A", "Student ID (Roll Number)": "PREVIOUS", "Student Name": "Prior Student"},
                {"Faculty ID": 2, "Faculty": "Faculty B", "Student ID (Roll Number)": "", "Student Name": ""},
            ]
        )
        phase_two = allocate_phase_two(
            csv_bytes([student("NEXT", 700, 70, ["Faculty A"])]),
            "pending.csv",
            phase_one.to_csv(index=False).encode("utf-8"),
            "legacy-faculty-sheet.csv",
            FACULTY,
        )

        self.assertEqual(phase_two["metrics"]["allocated"], 2)
        self.assertEqual(phase_two["faculty_status"][0]["Assigned Count"], 2)
        self.assertEqual(phase_two["faculty_status"][1]["Assigned Count"], 0)


if __name__ == "__main__":
    unittest.main()
