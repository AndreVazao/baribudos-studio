from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from studio_core.services.auth_principal import AuthenticatedPrincipal, require_api_auth
from studio_core.services.operation_authorization import FAMILY_TAGS, OWNER_ONLY_TAGS, PROJECT_TAGS, PUBLIC_TAGS, require_operation_authorization


class FineGrainedAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI(dependencies=[Depends(require_operation_authorization)])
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

        @self.app.get("/api/settings", tags=["settings"])
        def settings():
            return {"ok": True}

        @self.app.get("/api/users/me", tags=["users"])
        def current_user():
            return {"ok": True}

        @self.app.post("/api/users/logout", tags=["users"])
        def logout():
            return {"ok": True}

        @self.app.get("/api/users", tags=["users"])
        def users_list():
            return {"users": []}

        @self.app.get("/api/saga-loader", tags=["saga-loader"])
        def saga_loader_list():
            return {"sagas": []}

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

    def test_readiness_route_is_not_misclassified_as_publication_action(self):
        from studio_core.services.operation_authorization import classify_operation
        self.assertEqual(classify_operation("GET", "/api/publish-readiness/project-1", "publish-readiness"), "read")

    def test_editor_cannot_publish_externally_even_on_owned_project(self):
        with patch("studio_core.services.project_route_auth.read_json", return_value=[
            {"id": "owned", "created_by": "editor-1"}
        ]):
            self.assertEqual(self.client.post("/api/website-publisher/publish/owned").status_code, 403)

    def test_owner_andre_can_read_other_projects_and_administer_studio(self):
        self.app.dependency_overrides[require_api_auth] = lambda: AuthenticatedPrincipal(
            user_id="andre-owner", name="André", role="owner"
        )
        with patch("studio_core.services.project_route_auth.read_json", return_value=[
            {"id": "family-project", "created_by": "family-member"}
        ]):
            self.assertEqual(self.client.get("/api/story-source/family-project").status_code, 200)
        self.assertEqual(self.client.get("/api/settings").status_code, 200)

    def test_editor_can_read_own_session_and_logout_but_not_administer_users(self):
        self.assertEqual(self.client.get("/api/users/me").status_code, 200)
        self.assertEqual(self.client.post("/api/users/logout").status_code, 200)
        self.assertEqual(self.client.get("/api/users").status_code, 403)

    def test_editor_cannot_access_global_owner_only_surfaces(self):
        self.assertEqual(self.client.get("/api/settings").status_code, 403)
        self.assertEqual(self.client.get("/api/saga-loader").status_code, 403)

    def test_unknown_operation_fails_closed(self):
        self.assertEqual(self.client.get("/api/unknown").status_code, 403)


class LiveRoutePolicyCoverageTests(unittest.TestCase):
    def test_every_registered_api_route_has_exactly_one_explicit_policy_tag(self):
        from studio_core.api.main import app

        self.assertFalse(OWNER_ONLY_TAGS & FAMILY_TAGS)
        self.assertFalse(OWNER_ONLY_TAGS & PROJECT_TAGS)
        self.assertFalse(FAMILY_TAGS & PROJECT_TAGS)
        known = OWNER_ONLY_TAGS | PROJECT_TAGS | FAMILY_TAGS | PUBLIC_TAGS | {"public-assets"}
        for route in app.routes:
            if not isinstance(route, APIRoute) or not route.path.startswith("/api/"):
                continue
            if route.path == "/api/health" and not route.tags:
                continue
            self.assertEqual(len(route.tags), 1, f"{route.path}: expected exactly one policy tag")
            self.assertIn(route.tags[0], known, f"{route.path}: unclassified tag {route.tags[0]}")


if __name__ == "__main__":
    unittest.main()
