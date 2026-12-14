from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_core.core.config import APP_CONFIG
from studio_core.services.local_engine_security import resolve_engine_path, spawn_fixed_process
from studio_core.services import local_engine_manager_service
from studio_core.services.auth_principal import require_api_auth
from fastapi import HTTPException, Request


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


if __name__ == "__main__":
    unittest.main()
