from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio_core.services.auth_principal import AuthenticatedPrincipal, require_api_auth
from studio_core.services.operation_authorization import require_operation_authorization


class FineGrainedAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI(dependencies=[__import__("fastapi").Depends(require_operation_authorization)])
        self.app.dependency_overrides[require_api_auth] = lambda: AuthenticatedPrincipal(
            user_id="editor-1", name="Family Editor", role="editor"
        )

        @self.app.get("/api/story-source/{project_id}", tags=["story-source"])
        def read_story(project_id: str):
            return {"project_id": project_id}

        @self.app.post("/api/story-source/{project_id}", tags=["story-source"])
        def write_story(project_id: str):
            return {"project_id": project_id}

        @self.app.post("/api/production-pipeline/run/{project_id}", tags=["production-pipeline"])
        def run_production(project_id: str):
            return {"project_id": project_id}

        @self.app.post("/api/website-publisher/publish/{project_id}", tags=["website-publisher"])
        def publish(project_id: str):
            return {"project_id": project_id}

        @self.app.get("/api/unknown", tags=["unclassified"])
        def unknown():
            return {"ok": True}

        self.client = TestClient(self.app)

    def tearDown(self):
        self.app.dependency_overrides.clear()

    def test_owner_project_read_is_allowed_and_foreign_project_is_denied(self):
        with patch("studio_core.services.project_route_auth.read_json", return_value=[
            {"id": "owned", "created_by": "editor-1"}
        ]):
            self.assertEqual(self.client.get("/api/story-source/owned").status_code, 200)
        with patch("studio_core.services.project_route_auth.read_json", return_value=[
            {"id": "foreign", "created_by": "another-user"}
        ]):
            self.assertEqual(self.client.get("/api/story-source/foreign").status_code, 403)

    def test_write_and_production_require_server_verified_project_ownership(self):
        for method, path in (
            ("POST", "/api/story-source/foreign"),
            ("POST", "/api/production-pipeline/run/foreign"),
        ):
            with patch("studio_core.services.project_route_auth.read_json", return_value=[
                {"id": "foreign", "created_by": "another-user"}
            ]):
                self.assertEqual(self.client.request(method, path).status_code, 403)

    def test_client_supplied_owner_role_never_grants_access(self):
        with patch("studio_core.services.project_route_auth.read_json", return_value=[
            {"id": "foreign", "created_by": "another-user"}
        ]):
            response = self.client.post("/api/story-source/foreign?user_role=owner&user_id=another-user")
        self.assertEqual(response.status_code, 403)

    def test_editor_cannot_publish_externally_even_on_owned_project(self):
        with patch("studio_core.services.project_route_auth.read_json", return_value=[
            {"id": "owned", "created_by": "editor-1"}
        ]):
            self.assertEqual(self.client.post("/api/website-publisher/publish/owned").status_code, 403)

    def test_unknown_operation_fails_closed(self):
        self.assertEqual(self.client.get("/api/unknown").status_code, 403)


if __name__ == "__main__":
    unittest.main()
