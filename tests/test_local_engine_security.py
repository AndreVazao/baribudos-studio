from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from studio_core.services import local_engine_security
from studio_core.services.local_engine_manager_service import _engine_command, start_provider
from studio_core.services.local_audio_engine_manager_service import prepare_engine_speaker_wav, move_engine_output_to_studio
from studio_core.services import ai_runtime_bootstrap


class LocalEngineSecurityTests(unittest.TestCase):
    def test_process_without_authenticated_request_is_rejected(self):
        with patch.object(local_engine_security, "current_request_principal", return_value=None):
            with self.assertRaises(local_engine_security.LocalEngineSecurityError):
                local_engine_security.spawn_fixed_argv(
                    ["python", "main.py"], cwd=Path("."), env={}
                )

    def test_engine_root_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "install" / ".." / "outside"
            with self.assertRaises(local_engine_security.LocalEngineSecurityError):
                local_engine_security.resolve_engine_path(root, "main.py", must_exist=False)

    def test_symlink_or_reparse_component_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "root"
            root.mkdir()
            outside = Path(temporary) / "outside"
            outside.mkdir()
            link = root / "comfyui"
            try:
                link.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Symlink creation is not permitted in this environment.")
            with self.assertRaises(local_engine_security.LocalEngineSecurityError):
                local_engine_security.resolve_engine_path(root, "comfyui", must_exist=True)

    def test_untrusted_provider_metacharacters_never_reach_process_creation(self):
        with patch.object(local_engine_security, "current_request_principal", return_value=Mock(user_id="owner-1", role="owner")), patch.object(local_engine_security, "current_request_authorization", return_value=("local-engine-manager", "administration", "/api/local-engine-manager/start")):
            with patch("studio_core.services.local_engine_manager_service._load_local_ai_status", return_value={}):
                with patch("studio_core.services.local_engine_manager_service.subprocess.Popen") as popen:
                    with self.assertRaises(ValueError):
                        start_provider("stable_diffusion; touch /tmp/baribudos-pwned")
                    popen.assert_not_called()

    def test_fixed_argv_is_passed_without_shell(self):
        with tempfile.TemporaryDirectory() as temporary:
            cwd = Path(temporary)
            process = Mock(pid=1234)
            with patch.object(local_engine_security, "current_request_principal", return_value=Mock(user_id="owner-1", role="owner")), patch.object(local_engine_security, "current_request_authorization", return_value=("local-engine-manager", "administration", "/api/local-engine-manager/start")):
                with patch.object(local_engine_security.subprocess, "Popen", return_value=process) as popen:
                    local_engine_security.spawn_fixed_argv(
                        ["python.exe", "main.py", "--port", "8188"], cwd=cwd, env={}
                    )
            args, kwargs = popen.call_args
            self.assertEqual(args[0], ["python.exe", "main.py", "--port", "8188"])
            self.assertIs(kwargs["shell"], False)

    def test_service_start_rejects_calls_without_api_principal(self):
        with patch.object(local_engine_security, "current_request_principal", return_value=None):
            with self.assertRaises(local_engine_security.LocalEngineSecurityError):
                start_provider("stable_diffusion")

    def test_provider_argv_uses_only_fixed_python_entrypoint_and_loopback_args(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            engine = root / "comfyui"
            (engine / "venv" / "bin").mkdir(parents=True)
            (engine / "venv" / "bin" / "python").write_text("", encoding="utf-8")
            (engine / "main.py").write_text("", encoding="utf-8")
            (root / "outputs").mkdir()
            status = {"paths": {"root": str(root)}}
            with patch("studio_core.services.local_engine_manager_service._is_windows", return_value=False), patch(
                "studio_core.services.local_engine_manager_service.get_engine_token", return_value="token-for-test"
            ):
                argv, cwd, environment = _engine_command("stable_diffusion", status)
            self.assertEqual(Path(argv[1]).name, "baribudos_comfy_launcher.py")
            self.assertEqual(argv[2:], ["--listen", "127.0.0.1", "--port", "8188"])
            self.assertEqual(environment["BARIBUDOS_COMFYUI_TOKEN"], "token-for-test")
            self.assertIn("baribudos_auth_middleware", Path(argv[1]).read_text(encoding="utf-8"))
            self.assertEqual(cwd, engine)
            self.assertFalse(any(";" in argument or "&" in argument for argument in argv))

    def test_application_legacy_bootstrap_never_spawns_engines(self):
        result = ai_runtime_bootstrap.start_all()
        self.assertEqual(result, {
            "ok": True,
            "started": False,
            "reason": "explicit_authenticated_api_required",
        })

    def test_tts_file_handoff_rejects_calls_without_api_principal(self):
        with patch.object(local_engine_security, "current_request_principal", return_value=None):
            with self.assertRaises(local_engine_security.LocalEngineSecurityError):
                prepare_engine_speaker_wav("/tmp/voice.wav")
            with self.assertRaises(local_engine_security.LocalEngineSecurityError):
                move_engine_output_to_studio("/tmp/engine.wav", "/tmp/studio.wav")

    def test_viewer_principal_cannot_control_local_engines(self):
        with patch.object(local_engine_security, "current_request_principal", return_value=Mock(user_id="viewer-1", role="viewer")):
            with self.assertRaises(local_engine_security.LocalEngineSecurityError):
                local_engine_security.require_authenticated_engine_request()

    def test_engine_control_requires_operation_matrix_context(self):
        with patch.object(local_engine_security, "current_request_principal", return_value=Mock(user_id="owner-1", role="owner")), patch.object(
            local_engine_security, "current_request_authorization", return_value=None
        ):
            with self.assertRaises(local_engine_security.LocalEngineSecurityError):
                local_engine_security.require_authenticated_engine_request()

    def test_read_operation_cannot_control_local_engines(self):
        with patch.object(local_engine_security, "current_request_principal", return_value=Mock(user_id="owner-1", role="owner")), patch.object(
            local_engine_security, "current_request_authorization", return_value=("projects", "read", "/api/projects")
        ):
            with self.assertRaises(local_engine_security.LocalEngineSecurityError):
                local_engine_security.require_authenticated_engine_request()


if __name__ == "__main__":
    unittest.main()
