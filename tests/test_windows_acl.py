from __future__ import annotations

import tempfile
import getpass
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_core.services import windows_acl


class WindowsACLTests(unittest.TestCase):
    def test_non_windows_platform_is_explicitly_unverified_noop(self):
        with patch.object(windows_acl, "_is_windows", return_value=False):
            self.assertFalse(windows_acl.apply_windows_acl(Path("."), directory=True))

    def test_windows_acl_uses_icacls_argument_array_without_shell(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            completed = type("Completed", (), {"returncode": 0})()
            with patch.object(windows_acl, "_is_windows", return_value=True), patch.object(
                windows_acl.getpass, "getuser", return_value="Andre"
            ), patch.dict("os.environ", {"USERDOMAIN": "BARIBUDOS"}), patch.object(
                windows_acl.subprocess, "run", return_value=completed
            ) as run:
                self.assertTrue(windows_acl.apply_windows_acl(target, recursive=True, directory=True))
            args, kwargs = run.call_args
            self.assertEqual(args[0][0:2], ["icacls", str(target)])
            self.assertIn("BARIBUDOS\\Andre:(OI)(CI)F", args[0])
            self.assertIn("/T", args[0])
            self.assertIs(kwargs["shell"], False)
            self.assertTrue(kwargs["check"] is False)

    def test_windows_acl_failure_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            completed = type("Completed", (), {"returncode": 1})()
            with patch.object(windows_acl, "_is_windows", return_value=True), patch.object(
                windows_acl.getpass, "getuser", return_value="Andre"
            ), patch.object(windows_acl.subprocess, "run", return_value=completed):
                with self.assertRaises(OSError):
                    windows_acl.apply_windows_acl(target, directory=True)

    @unittest.skipUnless(os.name == "nt", "Windows DACL integration test.")
    def test_windows_acl_is_applied_to_directory_and_new_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "private"
            target.mkdir()
            (target / "session.db").write_text("test", encoding="utf-8")
            self.assertTrue(windows_acl.apply_windows_acl(target, recursive=True, directory=True))
            result = subprocess.run(
                ["icacls", str(target / "session.db")],
                shell=False,
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
            username = getpass.getuser()
            domain = os.environ.get("USERDOMAIN", "").strip()
            account = f"{domain}\\{username}" if domain and domain not in {".", "?"} else username
            self.assertIn(account.lower(), result.stdout.lower())
            self.assertIn("(F)", result.stdout)


if __name__ == "__main__":
    unittest.main()
