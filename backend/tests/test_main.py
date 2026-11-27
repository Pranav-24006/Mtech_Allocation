import os
import importlib
import unittest
from unittest.mock import patch

from fastapi import HTTPException

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://test:test@localhost/test")

main = importlib.import_module("backend.app.main")


class AdminAuthenticationTests(unittest.TestCase):
    def test_requires_matching_bearer_token(self):
        with patch.dict(os.environ, {"ADMIN_API_TOKEN": "test-token"}):
            self.assertIsNone(main._require_admin("Bearer test-token"))
            with self.assertRaises(HTTPException) as error:
                main._require_admin("Bearer incorrect")
        self.assertEqual(error.exception.status_code, 401)

    def test_fails_closed_when_admin_token_is_not_configured(self):
        with patch.dict(os.environ, {"ADMIN_API_TOKEN": ""}):
            with self.assertRaises(HTTPException) as error:
                main._require_admin("Bearer any-token")
        self.assertEqual(error.exception.status_code, 503)

    def test_persistent_allocation_routes_require_authorization_header(self):
        protected_routes = (
            ("/api/allocate", "post"),
            ("/api/allocate/phase-two", "post"),
            ("/api/faculty/reset-capacity", "post"),
            ("/api/allocation-runs", "get"),
            ("/api/allocation-runs/{allocation_run_id}", "get"),
        )
        for path, method in protected_routes:
            with self.subTest(path=path):
                route = next(
                    route
                    for route in main.app.routes
                    if route.path == path and method.upper() in route.methods
                )
                self.assertTrue(
                    any(dependency.call is main._require_admin for dependency in route.dependant.dependencies)
                )


if __name__ == "__main__":
    unittest.main()
