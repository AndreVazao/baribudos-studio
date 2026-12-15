from __future__ import annotations

import base64
import os
import shlex
import socket
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio_core.api import main as studio_api
from studio_core.core.config import APP_CONFIG
from studio_core.services import local_engine_manager_service as manager
from studio_core.services.auth_principal import AuthenticatedPrincipal, get_current_principal, require_api_auth
from studio_core.services.operation_authorization import require_operation_authorization


class EngineRestartLifecycleTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "The integration fixture uses a POSIX executable wrapper.")
    def test_authorized_engine_is_stopped_on_studio_restart_and_fresh_session_is_required(self):
        import psutil

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            storage = root / "storage"
            engine_root = storage / "local_ai" / "automatic1111"
            python_dir = engine_root / "venv" / "bin"
            python_dir.mkdir(parents=True)
            executable = python_dir / "python"
            executable.write_text(
                "#!/bin/sh\nexec " + shlex.quote(os.sys.executable) + " \"$@\"\n",
                encoding="utf-8",
            )
            executable.chmod(0o700)

            entrypoint = engine_root / "launch.py"
            entrypoint.write_text(textwrap.dedent("""
                import argparse
                import base64
                from http.server import BaseHTTPRequestHandler, HTTPServer

                parser = argparse.ArgumentParser()
                parser.add_argument("--api", action="store_true")
                parser.add_argument("--listen")
                parser.add_argument("--port", type=int)
                parser.add_argument("--api-auth")
                args = parser.parse_args()
                expected = "Basic " + base64.b64encode(args.api_auth.encode()).decode()

                class Handler(BaseHTTPRequestHandler):
                    def do_GET(self):
                        if self.path != "/sdapi/v1/progress":
                            self.send_response(404)
                        elif self.headers.get("Authorization") != expected:
                            self.send_response(401)
                        else:
                            self.send_response(200)
                        self.send_header("Content-Length", "0")
                        self.end_headers()

                    def log_message(self, *_args):
                        pass

                HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
            """), encoding="utf-8")

            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                engine_port = listener.getsockname()[1]

            status = {
                "paths": {
                    "root": str(storage / "local_ai"),
                    "automatic1111_root": str(engine_root),
                }
            }
            ledger: dict = {}
            original_overrides = dict(studio_api.app.dependency_overrides)
            principal = AuthenticatedPrincipal(user_id="owner-restart-test", name="Owner", role="owner")
            original_spawn = manager.spawn_fixed_process
            original_token_map = dict(manager._ENGINE_TOKENS)

            def load_ledger():
                return dict(ledger)

            def save_ledger(value):
                ledger.clear()
                ledger.update(value)

            def spawn_on_test_port(argv, *, cwd, env_overrides=None):
                args = list(argv)
                port_index = args.index("--port") + 1
                args[port_index] = str(engine_port)
                return original_spawn(args, cwd=cwd, env_overrides=env_overrides)

            def authorize_owner():
                studio_api.app.dependency_overrides[require_api_auth] = lambda: principal
                studio_api.app.dependency_overrides[require_operation_authorization] = lambda: None
                studio_api.app.dependency_overrides[get_current_principal] = lambda: principal

            manager._ENGINE_TOKENS.clear()
            try:
                with patch.object(APP_CONFIG, "storage_root", storage), patch.object(
                    manager, "_load_local_ai_status", return_value=status
                ), patch.object(manager, "_load_engine_state", side_effect=load_ledger), patch.object(
                    manager, "_save_engine_state", side_effect=save_ledger
                ), patch.object(manager, "_provider_runtime_url", side_effect=lambda _provider, _status: f"http://127.0.0.1:{engine_port}"), patch.object(
                    manager, "spawn_fixed_process", side_effect=spawn_on_test_port
                ), patch.object(studio_api, "bootstrap_system"), patch.object(
                    studio_api, "initialize_memory_core"
                ), patch("studio_core.services.production_pipeline_service.reconcile_incomplete_production_transactions"):
                    # First Studio lifetime: authenticated API starts a real child process.
                    authorize_owner()
                    with TestClient(studio_api.app, base_url="http://127.0.0.1") as first_client:
                        first = first_client.post(
                            "/api/local-engine-manager/start",
                            json={"provider": "automatic1111"},
                            headers={"Authorization": "Bearer first-studio-session"},
                        )
                        self.assertEqual(first.status_code, 200, first.text)
                        self.assertTrue(first.json()["running"])
                        first_pid = int(first.json()["pid"])
                        first_token = manager.get_engine_auth_token("automatic1111")
                        self.assertTrue(psutil.pid_exists(first_pid))
                        self.assertTrue(ledger["automatic1111"]["running"])

                    # The real FastAPI lifespan shutdown must terminate and unregister it.
                    self.assertFalse(psutil.pid_exists(first_pid))
                    self.assertNotIn("automatic1111", manager._ENGINE_TOKENS)
                    self.assertFalse(ledger["automatic1111"]["running"])

                    # Simulate an unclean Studio crash: shutdown is skipped, so
                    # the persisted ownership ledger must let the next lifetime
                    # terminate the old process before serving requests.
                    studio_api.app.dependency_overrides.clear()
                    with patch.object(studio_api, "shutdown_managed_engines", return_value={}):
                        with TestClient(studio_api.app, base_url="http://127.0.0.1") as crashed_client:
                            authorize_owner()
                            crashed = crashed_client.post(
                                "/api/local-engine-manager/start",
                                json={"provider": "automatic1111"},
                                headers={"Authorization": "Bearer second-studio-session"},
                            )
                            self.assertEqual(crashed.status_code, 200, crashed.text)
                            crashed_pid = int(crashed.json()["pid"])
                            crashed_token = manager.get_engine_auth_token("automatic1111")
                            self.assertTrue(psutil.pid_exists(crashed_pid))

                    # A process restart loses every in-memory engine credential.
                    manager._ENGINE_TOKENS.clear()
                    self.assertTrue(psutil.pid_exists(crashed_pid))

                    # New Studio startup reconciles the stale process before
                    # any API request can inspect or control it.
                    studio_api.app.dependency_overrides.clear()
                    with TestClient(studio_api.app, base_url="http://127.0.0.1") as second_client:
                        self.assertFalse(psutil.pid_exists(crashed_pid))
                        self.assertFalse(ledger["automatic1111"]["running"])
                        anonymous = second_client.post(
                            "/api/local-engine-manager/start",
                            json={"provider": "automatic1111"},
                        )
                        self.assertEqual(anonymous.status_code, 401, anonymous.text)
                        authorize_owner()
                        second = second_client.post(
                            "/api/local-engine-manager/start",
                            json={"provider": "automatic1111"},
                            headers={"Authorization": "Bearer third-studio-session"},
                        )
                        self.assertEqual(second.status_code, 200, second.text)
                        second_pid = int(second.json()["pid"])
                        second_token = manager.get_engine_auth_token("automatic1111")
                        self.assertNotEqual(first_pid, second_pid)
                        self.assertNotEqual(crashed_pid, second_pid)
                        self.assertNotEqual(first_token, second_token)
                        self.assertNotEqual(crashed_token, second_token)
                        self.assertEqual(
                            manager._http_status(
                                f"http://127.0.0.1:{engine_port}/sdapi/v1/progress",
                                "Basic " + base64.b64encode(f"baribudos:{first_token}".encode()).decode(),
                            ),
                            401,
                        )
                        self.assertEqual(
                            manager._http_status(
                                f"http://127.0.0.1:{engine_port}/sdapi/v1/progress",
                                "Basic " + base64.b64encode(f"baribudos:{crashed_token}".encode()).decode(),
                            ),
                            401,
                        )
                        self.assertEqual(
                            manager._http_status(
                                f"http://127.0.0.1:{engine_port}/sdapi/v1/progress",
                                "Basic " + base64.b64encode(f"baribudos:{second_token}".encode()).decode(),
                            ),
                            200,
                        )

                        stopped = second_client.post(
                            "/api/local-engine-manager/stop",
                            json={"provider": "automatic1111"},
                            headers={"Authorization": "Bearer third-studio-session"},
                        )
                        self.assertEqual(stopped.status_code, 200, stopped.text)
                        self.assertTrue(stopped.json()["stopped"])
                        self.assertFalse(psutil.pid_exists(second_pid))
                        self.assertNotIn("automatic1111", manager._ENGINE_TOKENS)
                        self.assertFalse(ledger["automatic1111"]["running"])

                    # No managed engine process may outlive the Studio context.
                    self.assertFalse(psutil.pid_exists(second_pid))
                    self.assertFalse(ledger["automatic1111"]["running"])
            finally:
                studio_api.app.dependency_overrides.clear()
                studio_api.app.dependency_overrides.update(original_overrides)
                manager._ENGINE_TOKENS.clear()
                manager._ENGINE_TOKENS.update(original_token_map)


if __name__ == "__main__":
    unittest.main()
