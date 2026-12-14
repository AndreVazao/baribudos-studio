from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from studio_core.api.main import _is_local_cors_origin, app as studio_app
from studio_core.api.routes import project_media, public_assets
from studio_core.core.config import APP_CONFIG, is_loopback_bind_host, resolve_storage_path
from studio_core.services.auth_principal import (
    AuthenticatedPrincipal,
    get_current_principal,
    require_api_auth,
)
from studio_core.services import project_route_auth


class ApiDefaultSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = FastAPI(dependencies=[Depends(require_api_auth)])
        self.app.include_router(project_media.router, prefix="/api")
        self.app.include_router(public_assets.router, prefix="/api")
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.app.dependency_overrides.clear()

    def test_unclassified_api_route_requires_authentication_by_default(self) -> None:
        response = self.client.get("/api/public/assets", params={"context": "studio"})
        self.assertEqual(response.status_code, 401)

    def test_private_project_media_requires_authentication(self) -> None:
        response = self.client.get(
            "/api/projects/project-1/media",
            params={"path": "outputs/story.mp4"},
        )
        self.assertEqual(response.status_code, 401)

    def test_authenticated_principal_can_read_owned_private_media(self) -> None:
        principal = AuthenticatedPrincipal(user_id="editor-1", name="Editor", role="editor")
        self.app.dependency_overrides[require_api_auth] = lambda: principal
        self.app.dependency_overrides[get_current_principal] = lambda: principal

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = root / "outputs" / "story.mp4"
            media.parent.mkdir(parents=True)
            media.write_bytes(b"authenticated-private-media")
            project = {
                "id": "project-1",
                "created_by": "editor-1",
                "outputs": {"video": {"pt-PT": {"file_path": "outputs/story.mp4"}}},
            }
            with patch.object(project_route_auth, "read_json", return_value=[project]), patch.object(
                project_media, "read_json", return_value=[project]
            ), patch.object(APP_CONFIG, "storage_root", root):
                response = self.client.get(
                    "/api/projects/project-1/media",
                    params={"path": "outputs/story.mp4"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"authenticated-private-media")
        self.assertEqual(response.headers["cache-control"], "private, no-store")

    def test_published_asset_file_is_served_by_the_real_application_router(self) -> None:
        client = TestClient(studio_app, base_url="http://localhost")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = root / "published" / "cover.png"
            media.parent.mkdir(parents=True)
            media.write_bytes(b"published-cover")
            published = {
                "asset_id": "asset-public-real-app",
                "status": "published",
                "storage_path": "published/cover.png",
            }
            with patch.object(public_assets, "get_asset_by_id", return_value=published), patch.object(
                APP_CONFIG, "storage_root", root
            ):
                response = client.get("/api/public/assets/asset-public-real-app/file")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content, b"published-cover")

                unpublished = {**published, "status": "approved"}
                with patch.object(public_assets, "get_asset_by_id", return_value=unpublished):
                    denied = client.get("/api/public/assets/asset-public-real-app/file")

        self.assertEqual(denied.status_code, 404)

    def test_docs_redoc_and_openapi_are_disabled(self) -> None:
        client = TestClient(studio_app, base_url="http://localhost")
        for path in ("/docs", "/redoc", "/openapi.json"):
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual(response.status_code, 404)

    def test_published_asset_file_is_the_only_anonymous_media_exception(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = root / "published" / "cover.png"
            media.parent.mkdir(parents=True)
            media.write_bytes(b"published-cover")
            published = {
                "asset_id": "asset-public-1",
                "status": "published",
                "storage_path": "published/cover.png",
            }
            with patch.object(public_assets, "get_asset_by_id", return_value=published), patch.object(
                APP_CONFIG, "storage_root", root
            ):
                response = self.client.get("/api/public/assets/asset-public-1/file")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"published-cover")

    def test_storage_path_rejects_escape_and_any_symlink_component(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            outside = Path(directory) / "outside"
            root.mkdir()
            outside.mkdir()
            (outside / "secret.bin").write_bytes(b"outside-secret")
            link = root / "linked"
            try:
                link.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation is unavailable on this runner")

            with patch.object(APP_CONFIG, "storage_root", root):
                with self.assertRaisesRegex(ValueError, "storage_path_outside_root"):
                    resolve_storage_path("../outside/secret.bin")
                with self.assertRaisesRegex(ValueError, "storage_path_symlink_not_allowed"):
                    resolve_storage_path("linked/secret.bin")
                with self.assertRaisesRegex(ValueError, "storage_path_must_be_relative"):
                    resolve_storage_path("/etc/passwd")

    def test_cors_preflight_rejects_non_local_origin(self) -> None:
        response = TestClient(studio_app, base_url="http://localhost").options(
            "/api/projects",
            headers={
                "Origin": "https://attacker.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("access-control-allow-origin", response.headers)

    def test_main_app_authenticates_api_by_default_and_keeps_health_public(self) -> None:
        client = TestClient(studio_app, base_url="http://localhost")
        health = client.get("/api/health")
        protected = client.get(
            "/api/projects/project-1/media",
            params={"path": "outputs/story.mp4"},
        )
        self.assertEqual(health.status_code, 200)
        self.assertEqual(protected.status_code, 401)

    def test_main_app_rejects_non_local_host_header(self) -> None:
        response = TestClient(studio_app, base_url="http://localhost").get(
            "/api/health",
            headers={"Host": "attacker.example"},
        )
        self.assertEqual(response.status_code, 403)

    def test_cors_policy_accepts_only_explicit_loopback_origins(self) -> None:
        for origin in (
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "https://[::1]:8787",
            "tauri://localhost",
            "capacitor://localhost",
        ):
            with self.subTest(origin=origin):
                self.assertTrue(_is_local_cors_origin(origin))
        for origin in (
            "*",
            "https://attacker.example",
            "http://192.168.1.20:5173",
            "http://localhost.evil.example",
            "https://user@localhost",
            "http://localhost/path",
            "null",
        ):
            with self.subTest(origin=origin):
                self.assertFalse(_is_local_cors_origin(origin))

    def test_supported_backend_launchers_enforce_loopback_bind(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        deploy_launcher = (project_root / "deploy" / "start-backend.py").read_text(encoding="utf-8")
        script_launcher = (project_root / "scripts" / "run_backend.py").read_text(encoding="utf-8")
        dev_launcher = (project_root / "scripts" / "dev_up.py").read_text(encoding="utf-8")
        package_scripts = (project_root / "package.json").read_text(encoding="utf-8")
        deploy_env = (project_root / "deploy" / ".env.example").read_text(encoding="utf-8")
        vite_config = (project_root / "client" / "mobile-app" / "vite.config.js").read_text(encoding="utf-8")
        for source in (deploy_launcher, script_launcher):
            self.assertIn('is_loopback_bind_host(host)', source)
            self.assertIn('"127.0.0.1"', source)
            self.assertNotIn('"0.0.0.0"', source)
        for source in (dev_launcher, package_scripts, deploy_env, vite_config):
            self.assertIn("127.0.0.1", source)
            self.assertNotIn("0.0.0.0", source)

    def test_server_bind_host_is_loopback_only(self) -> None:
        self.assertTrue(is_loopback_bind_host("127.0.0.1"))
        self.assertTrue(is_loopback_bind_host("::1"))
        self.assertTrue(is_loopback_bind_host("localhost"))
        self.assertFalse(is_loopback_bind_host("0.0.0.0"))
        self.assertFalse(is_loopback_bind_host("192.168.1.20"))
        self.assertFalse(is_loopback_bind_host("example.com"))


if __name__ == "__main__":
    unittest.main()
