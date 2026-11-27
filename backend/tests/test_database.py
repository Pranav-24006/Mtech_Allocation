import importlib
import os
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import Mock, patch


class FacultyCatalogueTests(TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://test:test@localhost/test")
        cls.database = importlib.import_module("backend.app.database")

    def test_startup_sync_renames_existing_rows_seeds_roster_and_removes_stale_rows(self):
        connection = Mock()

        @contextmanager
        def begin():
            yield connection

        db_engine = Mock()
        db_engine.begin.side_effect = begin

        self.database.initialize_faculty_table(db_engine)

        self.assertEqual(len(self.database.FACULTY_SEED), 41)
        self.assertEqual(len(set(self.database.FACULTY_SEED)), 41)
        self.assertEqual(
            connection.execute.call_count,
            4 + len(self.database.FACULTY_RENAMES) + len(self.database.FACULTY_SEED) + 1,
        )

        self.assertIn("CREATE TABLE IF NOT EXISTS allocation_runs", str(connection.execute.call_args_list[2].args[0]))
        allocations_schema = str(connection.execute.call_args_list[3].args[0])
        self.assertIn("CREATE TABLE IF NOT EXISTS faculty_allocations", allocations_schema)
        self.assertIn("student_id VARCHAR(255)", allocations_schema)
        self.assertNotIn("email", allocations_schema.lower())

        rename_calls = connection.execute.call_args_list[
            4:4 + len(self.database.FACULTY_RENAMES)
        ]
        renamed_pairs = [
            (call.args[1]["previous_name"], call.args[1]["official_name"])
            for call in rename_calls
        ]
        self.assertEqual(renamed_pairs, list(self.database.FACULTY_RENAMES.items()))

        deactivate_statement, deactivate_params = connection.execute.call_args_list[-1].args
        self.assertIn("UPDATE faculty SET is_active = FALSE", str(deactivate_statement))
        self.assertEqual(deactivate_params["faculty_names"], self.database.FACULTY_SEED)

    def test_reset_restores_the_initial_capacity_for_every_faculty(self):
        connection = Mock()

        @contextmanager
        def begin():
            yield connection

        db_engine = Mock()
        db_engine.begin.side_effect = begin
        with patch.object(self.database, "fetch_faculty", return_value=[]) as fetch_faculty:
            result = self.database.reset_faculty_capacities(db_engine)

        self.assertEqual(result, [])
        self.assertEqual(connection.execute.call_count, 1)
        statement, parameters = connection.execute.call_args.args
        self.assertIn("UPDATE faculty SET max_capacity", str(statement))
        self.assertIn("WHERE is_active = TRUE", str(statement))
        self.assertEqual(parameters["capacity"], self.database.DEFAULT_FACULTY_CAPACITY)
        fetch_faculty.assert_called_once_with(db_engine)

    def test_create_run_persists_only_assigned_roll_numbers(self):
        connection = Mock()

        @contextmanager
        def begin():
            yield connection

        run_result = Mock()
        run_result.scalar_one.return_value = 17
        connection.execute.side_effect = [run_result, None]
        db_engine = Mock()
        db_engine.begin.side_effect = begin

        run_id = self.database.create_allocation_run(
            [
                {
                    "Roll Number": "ROLL-1",
                    "Name": "Student One",
                    "Email": "one@example.test",
                    "faculty_id": 2,
                    "Allocation Round": 1,
                    "Rank": 1,
                }
            ],
            db_engine,
        )

        self.assertEqual(run_id, 17)
        insert_statement, stored_rows = connection.execute.call_args_list[1].args
        self.assertIn("student_id", str(insert_statement))
        self.assertEqual(
            stored_rows,
            [
                {
                    "faculty_id": 2,
                    "student_id": "ROLL-1",
                    "allocation_round": 1,
                    "slot_number": 1,
                    "allocation_run_id": 17,
                }
            ],
        )
        self.assertNotIn("Email", stored_rows[0])
        self.assertNotIn("Name", stored_rows[0])

    def test_append_allocations_uses_the_next_faculty_slot(self):
        connection = Mock()

        @contextmanager
        def begin():
            yield connection

        run_result = Mock()
        run_result.scalar_one_or_none.return_value = 17
        slots_result = Mock()
        slots_result.mappings.return_value = [{"faculty_id": 2, "last_slot": 1}]
        connection.execute.side_effect = [run_result, slots_result, None]
        db_engine = Mock()
        db_engine.begin.side_effect = begin

        self.database.append_allocation_assignments(
            17,
            [
                {
                    "Roll Number": "ROLL-2",
                    "faculty_id": 2,
                    "Allocation Round": 2,
                    "Rank": 3,
                }
            ],
            db_engine,
        )

        _, stored_rows = connection.execute.call_args_list[2].args
        self.assertEqual(stored_rows[0]["slot_number"], 2)
        self.assertEqual(stored_rows[0]["student_id"], "ROLL-2")
