from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from studio_core.services import local_engine_security
from studio_core.services.local_engine_manager_service import _engine_command, start_provider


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
        with patch.object(local_engine_security, "current_request_principal", return_value=Mock(user_id="owner-1")):
            with patch("studio_core.services.local_engine_manager_service._load_local_ai_status", return_value={}):
                with patch("studio_core.services.local_engine_manager_service.subprocess.Popen") as popen:
                    with self.assertRaises(ValueError):
                        start_provider("stable_diffusion; touch /tmp/baribudos-pwned")
                    popen.assert_not_called()

    def test_fixed_argv_is_passed_without_shell(self):
        with tempfile.TemporaryDirectory() as temporary:
            cwd = Path(temporary)
            process = Mock(pid=1234)
            with patch.object(local_engine_security, "current_request_principal", return_value=Mock(user_id="owner-1")):
                with patch.object(local_engine_security.subprocess, "Popen", return_value=process) as popen:
                    local_engine_security.spawn_fixed_argv(
                        ["python.exe", "main.py", "--port", "8188"], cwd=cwd, env={}
                    )
            args, kwargs = popen.call_args
            self.assertEqual(args[0], ["python.exe", "main.py", "--port", "8188"])
            self.assertIs(kwargs["shell"], False)


if __name__ == "__main__":
    unittest.main()
