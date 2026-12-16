from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_core.core.config import APP_CONFIG
from studio_core.services.local_engine_security import resolve_engine_path, spawn_fixed_process, secure_engine_directory, validate_loopback_api_url
from studio_core.services import local_engine_manager_service, local_audio_engine_manager_service, local_audio_installer_service
from studio_core.services.auth_principal import require_api_auth
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from studio_core.api import main as studio_api
from studio_core.services import ai_runtime_bootstrap
from studio_core.services.auth_principal import AuthenticatedPrincipal, get_current_principal
from studio_core.services.operation_authorization import require_operation_authorization
from studio_core.api.routes import local_engine_manager as local_engine_manager_route


class LocalEngineSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.storage = self.root / "storage"
        self.storage.mkdir()
        storage_patch = patch.object(APP_CONFIG, "storage_root", self.storage)
        storage_patch.start()
        self.addCleanup(storage_patch.stop)
        (self.storage / "engines").mkdir()
        (self.storage / "engines" / "entry.py").write_text("pass", encoding="utf-8")

    def test_resolves_only_existing_paths_inside_authorized_root(self):
        resolved = resolve_engine_path(self.storage / "engines", "entry.py")
        self.assertEqual(resolved, (self.storage / "engines" / "entry.py").resolve())

    def test_rejects_parent_traversal(self):
        with self.assertRaisesRegex(ValueError, "engine_path_traversal"):
            resolve_engine_path(self.storage / "engines", "..", "outside.py")

    def test_rejects_path_outside_authorized_storage(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "entry.py").write_text("pass", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "engine_root_outside_authorized_storage"):
            resolve_engine_path(outside, "entry.py")

    def test_rejects_symlink_component(self):
        target = self.storage / "engines"
        link = self.storage / "linked"
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks are unavailable for this test account.")
        with self.assertRaisesRegex(ValueError, "engine_path_reparse_or_symlink"):
            resolve_engine_path(link, "entry.py")

    def test_process_uses_fixed_argv_without_shell(self):
        executable = Path(os.sys.executable).resolve()
        cwd = self.storage / "engines"
        with patch("studio_core.services.local_engine_security.subprocess.Popen") as popen:
            spawn_fixed_process([executable, "-c", "print('safe; not shell')"], cwd=cwd)
        args, kwargs = popen.call_args
        self.assertEqual(args[0], [str(executable), "-c", "print('safe; not shell')"])
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(kwargs["cwd"], str(cwd))

    def test_rejects_non_absolute_executable(self):
        with self.assertRaisesRegex(ValueError, "engine_executable_not_authorized"):
            spawn_fixed_process(["python", "-c", "pass"], cwd=self.storage / "engines")


    def test_invalid_provider_with_shell_metacharacters_is_rejected_before_spawn(self):
        with patch.object(local_engine_manager_service, "spawn_fixed_process") as spawn:
            with self.assertRaisesRegex(ValueError, "Provider inválido"):
                local_engine_manager_service.start_provider("automatic1111 & calc")
        spawn.assert_not_called()

    def test_anonymous_engine_start_request_is_rejected(self):
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/local-engine-manager/start",
            "headers": [],
            "query_string": b"",
            "server": ("127.0.0.1", 8787),
            "client": ("127.0.0.1", 50000),
            "scheme": "http",
        }
        request = Request(scope)
        with self.assertRaises(HTTPException) as raised:
            require_api_auth(request, credentials=None)
        self.assertEqual(raised.exception.status_code, 401)


    def test_internal_ensure_never_spawns_a_process(self):
        with patch.object(local_engine_manager_service, "is_provider_running", return_value={"running": False}), patch.object(
            local_engine_manager_service, "start_provider"
        ) as start:
            result = local_engine_manager_service.ensure_provider_running("automatic1111")
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "engine_start_requires_authenticated_api")
        start.assert_not_called()

    def test_audio_server_requires_ephemeral_bearer_token(self):
        token = "test-engine-token"
        (self.storage / "exports").mkdir()
        (self.storage / "models").mkdir()
        with patch.dict(os.environ, {"BARIBUDOS_STORAGE_ROOT": str(self.storage), "BARIBUDOS_AUDIO_MODELS_ROOT": str(self.storage / "models"), "BARIBUDOS_AUDIO_OUTPUTS_ROOT": str(self.storage / "exports"), "BARIBUDOS_ENGINE_TOKEN": token}):
            namespace = {}
            exec(compile(local_audio_installer_service._coqui_server_py(), "<coqui-server>", "exec"), namespace)
            with self.assertRaises(HTTPException) as raised:
                namespace["_require_engine_auth"](None)
            self.assertEqual(raised.exception.status_code, 401)
            namespace["_require_engine_auth"](f"Bearer {token}")
            with self.assertRaises(HTTPException):
                namespace["authenticated_health"](None)
            self.assertEqual(namespace["authenticated_health"](f"Bearer {token}"), {"ok": True})

    def test_audio_server_rejects_output_traversal_and_external_paths(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.storage / "exports").mkdir()
        (self.storage / "models").mkdir()
        with patch.dict(os.environ, {"BARIBUDOS_STORAGE_ROOT": str(self.storage), "BARIBUDOS_AUDIO_MODELS_ROOT": str(self.storage / "models"), "BARIBUDOS_AUDIO_OUTPUTS_ROOT": str(self.storage / "exports"), "BARIBUDOS_ENGINE_TOKEN": "secret"}):
            namespace = {}
            exec(compile(local_audio_installer_service._coqui_server_py(), "<coqui-server>", "exec"), namespace)
        with self.assertRaises(HTTPException):
            namespace["_authorized_storage_path"](str(self.storage / ".." / "outside" / "output.wav"))
        with self.assertRaises(HTTPException):
            namespace["_authorized_storage_path"](str(outside / "output.wav"))
        self.assertEqual(
            namespace["_authorized_storage_path"](str(self.storage / "exports" / "output.wav")),
            self.storage / "exports" / "output.wav",
        )

    def test_comfyui_is_fail_closed_until_authenticated_gateway_exists(self):
        with self.assertRaisesRegex(ValueError, "gateway IPC autenticado"):
            local_engine_manager_service.start_provider("stable_diffusion")


    def test_authenticated_a1111_start_uses_fixed_argv_and_no_shell(self):
        from types import SimpleNamespace
        from studio_core.services import local_engine_manager_service as manager

        engine_root = self.storage / "local_ai" / "automatic1111"
        venv_bin = engine_root / "venv" / "bin"
        venv_bin.mkdir(parents=True)
        executable = venv_bin / "python"
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o700)
        (engine_root / "launch.py").write_text("pass", encoding="utf-8")
        status = {"paths": {"root": str(self.storage / "local_ai"), "automatic1111_root": str(engine_root)}}
        self.addCleanup(manager._ENGINE_TOKENS.clear)
        with patch.object(manager, "_save_engine_state"), patch.object(manager, "_is_windows", return_value=False), patch.object(
            manager, "_load_local_ai_status", return_value=status
        ), patch.object(
            manager, "is_provider_running", return_value={"running": True}
        ), patch.object(
            manager, "spawn_fixed_process", return_value=SimpleNamespace(pid=1234)
        ) as spawn, patch.object(manager, "_process_create_time", return_value=1234.0), patch.object(manager.time, "sleep"):
            result = manager.start_provider("automatic1111")
        self.assertTrue(result["ok"])
        args, kwargs = spawn.call_args
        self.assertEqual(args[0][0], str(executable))
        self.assertEqual(args[0][1], str(engine_root / "launch.py"))
        self.assertIn("--api-auth", args[0])
        self.assertIn("--listen", args[0])
        self.assertIn("127.0.0.1", args[0])
        self.assertIs(kwargs["shell"] if "shell" in kwargs else False, False)
        self.assertEqual(kwargs["cwd"], engine_root.resolve())


    def test_loopback_api_url_rejects_remote_hosts(self):
        self.assertEqual(validate_loopback_api_url("http://127.0.0.1:8020"), "http://127.0.0.1:8020")
        with self.assertRaisesRegex(ValueError, "engine_api_url_must_be_loopback"):
            validate_loopback_api_url("http://192.0.2.10:8020")

    def test_private_engine_directories_get_owner_only_posix_permissions(self):
        if os.name == "nt":
            self.skipTest("NTFS ACL behavior requires a real Windows host.")
        root = self.storage / "secure-engine"
        nested = root / "models"
        nested.mkdir(parents=True)
        secure_engine_directory(root)
        import stat
        self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(nested.stat().st_mode), 0o700)

    def test_internal_audio_ensure_never_spawns_a_process(self):
        with patch.object(local_audio_engine_manager_service, "get_local_audio_engine_status", return_value={"providers": {"xtts": {"running": False}}}), patch.object(
            local_audio_engine_manager_service, "start_audio_provider"
        ) as start:
            result = local_audio_engine_manager_service.ensure_audio_provider_running("xtts")
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "engine_start_requires_authenticated_api")
        start.assert_not_called()


    def test_tauri_webview_csp_does_not_allow_inline_scripts_or_remote_connections(self):
        config_path = Path(__file__).resolve().parents[1] / "client" / "mobile-app" / "src-tauri" / "tauri.conf.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        csp = config["app"]["security"]["csp"]
        self.assertIn("script-src 'self'", csp)
        self.assertIn("ipc:", csp)
        self.assertIn("http://127.0.0.1:8787", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertNotIn("'unsafe-eval'", csp)
        self.assertNotIn("https:", csp)


    def test_real_api_lifespan_never_launches_present_local_engine_scripts(self):
        runtime = self.storage / "ai_runtime"
        engine = runtime / "stable_diffusion"
        engine.mkdir(parents=True)
        fake_launch = engine / "launch.py"
        marker = self.root / "unauthorized-launch-marker"
        fake_launch.write_text(
            "from pathlib import Path\nPath(" + repr(str(marker)) + ").write_text('executed')\n",
            encoding="utf-8",
        )
        with patch.object(ai_runtime_bootstrap, "RUNTIME_DIR", runtime), patch.object(
            studio_api, "bootstrap_system"
        ), patch.object(studio_api, "initialize_memory_core"), patch(
            "studio_core.services.production_pipeline_service.reconcile_incomplete_production_transactions"
        ), patch("subprocess.Popen") as process:
            with TestClient(studio_api.app):
                self.assertTrue(fake_launch.is_file())
                self.assertTrue(studio_api.app.state.ai_runtime_status["configured"])
                self.assertFalse(marker.exists())
            process.assert_not_called()
        self.assertFalse(marker.exists())

    def test_authenticated_authorized_engine_start_api_still_dispatches_start(self):
        principal = AuthenticatedPrincipal(user_id="owner-1", name="Owner", role="owner")
        overrides = studio_api.app.dependency_overrides
        original = dict(overrides)
        studio_api.app.dependency_overrides[require_api_auth] = lambda: principal
        studio_api.app.dependency_overrides[require_operation_authorization] = lambda: None
        studio_api.app.dependency_overrides[get_current_principal] = lambda: principal
        try:
            with patch.object(local_engine_manager_route, "start_provider", return_value={
                "ok": True, "provider": "automatic1111", "running": True, "pid": 4321
            }) as start, patch.object(studio_api, "bootstrap_system"), patch.object(
                studio_api, "initialize_memory_core"
            ), patch("studio_core.services.production_pipeline_service.reconcile_incomplete_production_transactions"):
                with TestClient(studio_api.app, base_url="http://127.0.0.1") as client:
                    response = client.post(
                        "/api/local-engine-manager/start",
                        json={"provider": "automatic1111"},
                        headers={"Authorization": "Bearer test-session"},
                    )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["ok"])
            start.assert_called_once_with("automatic1111")
        finally:
            studio_api.app.dependency_overrides.clear()
            studio_api.app.dependency_overrides.update(original)



    def test_comfyui_is_disabled_across_manager_and_generation_paths(self):
        from studio_core.services import illustration_provider_service as illustration

        with patch.object(local_engine_manager_service, "spawn_fixed_process") as spawn, patch.object(
            local_engine_manager_service, "is_provider_running"
        ) as health:
            with self.assertRaisesRegex(ValueError, "não é suportado nesta versão"):
                local_engine_manager_service.start_provider("stable_diffusion")
            with self.assertRaisesRegex(ValueError, "não é suportado nesta versão"):
                local_engine_manager_service.stop_provider("stable_diffusion")
            ensure = local_engine_manager_service.ensure_provider_running("stable_diffusion")
        spawn.assert_not_called()
        health.assert_not_called()
        self.assertFalse(local_engine_manager_service.is_provider_running("stable_diffusion")["supported"])
        self.assertFalse(ensure["ok"])
        self.assertFalse(ensure["supported"])
        self.assertEqual(ensure["reason"], "not_supported_gateway_integration_deferred")

        refused = illustration.generate_illustration("Uma floresta", provider="stable_diffusion")
        self.assertFalse(refused["ok"])
        self.assertFalse(refused["fallback_used"])
        self.assertEqual(refused["error"], "comfyui_not_supported_gateway_integration_deferred")
        with patch.object(illustration, "_http_json") as http, patch.object(
            illustration.urllib.request, "urlopen"
        ) as urlopen:
            with self.assertRaisesRegex(RuntimeError, "comfyui_not_supported_gateway_integration_deferred"):
                illustration.generate_comfyui("Uma floresta")
        http.assert_not_called()
        urlopen.assert_not_called()

    def test_comfyui_api_routes_return_explicit_refusal(self):
        with patch.object(local_engine_manager_service, "spawn_fixed_process") as spawn:
            with self.assertRaises(HTTPException) as start_error:
                local_engine_manager_route.start({"provider": "stable_diffusion"})
            with self.assertRaises(HTTPException) as stop_error:
                local_engine_manager_route.stop({"provider": "stable_diffusion"})
            ensure_result = local_engine_manager_route.ensure({"provider": "stable_diffusion"})
        self.assertEqual(start_error.exception.status_code, 400)
        self.assertIn("não é suportado nesta versão", str(start_error.exception.detail))
        self.assertEqual(stop_error.exception.status_code, 400)
        self.assertIn("não é suportado nesta versão", str(stop_error.exception.detail))
        self.assertFalse(ensure_result["ok"])
        self.assertFalse(ensure_result["supported"])
        self.assertEqual(ensure_result["reason"], "not_supported_gateway_integration_deferred")
        spawn.assert_not_called()

    def test_comfyui_pipeline_refuses_before_project_or_job_side_effects(self):
        from studio_core.services import illustration_generation_runtime_service as runtime

        with patch.object(runtime, "_get_project") as get_project, patch.object(
            runtime, "ensure_provider_running"
        ) as ensure, patch.object(runtime, "generate_illustration") as generate:
            with self.assertRaisesRegex(ValueError, "não é suportado nesta versão"):
                runtime.run_local_illustration_generation(
                    "test-project", {"provider": "stable_diffusion", "auto_start": True}
                )
        get_project.assert_not_called()
        ensure.assert_not_called()
        generate.assert_not_called()

    def test_comfyui_is_not_health_checked_or_commanded_by_manager_status(self):
        with patch.object(
            local_engine_manager_service, "_load_local_ai_status",
            return_value={"default_provider": "stable_diffusion"},
        ), patch.object(
            local_engine_manager_service, "_load_engine_state", return_value={}
        ), patch.object(
            local_engine_manager_service, "is_provider_running", return_value={"running": False}
        ) as health:
            status = local_engine_manager_service.get_engine_manager_status()
        health.assert_called_once_with("automatic1111")
        self.assertEqual(status["default_provider"], "automatic1111")
        comfy = status["providers"]["comfyui"]
        self.assertFalse(comfy["supported"])
        self.assertFalse(comfy["enabled"])
        self.assertFalse(comfy["running"])
        self.assertEqual(comfy["reason"], "not_supported_gateway_integration_deferred")

    def test_legacy_installer_status_cannot_advertise_comfyui(self):
        from studio_core.services import local_ai_installer_service as installer

        legacy = {
            "default_provider": "stable_diffusion",
            "providers": {"comfyui": {"enabled": True, "installed": True}},
        }
        with patch.object(installer, "read_json", return_value=legacy):
            status = installer.get_local_ai_status()
        self.assertEqual(status["default_provider"], "automatic1111")
        self.assertFalse(status["providers"]["comfyui"]["enabled"])
        self.assertFalse(status["providers"]["comfyui"]["supported"])
        self.assertFalse(status["providers"]["comfyui"]["running"])

    def test_comfyui_installer_is_disabled_and_never_clones_or_builds_launcher(self):
        from studio_core.services import local_ai_installer_service as installer

        paths = installer._build_paths(self.storage / "local_ai")
        status = installer._initial_status(paths, "test")
        self.assertEqual(status["default_provider"], "automatic1111")
        self.assertFalse(status["providers"]["comfyui"]["enabled"])
        self.assertFalse(status["providers"]["comfyui"]["supported"])
        windows_script = installer._build_windows_setup_bat(paths)
        linux_script = installer._build_linux_setup_sh(paths)
        self.assertNotIn("git clone https://github.com/comfyanonymous/ComfyUI.git", windows_script)
        self.assertNotIn("git clone https://github.com/comfyanonymous/ComfyUI.git", linux_script)
        self.assertNotIn("start-comfyui", windows_script)
        self.assertNotIn("start-comfyui", linux_script)

if __name__ == "__main__":
    unittest.main()
