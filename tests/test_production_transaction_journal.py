from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_core.core.config import APP_CONFIG
from studio_core.services import production_pipeline_service as pipeline
from studio_core.services.production_transaction_journal_service import (
    ProductionJournalError,
    export_tree_manifest,
    read_journal,
    write_journal,
)


class ProductionTransactionJournalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "data").mkdir()
        (self.root / "data" / "projects.json").write_text(
            json.dumps([{"id": "project-journal", "title": "Before", "production": {"state": "completed"}}]),
            encoding="utf-8",
        )
        self.old_project = {"id": "project-journal", "title": "Before", "production": {"state": "completed"}}
        self.new_project = {"id": "project-journal", "title": "After", "production": {"state": "completed", "transaction_journal_id": "run-journal"}}
        self.stage = self.root / "temp" / "production-staging" / "run-journal"
        self.stage_exports = self.stage / "exports" / "project-journal"
        self.live_exports = self.root / "exports" / "project-journal"
        self.backup_exports = self.stage / "rollback" / "project-exports"
        self.stage_exports.mkdir(parents=True)
        self.live_exports.mkdir(parents=True)
        (self.stage_exports / "book.epub").write_bytes(b"new-export")
        (self.live_exports / "book.epub").write_bytes(b"old-export")

    def _journal(self, phase: str = "prepared") -> Path:
        return write_journal(self.root, {
            "run_id": "run-journal",
            "project_id": "project-journal",
            "phase": phase,
            "intended_state": "completed",
            "staging_relative_path": "temp/production-staging/run-journal",
            "exports_relative_path": "exports/project-journal",
            "backup_relative_path": "temp/production-staging/run-journal/rollback/project-exports",
            "had_previous_exports": True,
            "old_exports_manifest": export_tree_manifest(self.live_exports),
            "new_exports_manifest": export_tree_manifest(self.stage_exports),
            "old_project": self.old_project,
            "new_project": self.new_project,
            "old_project_sha256": pipeline.snapshot_sha256(self.old_project),
            "new_project_sha256": pipeline.snapshot_sha256(self.new_project),
            "expected_revisions": [],
            "run_record": {
                "id": "run-journal",
                "project_id": "project-journal",
                "mode": "manual",
                "state": "completed",
                "revision_ledger_commit": "pending",
                "logs": [],
            },
            "created_at": "2026-12-14T00:00:00Z",
        })

    def test_journal_digest_rejects_tampering(self) -> None:
        path = self._journal()
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["phase"] = "ledger_committed"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ProductionJournalError, "digest_mismatch"):
            read_journal(path)

    def test_tree_manifest_rejects_symlink_entries(self) -> None:
        link = self.stage_exports / "linked.epub"
        try:
            link.symlink_to(self.live_exports / "book.epub")
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks are unavailable on this runner")
        with self.assertRaisesRegex(ProductionJournalError, "symlink"):
            export_tree_manifest(self.stage_exports)

    def test_reconciles_swapped_exports_and_metadata_then_is_idempotent(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            journal_path = self._journal("exports_swapped")
            self.backup_exports.parent.mkdir(parents=True)
            self.live_exports.rename(self.backup_exports)
            self.stage_exports.rename(self.live_exports)

            first = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(first, [{"run_id": "run-journal", "outcome": "completed_commit"}])
            projects = json.loads((self.root / "data" / "projects.json").read_text(encoding="utf-8"))
            self.assertEqual(projects[0]["title"], "After")
            self.assertEqual((self.live_exports / "book.epub").read_bytes(), b"new-export")
            runs = json.loads((self.root / "data" / "production_runs.json").read_text(encoding="utf-8"))
            self.assertEqual(runs[0]["reconciliation"]["outcome"], "completed_commit")
            self.assertEqual(runs[0]["revision_ledger_commit"], "committed")
            self.assertFalse(journal_path.exists())

            second = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(second, [])
            self.assertEqual((self.live_exports / "book.epub").read_bytes(), b"new-export")

    def test_restores_proven_previous_exports_after_crash_between_renames(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            self._journal("swap_started")
            self.backup_exports.parent.mkdir(parents=True)
            self.live_exports.rename(self.backup_exports)

            result = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(result, [{"run_id": "run-journal", "outcome": "restored_previous_state"}])
            self.assertEqual((self.live_exports / "book.epub").read_bytes(), b"old-export")
            projects = json.loads((self.root / "data" / "projects.json").read_text(encoding="utf-8"))
            self.assertEqual(projects[0]["title"], "Before")
            runs = json.loads((self.root / "data" / "production_runs.json").read_text(encoding="utf-8"))
            self.assertEqual(runs[0]["state"], "failed")
            self.assertEqual(runs[0]["reconciliation"]["outcome"], "restored_previous_state")
            self.assertTrue((self.root / "temp" / "production-staging-evidence" / "run-journal").is_dir())

    def test_hash_divergence_fails_closed_without_touching_live_exports(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            self._journal("exports_swapped")
            (self.live_exports / "book.epub").write_bytes(b"third-party-divergent")
            before = (self.live_exports / "book.epub").read_bytes()
            with self.assertRaisesRegex(ProductionJournalError, "state_ambiguous_fail_closed"):
                pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual((self.live_exports / "book.epub").read_bytes(), before)

    def test_corrupt_journal_fails_closed_without_touching_live_exports(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            path = self._journal()
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["project_id"] = "other-project"
            path.write_text(json.dumps(payload), encoding="utf-8")
            before = (self.live_exports / "book.epub").read_bytes()
            with self.assertRaisesRegex(ProductionJournalError, "digest_mismatch"):
                pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual((self.live_exports / "book.epub").read_bytes(), before)

    def test_normal_startup_without_incomplete_journals_has_no_effect(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            before_project = (self.root / "data" / "projects.json").read_bytes()
            before_export = (self.live_exports / "book.epub").read_bytes()
            self.assertEqual(pipeline.reconcile_incomplete_production_transactions(), [])
            self.assertEqual((self.root / "data" / "projects.json").read_bytes(), before_project)
            self.assertEqual((self.live_exports / "book.epub").read_bytes(), before_export)
            self.assertFalse((self.root / "data" / "production_runs.json").exists())


if __name__ == "__main__":
    unittest.main()
