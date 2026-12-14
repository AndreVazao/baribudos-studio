from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_core.services import audiobook_service as audiobook
from studio_core.services import production_pipeline_service as pipeline
from studio_core.services import website_bundle_service as bundles
from studio_core.services import local_audio_installer_service as audio_installer
from studio_core.services import publication_package_service as packages
from studio_core.core.config import resolve_storage_path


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
        with patch.object(bundles, "_load_group", return_value={"id": "empty-bundle", "items": []}), \\
             patch.object(bundles, "_request_json") as website_request:
            with self.assertRaisesRegex(ValueError, "commerce_group_items_required"):
                bundles.publish_commerce_group_to_website("empty-bundle")
            website_request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
