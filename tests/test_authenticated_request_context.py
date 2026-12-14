from __future__ import annotations

import unittest

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from studio_core.services.auth_principal import (
    AuthenticatedPrincipal,
    current_request_principal,
    get_current_principal,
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


if __name__ == "__main__":
    unittest.main()
