import unittest
from io import StringIO

import pandas as pd
from fastapi import HTTPException

from backend.app.allocation import allocate_phase_one, allocate_phase_two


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

    def test_ranking_prioritizes_gate_score_then_gate_marks(self):
        rows = [
            student("LOW-MARKS", 1000, 80, ["Faculty A"]),
            student("HIGH-MARKS", 1, 90, ["Faculty A"]),
            student("LOW-GATE", 700, 80, ["Faculty A"]),
            student("HIGH-GATE", 800, 80, ["Faculty A"]),
        ]
        rows[2]["Subject 1"] = 25
        result = allocate_phase_one(
            csv_bytes(rows),
            "students.csv",
            FACULTY,
        )

        all_students = result["allocations"] + result["pending"]
        rank_by_roll = {row["Roll Number"]: row["Rank"] for row in all_students}
        self.assertEqual(rank_by_roll["LOW-MARKS"], 1)
        self.assertEqual(rank_by_roll["HIGH-MARKS"], 4)
        self.assertLess(rank_by_roll["HIGH-GATE"], rank_by_roll["LOW-GATE"])

    def test_subjects_break_ties_in_subject_order(self):
        rows = [
            student("SUBJECT-2", 500, 80, ["Faculty A"]),
            student("SUBJECT-1", 500, 80, ["Faculty A"]),
            student("SUBJECT-3", 500, 80, ["Faculty A"]),
            student("SUBJECT-4", 500, 80, ["Faculty A"]),
        ]
        for row in rows:
            for subject in ("Subject 1", "Subject 2", "Subject 3", "Subject 4"):
                row[subject] = 0
        rows[0]["Subject 2"] = 25
        rows[1]["Subject 1"] = 1
        rows[2]["Subject 3"] = 1
        rows[3]["Subject 4"] = 25
        result = allocate_phase_one(csv_bytes(rows), "students.csv", FACULTY)

        self.assertEqual(
            [
                row["Roll Number"]
                for row in sorted(
                    result["allocations"] + result["pending"],
                    key=lambda student_row: student_row["Rank"],
                )
            ],
            ["SUBJECT-1", "SUBJECT-2", "SUBJECT-3", "SUBJECT-4"],
        )
        self.assertEqual(
            [
                row["Rank"]
                for row in sorted(
                    result["allocations"] + result["pending"],
                    key=lambda student_row: student_row["Rank"],
                )
            ],
            [1, 2, 3, 4],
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


if __name__ == "__main__":
    unittest.main()
