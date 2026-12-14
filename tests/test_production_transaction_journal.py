from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_core.core.config import APP_CONFIG
from studio_core.services import production_pipeline_service as pipeline
from studio_core.services.story_revision_ledger_service import append_story_revision, commit_staged_story_revisions
from studio_core.core.config import storage_root_context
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

    def _journal(self, phase: str = "prepared", *, expected_revisions=None, old_project=None, new_project=None) -> Path:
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
            "old_project": old_project or self.old_project,
            "new_project": new_project or self.new_project,
            "old_project_sha256": pipeline.snapshot_sha256(old_project or self.old_project),
            "new_project_sha256": pipeline.snapshot_sha256(new_project or self.new_project),
            "expected_revisions": expected_revisions or [],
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


    def _prepare_staged_revision(self):
        with storage_root_context(self.stage):
            revision = append_story_revision(
                self.stage,
                story={"title": "Journal recovery", "pages": [{"text": "Conteúdo imutável"}]},
                project_id="project-journal",
                saga_id="baribudos",
                story_id="project-journal:pt-PT",
                language="pt-PT",
                prompt_version="test-v1",
                provider="test",
                model="test-model",
            )
        expected = [{"revision_id": revision["revision_id"], "record_hash": revision["record_hash"]}]
        new_project = {
            **self.old_project,
            "title": "After",
            "story_revisions": {
                "pt-PT": {
                    "revision_id": revision["revision_id"],
                    "record_hash": revision["record_hash"],
                    "content_sha256": revision["content_sha256"],
                }
            },
        }
        return expected, new_project

    def _simulate_completed_export_swap(self):
        self.backup_exports.parent.mkdir(parents=True, exist_ok=True)
        self.live_exports.rename(self.backup_exports)
        self.stage_exports.rename(self.live_exports)

    def test_crash_before_swap_restores_previous_state(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            self._journal("prepared")
            before = (self.live_exports / "book.epub").read_bytes()
            result = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(result[0]["outcome"], "restored_previous_state")
            self.assertEqual((self.live_exports / "book.epub").read_bytes(), before)

    def test_crash_after_metadata_before_ledger_replays_staged_revision(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            expected, new_project = self._prepare_staged_revision()
            self._journal("metadata_committed", expected_revisions=expected, new_project=new_project)
            self._simulate_completed_export_swap()
            (self.root / "data" / "projects.json").write_text(json.dumps([new_project]), encoding="utf-8")

            first = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(first[0]["outcome"], "completed_commit")
            records = pipeline._read_verified_ledger_records(self.root)
            self.assertEqual([item["revision_id"] for item in records], [expected[0]["revision_id"]])
            second = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(second, [])
            self.assertEqual(len(pipeline._read_verified_ledger_records(self.root)), 1)

    def test_crash_after_ledger_before_terminal_journal_is_idempotent(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            expected, new_project = self._prepare_staged_revision()
            self._journal("metadata_committed", expected_revisions=expected, new_project=new_project)
            self._simulate_completed_export_swap()
            (self.root / "data" / "projects.json").write_text(json.dumps([new_project]), encoding="utf-8")
            commit_staged_story_revisions(self.root, self.stage, project_id="project-journal")

            first = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(first[0]["outcome"], "completed_commit")
            self.assertEqual(len(pipeline._read_verified_ledger_records(self.root)), 1)
            self.assertEqual(pipeline.reconcile_incomplete_production_transactions(), [])
            self.assertEqual(len(pipeline._read_verified_ledger_records(self.root)), 1)


    def test_rollback_marker_with_old_project_fields_is_accepted_and_archived(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            journal_path = self._journal("swap_started")
            self.backup_exports.parent.mkdir(parents=True)
            self.live_exports.rename(self.backup_exports)
            self.backup_exports.rename(self.live_exports)
            marked_project = {
                **self.old_project,
                "production": {
                    "state": "failed",
                    "reconciliation": {
                        "journal_id": "run-journal",
                        "outcome": "restored_previous_state",
                    },
                },
                "updated_at": "2026-12-14T12:00:00Z",
            }
            (self.root / "data" / "projects.json").write_text(json.dumps([marked_project]), encoding="utf-8")

            result = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(result[0]["outcome"], "restored_previous_state")
            self.assertFalse(journal_path.exists())
            self.assertEqual((self.live_exports / "book.epub").read_bytes(), b"old-export")
            self.assertTrue((self.root / "temp" / "production-staging-evidence" / "run-journal").is_dir())

    def test_rollback_marker_with_adulterated_project_field_fails_closed(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            journal_path = self._journal("swap_started")
            marked_project = {
                **self.old_project,
                "title": "Manually adulterated title",
                "production": {
                    "state": "failed",
                    "reconciliation": {
                        "journal_id": "run-journal",
                        "outcome": "restored_previous_state",
                    },
                },
                "updated_at": "2026-12-14T12:00:00Z",
            }
            (self.root / "data" / "projects.json").write_text(json.dumps([marked_project]), encoding="utf-8")
            live_before = (self.live_exports / "book.epub").read_bytes()
            staging_before = (self.stage_exports / "book.epub").read_bytes()

            with self.assertRaisesRegex(ProductionJournalError, "rollback marker does not prove old project fields"):
                pipeline.reconcile_incomplete_production_transactions()

            self.assertTrue(journal_path.exists())
            self.assertEqual((self.live_exports / "book.epub").read_bytes(), live_before)
            self.assertEqual((self.stage_exports / "book.epub").read_bytes(), staging_before)
            self.assertFalse((self.root / "temp" / "production-staging-evidence" / "run-journal").exists())
            self.assertTrue(self.stage.exists())

    def test_rollback_reconciliation_is_idempotent_after_metadata_before_archive(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            journal_path = self._journal("swap_started")
            self.backup_exports.parent.mkdir(parents=True)
            self.live_exports.rename(self.backup_exports)
            original_update_journal = pipeline.update_journal

            def crash_before_archive(path, changes):
                if changes.get("phase") == "resolved_rollback":
                    raise RuntimeError("simulated_crash_before_terminal_journal")
                return original_update_journal(path, changes)

            with patch.object(pipeline, "update_journal", side_effect=crash_before_archive):
                with self.assertRaisesRegex(RuntimeError, "simulated_crash"):
                    pipeline.reconcile_incomplete_production_transactions()
            projects = json.loads((self.root / "data" / "projects.json").read_text(encoding="utf-8"))
            marker = projects[0]["production"]["reconciliation"]
            self.assertEqual(marker["journal_id"], "run-journal")
            self.assertTrue(journal_path.exists())
            result = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(result[0]["outcome"], "restored_previous_state")
            self.assertFalse(journal_path.exists())
            self.assertTrue((self.root / "temp" / "production-staging-evidence" / "run-journal").is_dir())
            self.assertEqual(pipeline.reconcile_incomplete_production_transactions(), [])

    def test_rollback_crash_after_terminal_phase_before_evidence_move_is_recoverable(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            journal_path = self._journal("swap_started")
            self.backup_exports.parent.mkdir(parents=True)
            self.live_exports.rename(self.backup_exports)
            original_replace = pipeline.os.replace

            def crash_before_evidence_move(source, destination):
                if Path(source) == self.stage:
                    raise OSError("simulated_crash_before_evidence_move")
                return original_replace(source, destination)

            with patch.object(pipeline.os, "replace", side_effect=crash_before_evidence_move):
                with self.assertRaisesRegex(OSError, "simulated_crash"):
                    pipeline.reconcile_incomplete_production_transactions()

            terminal = read_journal(journal_path)
            self.assertEqual(terminal["phase"], "resolved_rollback")
            self.assertTrue(self.stage.is_dir())
            result = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(result[0]["outcome"], "restored_previous_state")
            self.assertFalse(journal_path.exists())
            self.assertTrue((self.root / "temp" / "production-staging-evidence" / "run-journal").is_dir())

    def test_rollback_evidence_move_is_idempotent_after_move_before_archive(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            journal_path = self._journal("swap_started")
            self.backup_exports.parent.mkdir(parents=True)
            self.live_exports.rename(self.backup_exports)

            with patch.object(pipeline, "archive_journal", side_effect=RuntimeError("simulated_crash_after_evidence_move")):
                with self.assertRaisesRegex(RuntimeError, "simulated_crash"):
                    pipeline.reconcile_incomplete_production_transactions()
            evidence_path = self.root / "temp" / "production-staging-evidence" / "run-journal"
            self.assertTrue(evidence_path.is_dir())
            self.assertFalse(self.stage.exists())
            self.assertTrue(journal_path.exists())
            result = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(result[0]["outcome"], "restored_previous_state")
            self.assertFalse(journal_path.exists())
            self.assertTrue(evidence_path.is_dir())

    def test_rollback_crash_after_exports_restored_before_run_metadata_is_recoverable(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            self._journal("swap_started")
            self.backup_exports.parent.mkdir(parents=True)
            self.live_exports.rename(self.backup_exports)
            with patch.object(pipeline, "_upsert_reconciled_run", side_effect=RuntimeError("simulated_crash_after_export_restore")):
                with self.assertRaisesRegex(RuntimeError, "simulated_crash"):
                    pipeline.reconcile_incomplete_production_transactions()
            result = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(result[0]["outcome"], "restored_previous_state")
            self.assertTrue((self.root / "temp" / "production-staging-evidence" / "run-journal").is_dir())

    def test_rollback_crash_before_project_metadata_is_recoverable(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            self._journal("swap_started")
            self.backup_exports.parent.mkdir(parents=True)
            self.live_exports.rename(self.backup_exports)
            original_update = pipeline.update_json_item

            def crash_project_write(path, item_id, updater):
                if path == pipeline.PROJECTS_FILE:
                    raise RuntimeError("simulated_crash_before_project_metadata")
                return original_update(path, item_id, updater)

            with patch.object(pipeline, "update_json_item", side_effect=crash_project_write):
                with self.assertRaisesRegex(RuntimeError, "simulated_crash"):
                    pipeline.reconcile_incomplete_production_transactions()
            result = pipeline.reconcile_incomplete_production_transactions()
            self.assertEqual(result[0]["outcome"], "restored_previous_state")

    def test_collector_never_deletes_staging_owned_by_incomplete_journal(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            self._journal("prepared")
            (self.stage / "run-manifest.json").write_text(json.dumps({
                "run_id": "run-journal",
                "project_id": "project-journal",
                "created_at_epoch": 1,
            }), encoding="utf-8")
            self.assertEqual(pipeline.collect_abandoned_production_staging(min_age_seconds=0), [])
            self.assertTrue(self.stage.exists())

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
