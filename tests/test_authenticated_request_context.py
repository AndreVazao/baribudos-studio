from __future__ import annotations

import unittest

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from studio_core.services.operation_authorization import require_operation_authorization
from studio_core.services.local_engine_security import require_authenticated_engine_request

from studio_core.services.auth_principal import (
    AuthenticatedPrincipal,
    current_request_principal,
    get_current_principal,
    require_api_auth,
    require_roles,
)


class AuthenticatedRequestContextTests(unittest.TestCase):
    def test_async_role_dependency_propagates_principal_to_service_context(self):
        app = FastAPI()
        principal = AuthenticatedPrincipal(user_id="owner-ctx", name="Owner", role="owner")
        app.dependency_overrides[get_current_principal] = lambda: principal

        @app.get("/context")
        async def context_route(_: AuthenticatedPrincipal = Depends(require_roles("owner"))):
            current = current_request_principal()
            return {"user_id": current.user_id if current else None}

        with TestClient(app) as client:
            response = client.get("/context")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"user_id": "owner-ctx"})

    def test_role_denial_does_not_authorize_engine_service_context(self):
        app = FastAPI()
        principal = AuthenticatedPrincipal(user_id="viewer-ctx", name="Viewer", role="viewer")
        app.dependency_overrides[get_current_principal] = lambda: principal

        @app.get("/context")
        async def context_route(_: AuthenticatedPrincipal = Depends(require_roles("owner"))):
            current = current_request_principal()
            return {"user_id": current.user_id if current else None}

        with TestClient(app) as client:
            response = client.get("/context")
        self.assertEqual(response.status_code, 403)

    def test_global_operation_matrix_binds_engine_authorization_context(self):
        app = FastAPI(dependencies=[Depends(require_operation_authorization)])
        principal = AuthenticatedPrincipal(user_id="owner-matrix", name="Owner", role="owner")
        app.dependency_overrides[require_api_auth] = lambda: principal

        @app.post("/api/local-engine-manager/start", tags=["local-engine-manager"])
        async def engine_route():
            require_authenticated_engine_request()
            return {"authorization": current_request_authorization()}

        with TestClient(app) as client:
            response = client.post("/api/local-engine-manager/start")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["authorization"],
            ["local-engine-manager", "administration", "/api/local-engine-manager/start"],
        )


if __name__ == "__main__":
    unittest.main()
