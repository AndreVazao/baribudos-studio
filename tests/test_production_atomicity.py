from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_core.services import audiobook_service as audiobook
from studio_core.services import production_pipeline_service as pipeline
from studio_core.services import website_bundle_service as bundles
from studio_core.services import local_audio_installer_service as audio_installer
from studio_core.services import publication_package_service as packages
from studio_core.services import age_badge_service as badges
from studio_core.services.story_revision_ledger_service import append_story_revision, commit_staged_story_revisions, verify_story_revision_ledger
from studio_core.services.project_write_lock_service import project_write_lock
from studio_core.core.config import resolve_storage_path, storage_root_context


class ProductionAtomicityTests(unittest.TestCase):
    def test_mid_pipeline_failure_discards_staged_epub_and_registers_partial(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "data").mkdir()
            previous_export = root / "exports" / "project-atomic" / "ebooks" / "previous.epub"
            previous_export.parent.mkdir(parents=True, exist_ok=True)
            previous_export.write_bytes(b"previous-approved-ebook")
            (root / "data" / "projects.json").write_text(json.dumps([{
                "id": "project-atomic",
                "title": "Atomicidade",
                "saga_slug": "baribudos",
                "language": "pt-PT",
                "outputs": {"epub": {}, "audiobook": {}},
            }]), encoding="utf-8")

            def fail_after_epub(**_kwargs):
                staged_epub = resolve_storage_path("exports", "project-atomic", "ebooks", "orphan.epub")
                staged_epub.parent.mkdir(parents=True, exist_ok=True)
                staged_epub.write_bytes(b"partial-epub")
                raise RuntimeError("tts_runtime_dependency_missing: espeak-ng")

            with patch.object(pipeline.APP_CONFIG, "storage_root", root), \
                 patch.object(pipeline, "_get_project", return_value={
                     "id": "project-atomic", "title": "Atomicidade",
                     "saga_slug": "baribudos", "language": "pt-PT",
                     "outputs": {"epub": {}, "audiobook": {}},
                 }), \
                 patch.object(pipeline, "load_ip_runtime", return_value={"slug": "baribudos", "name": "Baribudos"}), \
                 patch.object(pipeline, "run_project_factory_engine", side_effect=fail_after_epub):
                with self.assertRaisesRegex(RuntimeError, "tts_runtime_dependency_missing"):
                    pipeline.run_production_pipeline("project-atomic", {"mode": "auto"})

            self.assertTrue(previous_export.is_file())
            self.assertFalse((root / "exports" / "project-atomic" / "ebooks" / "orphan.epub").exists())
            projects = json.loads((root / "data" / "projects.json").read_text(encoding="utf-8"))
            self.assertEqual(projects[0]["outputs"], {"epub": {}, "audiobook": {}})
            self.assertEqual(projects[0]["production"]["state"], "failed")
            self.assertEqual(len(projects[0]["production"]["partial_artifacts"]), 1)
            self.assertEqual(projects[0]["production"]["partial_artifacts"][0]["relative_path"], "exports/project-atomic/ebooks/orphan.epub")
            self.assertEqual(projects[0]["production"]["partial_artifacts"][0]["disposition"], "discarded_after_failure")
            runs = json.loads((root / "data" / "production_runs.json").read_text(encoding="utf-8"))
            self.assertEqual(runs[0]["state"], "failed")
            self.assertTrue(runs[0]["staging_cleanup_ok"])

    def test_staged_project_exports_are_committed_only_after_pipeline_returns(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            staging = root / "temp" / "stage"
            (staging / "exports" / "p1" / "ebooks").mkdir(parents=True)
            (staging / "exports" / "p1" / "ebooks" / "book.epub").write_bytes(b"valid-placeholder-for-transaction-test")
            with patch.object(pipeline.APP_CONFIG, "storage_root", root):
                committed = pipeline._commit_project_exports(staging, "p1", "run-1")
                self.assertTrue((root / "exports" / "p1" / "ebooks" / "book.epub").is_file())
                self.assertEqual(len(committed), 1)

    def test_system_tts_is_development_only_and_missing_engine_fails_before_output_dir(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(audiobook.APP_CONFIG, "environment", "production"), \
                 patch.object(audiobook, "_resolve_default_provider", return_value="system_tts"), \
                 patch.object(audiobook, "_espeak_command", return_value=""), \
                 patch.object(audiobook, "resolve_storage_path", side_effect=lambda *parts: Path(temp_dir).joinpath(*parts)):
                with self.assertRaisesRegex(RuntimeError, "system_tts_development_fallback_only"):
                    audiobook.build_audiobook(
                        {"pt-PT": {"pages": [{"pageNumber": 1, "text": "Texto."}]}},
                        {"project_id": "p1", "project_title": "Teste"},
                    )
            self.assertFalse((Path(temp_dir) / "exports" / "p1" / "audiobooks").exists())

    def test_missing_espeak_dependency_has_clear_error_before_creating_output_dir(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(audiobook.APP_CONFIG, "environment", "development"), \
                 patch.object(audiobook, "_resolve_default_provider", return_value="system_tts"), \
                 patch.object(audiobook, "_espeak_command", return_value=""), \
                 patch.object(audiobook, "resolve_storage_path", side_effect=lambda *parts: Path(temp_dir).joinpath(*parts)):
                with self.assertRaisesRegex(RuntimeError, "tts_runtime_dependency_missing.*espeak-ng"):
                    audiobook.build_audiobook(
                        {"pt-PT": {"pages": [{"pageNumber": 1, "text": "Texto."}]}},
                        {"project_id": "p1", "project_title": "Teste"},
                    )
            self.assertFalse((Path(temp_dir) / "exports" / "p1" / "audiobooks").exists())

    def test_local_audio_installer_scripts_require_espeak_development_fallback(self) -> None:
        paths = {
            "coqui_root": "C:/baribudos/coqui",
            "xtts_root": "C:/baribudos/xtts",
        }
        windows_script = audio_installer._windows_setup_bat(paths)
        linux_script = audio_installer._linux_setup_sh({
            "coqui_root": "/tmp/coqui",
            "xtts_root": "/tmp/xtts",
        })
        self.assertIn("where espeak-ng", windows_script)
        self.assertIn("eSpeak-NG em falta", windows_script)
        self.assertIn("command -v espeak-ng", linux_script)
        self.assertIn("fallback TTS de desenvolvimento", linux_script)

    def test_bundle_rejects_referenced_project_without_current_readiness(self) -> None:
        group = {
            "id": "bundle-1",
            "items": [{"product_id": "website-product-not-ready", "type": "ebook"}],
        }
        project = {"id": "project-not-ready", "commercial": {"website_product_id": "website-product-not-ready"}, "language": "pt-PT", "ready_for_publish": True}
        with patch.object(bundles, "_load_group", return_value=group), \
             patch.object(bundles, "read_json", return_value=[project]), \
             patch.object(bundles, "build_publication_package", return_value={"ready_for_publish": False}), \
             patch.object(bundles, "_request_json") as website_request:
            with self.assertRaisesRegex(ValueError, "bundle_project_not_publishable"):
                bundles.publish_commerce_group_to_website("bundle-1")
            website_request.assert_not_called()


    def _assert_bundle_rejected(self, group, projects, expected_error):
        with patch.object(bundles, "_load_group", return_value=group), \
             patch.object(bundles, "read_json", return_value=projects), \
             patch.object(bundles, "build_publication_package", side_effect=lambda project: {
                 "ready_for_publish": project.get("id") == "ready-project"
             }), \
             patch.object(bundles, "_request_json") as website_request:
            with self.assertRaisesRegex(ValueError, expected_error):
                bundles.publish_commerce_group_to_website("bundle-1")
            website_request.assert_not_called()

    def test_bundle_rejects_mixed_ready_project_and_unready_product_references(self):
        projects = [
            {"id": "ready-project", "product_id": "ready-product"},
            {"id": "unready-project", "product_id": "unready-product"},
        ]
        group = {"id": "bundle-1", "items": [{
            "project_id": "ready-project", "product_id": "unready-product", "type": "ebook"
        }]}
        self._assert_bundle_rejected(group, projects, "bundle_project_reference_mismatch")

    def test_bundle_rejects_unknown_product_reference(self):
        group = {"id": "bundle-1", "items": [{"product_id": "unknown-product"}]}
        self._assert_bundle_rejected(group, [{"id": "ready-project"}], "bundle_project_reference_missing")

    def test_bundle_rejects_slug_for_unready_project(self):
        group = {"id": "bundle-1", "items": [{"slug": "unready-slug"}]}
        projects = [{"id": "unready-project", "slug": "unready-slug"}]
        self._assert_bundle_rejected(group, projects, "bundle_project_not_publishable")

    def test_bundle_rejects_item_without_verifiable_project_reference(self):
        group = {"id": "bundle-1", "items": [{"title": "Sem referência", "type": "ebook"}]}
        self._assert_bundle_rejected(group, [{"id": "ready-project"}], "no_verifiable_reference")

    def test_bundle_rejects_colliding_project_identifiers(self):
        group = {"id": "bundle-1", "items": [{"project_id": "duplicate-id"}]}
        projects = [{"id": "duplicate-id"}, {"id": "other-project", "product_id": "duplicate-id"}]
        self._assert_bundle_rejected(group, projects, "bundle_project_reference_collision")

    def test_development_system_tts_is_not_an_announced_commercial_format(self):
        project = {
            "id": "project-fallback",
            "saga_slug": "baribudos",
            "language": "pt-PT",
            "outputs": {
                "audiobook": {
                    "pt-PT": {
                        "file_path": "/private/exports/fallback.wav",
                        "provider": "system_tts",
                        "voice_quality_class": "development_fallback",
                        "final_voice_eligible": False,
                    }
                }
            },
        }
        runtime = {
            "metadata": {},
            "resolved": {},
            "default_language": "pt-PT",
            "name": "Baribudos",
            "main_characters": [],
        }
        with patch.object(packages, "load_saga_runtime", return_value=runtime), \
             patch.object(packages, "_resolve_typography", return_value={}), \
             patch.object(packages, "_resolve_audio_credits", return_value={}), \
             patch.object(packages, "_check_required_fields", return_value=[]), \
             patch.object(packages, "_check_recommended_fields", return_value=[]), \
             patch.object(packages, "_story_origin_validation", return_value={"ok": True, "error": ""}), \
             patch.object(packages, "_build_public_assets", return_value={}), \
             patch.object(packages, "resolve_brand_assets", return_value={}), \
             patch.object(packages, "_validate_artifact", return_value={"ok": True, "sha256": "valid"}):
            package = packages.build_publication_package(project)

        self.assertFalse(package["checks"]["output_presence"]["audiobook"])
        self.assertNotIn("audiobook", package["website_payload"]["formats"])
        self.assertEqual(
            package["checks"]["output_presence"]["artifact_validation"]["audiobook"]["pt-PT"]["error"],
            "audiobook_voice_not_final_eligible",
        )


    def test_empty_commerce_bundle_is_rejected_before_website_request(self):
        with patch.object(bundles, "_load_group", return_value={"id": "empty-bundle", "items": []}), \
             patch.object(bundles, "_request_json") as website_request:
            with self.assertRaisesRegex(ValueError, "commerce_group_items_required"):
                bundles.publish_commerce_group_to_website("empty-bundle")
            website_request.assert_not_called()


    def test_staged_revision_ledger_commits_atomically_and_idempotently(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            live = root / "live"
            staged = root / "staged"
            live.mkdir()
            staged.mkdir()
            revision = append_story_revision(
                staged,
                story={"title": "História transacional", "pages": [{"text": "Olá"}]},
                project_id="project-ledger",
                saga_id="baribudos",
                story_id="project-ledger:pt-PT",
                language="pt-PT",
                prompt_version="test-v1",
                provider="test",
                model="test-model",
            )
            self.assertEqual(verify_story_revision_ledger(live)["record_count"], 0)

            committed = commit_staged_story_revisions(live, staged, project_id="project-ledger")
            self.assertEqual([item["revision_id"] for item in committed], [revision["revision_id"]])
            self.assertEqual(verify_story_revision_ledger(live)["record_count"], 1)
            self.assertEqual(
                commit_staged_story_revisions(live, staged, project_id="project-ledger"),
                [],
            )
            self.assertEqual(verify_story_revision_ledger(live)["record_count"], 1)



    def test_pipeline_failure_discards_staged_revision_without_live_ledger_entry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "data").mkdir()
            (root / "data" / "projects.json").write_text(json.dumps([{
                "id": "project-ledger-failure", "title": "Falha ledger", "saga_slug": "baribudos",
                "language": "pt-PT", "outputs": {},
            }]), encoding="utf-8")
            story = {"title": "História temporária", "pages": [{"text": "Não deve ficar no ledger live."}]}
            with patch.object(pipeline.APP_CONFIG, "storage_root", root), \
                 patch.object(pipeline, "load_ip_runtime", return_value={"slug": "baribudos", "name": "Baribudos"}), \
                 patch.object(pipeline, "_build_story_variants", return_value={"pt-PT": story}), \
                 patch.object(pipeline, "_commit_project_exports", side_effect=RuntimeError("simulated_export_commit_failure")):
                with self.assertRaisesRegex(RuntimeError, "simulated_export_commit_failure"):
                    pipeline.run_production_pipeline("project-ledger-failure", {"mode": "manual"})

            self.assertEqual(verify_story_revision_ledger(root)["record_count"], 0)
            projects = json.loads((root / "data" / "projects.json").read_text(encoding="utf-8"))
            self.assertEqual(projects[0]["production"]["state"], "failed")


    def test_pipeline_revision_is_staged_and_not_visible_until_commit(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            staged = root / "temp" / "stage"
            staged.mkdir(parents=True)
            project = {"id": "project-revision", "saga_slug": "baribudos", "story_revisions": {}}
            story = {"title": "Uma história", "pages": [{"text": "Conteúdo"}]}
            with patch.object(pipeline.APP_CONFIG, "storage_root", root):
                with storage_root_context(staged):
                    revisions = pipeline._persist_story_revisions(project, {"pt-PT": story})
                self.assertEqual(verify_story_revision_ledger(root)["record_count"], 0)
                self.assertEqual(verify_story_revision_ledger(staged)["record_count"], 1)
                pipeline.commit_staged_story_revisions(root, staged, project_id="project-revision")
                self.assertEqual(verify_story_revision_ledger(root)["record_count"], 1)
                self.assertEqual(
                    verify_story_revision_ledger(root)["revision_ids"],
                    [revisions["pt-PT"]["revision_id"]],
                )

    def test_staged_revision_commit_refuses_a_live_ledger_changed_mid_run(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            live = root / "live"
            staged = root / "staged"
            live.mkdir()
            staged.mkdir()
            append_story_revision(
                staged, story={"title": "Staged"}, project_id="project-staged",
                saga_id="baribudos", story_id="project-staged:pt-PT", language="pt-PT",
                prompt_version="v1", provider="test", model="test",
            )
            append_story_revision(
                live, story={"title": "Concurrent"}, project_id="other-project",
                saga_id="baribudos", story_id="other-project:pt-PT", language="pt-PT",
                prompt_version="v1", provider="test", model="test",
            )
            with self.assertRaisesRegex(RuntimeError, "story_revision_ledger_changed_during_staging"):
                commit_staged_story_revisions(live, staged, project_id="project-staged")
            self.assertEqual(verify_story_revision_ledger(live)["record_count"], 1)


    def test_age_badge_is_committed_inside_project_exports(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            staging = root / "temp" / "stage"
            runtime = {"palette": {"character_base": "#8B5E3C", "accent": "#D4A73C"}, "canons": {}}
            with patch.object(badges, "load_ip_runtime", return_value=runtime), \
                 patch.object(pipeline.APP_CONFIG, "storage_root", root):
                with storage_root_context(staging):
                    badge = badges.generate_age_badge(
                        saga_id="baribudos",
                        age_range="4-10",
                        language="pt-PT",
                        project_id="project-badge",
                    )
                self.assertTrue(Path(badge["file_path"]).is_file())
                committed = pipeline._commit_project_exports(staging, "project-badge", "run-badge")
                rewritten = pipeline._rewrite_staged_paths(
                    {"badge_file_path": badge["file_path"]}, staging, root
                )
                self.assertEqual(len(committed), 1)
                self.assertTrue(Path(rewritten["badge_file_path"]).is_file())
                self.assertIn("exports/project-badge/age-badges", rewritten["badge_file_path"])


    def test_staging_collector_never_signals_a_process_on_any_platform(self):
        import json
        import socket
        import time
        from studio_core.core.config import APP_CONFIG

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            staging_base = root / "temp" / "production-staging"
            candidate = staging_base / "stale-run"
            candidate.mkdir(parents=True)
            manifest = {
                "run_id": "stale-run", "project_id": "project-stale", "state": "failed",
                "pid": 1234, "host": socket.gethostname(), "created_at_epoch": time.time() - 7200,
            }
            (candidate / "run-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with patch.object(APP_CONFIG, "storage_root", root), patch.object(pipeline.os, "kill") as process_signal:
                removed = pipeline.collect_abandoned_production_staging(min_age_seconds=60)
            process_signal.assert_not_called()
            self.assertEqual(removed, ["stale-run"])


    def test_staging_collector_removes_only_stale_abandoned_run(self):
        import json
        import os
        import socket
        import time
        from studio_core.core.config import APP_CONFIG

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            staging_base = root / "temp" / "production-staging"
            active = staging_base / "active-run"
            abandoned = staging_base / "abandoned-run"
            active.mkdir(parents=True)
            abandoned.mkdir(parents=True)
            active_manifest = {
                "run_id": "active-run", "project_id": "project-active", "state": "running",
                "pid": os.getpid(), "host": socket.gethostname(), "created_at_epoch": time.time() - 3600,
            }
            abandoned_manifest = {
                "run_id": "abandoned-run", "project_id": "project-abandoned", "state": "failed",
                "pid": 99999999, "host": "unavailable-host", "created_at_epoch": time.time() - 3600,
            }
            (active / "run-manifest.json").write_text(json.dumps(active_manifest), encoding="utf-8")
            (abandoned / "run-manifest.json").write_text(json.dumps(abandoned_manifest), encoding="utf-8")

            active_lock_acquired = threading.Event()
            release_active_lock = threading.Event()

            def hold_active_project_lock():
                with project_write_lock("project-active"):
                    active_lock_acquired.set()
                    release_active_lock.wait(timeout=3)

            with patch.object(APP_CONFIG, "storage_root", root):
                worker = threading.Thread(target=hold_active_project_lock)
                worker.start()
                self.assertTrue(active_lock_acquired.wait(timeout=1))
                try:
                    removed = pipeline.collect_abandoned_production_staging(min_age_seconds=60)
                finally:
                    release_active_lock.set()
                    worker.join(timeout=3)

            self.assertFalse(worker.is_alive())
            self.assertEqual(removed, ["abandoned-run"])
            self.assertTrue(active.exists())
            self.assertFalse(abandoned.exists())


if __name__ == "__main__":
    unittest.main()
