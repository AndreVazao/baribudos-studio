from __future__ import annotations

import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from fastapi import HTTPException
from unittest.mock import patch

from studio_core.core.config import APP_CONFIG
from studio_core.services import production_pipeline_service as pipeline
from studio_core.services.project_write_lock_service import (
    ProjectWriteLockBusy,
    project_write_lock,
    project_write_lock_dependency,
)


class ProjectWriteLockTests(unittest.TestCase):
    def test_same_project_productions_are_serialized_and_preserve_both_updates(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            target = root / "exports" / "project-1" / "counter.txt"
            target.parent.mkdir(parents=True)
            target.write_text("0", encoding="utf-8")

            def fake_production(project_id: str, _payload):
                value = int(target.read_text(encoding="utf-8"))
                time.sleep(0.08)
                target.write_text(str(value + 1), encoding="utf-8")
                return {"ok": True, "project_id": project_id}

            with patch.object(pipeline.APP_CONFIG, "storage_root", root), patch.object(
                pipeline, "_run_production_pipeline_locked", side_effect=fake_production
            ):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(
                        lambda _: pipeline.run_production_pipeline("project-1", {}),
                        range(2),
                    ))

            self.assertEqual(len(results), 2)
            self.assertEqual(target.read_text(encoding="utf-8"), "2")

    def test_upload_lock_times_out_with_clear_busy_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            acquired = threading.Event()
            release = threading.Event()

            def hold_lock():
                with project_write_lock("project-2"):
                    acquired.set()
                    release.wait(timeout=2)

            with patch.object(APP_CONFIG, "storage_root", root):
                worker = threading.Thread(target=hold_lock)
                worker.start()
                self.assertTrue(acquired.wait(timeout=1))
                try:
                    with self.assertRaisesRegex(ProjectWriteLockBusy, "project_write_lock_busy:project-2"):
                        with project_write_lock("project-2", timeout_seconds=0.1):
                            self.fail("lock should not be acquired")
                finally:
                    release.set()
                    worker.join(timeout=2)
                self.assertFalse(worker.is_alive())


    def test_manual_upload_dependency_returns_clear_conflict_when_project_is_busy(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(APP_CONFIG, "storage_root", Path(temp_dir)):
                with project_write_lock("project-upload"):
                    dependency = project_write_lock_dependency("project-upload")
                    with self.assertRaises(HTTPException) as raised:
                        next(dependency)
                    self.assertEqual(raised.exception.status_code, 409)
                    self.assertIn("project_write_lock_busy:project-upload", str(raised.exception.detail))


    def test_different_projects_do_not_share_a_lock(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(APP_CONFIG, "storage_root", Path(temp_dir)):
                with project_write_lock("project-a"):
                    with project_write_lock("project-b", timeout_seconds=0.1):
                        self.assertTrue(True)


if __name__ == "__main__":
    unittest.main()
