from __future__ import annotations

import tempfile
import hashlib
import io
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from studio_core.core.config import APP_CONFIG
from studio_core.services import publication_package_service as packages
from studio_core.services import publication_policy_service as policy
from studio_core.services import publication_package_freeze_service as freeze
from studio_core.services import website_publisher_service as website
from studio_core.services.story_revision_ledger_service import append_story_revision
from studio_core.services.story_approval_ledger_service import append_story_approval
from studio_core.services.story_intake_ledger_service import append_story_intake_record


class VerifiedArtifactTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="baribudos-publication-readiness-")
        self.root = Path(self.temp.name).resolve()
        self.storage_patch = patch.object(APP_CONFIG, "storage_root", self.root)
        self.storage_patch.start()
        self.addCleanup(self.storage_patch.stop)
        self.addCleanup(self.temp.cleanup)

    def _valid_epub(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        container = (
            '<?xml version="1.0"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>'
        )
        cover_bytes = io.BytesIO()
        page_bytes = io.BytesIO()
        Image.new("RGB", (32, 48), "white").save(cover_bytes, format="PNG")
        Image.new("RGB", (24, 36), "white").save(page_bytes, format="PNG")
        opf = (
            '<?xml version="1.0"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book">'
            '<metadata/><manifest>'
            '<item id="coverpage" href="cover.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="page1" href="text/page_001.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="coverimage" href="images/cover.png" media-type="image/png" properties="cover-image"/>'
            '<item id="pageimg1" href="images/page_001.png" media-type="image/png"/>'
            '</manifest><spine><itemref idref="coverpage"/><itemref idref="page1"/></spine></package>'
        )
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            archive.writestr("META-INF/container.xml", container)
            archive.writestr("OEBPS/content.opf", opf)
            archive.writestr("OEBPS/cover.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><body><img src="images/cover.png"/></body></html>')
            archive.writestr("OEBPS/text/page_001.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><body><img src="../images/page_001.png"/></body></html>')
            archive.writestr("OEBPS/images/cover.png", cover_bytes.getvalue())
            archive.writestr("OEBPS/images/page_001.png", page_bytes.getvalue())
        return path

    def test_missing_and_outside_files_are_rejected(self) -> None:
        outside = Path(self.temp.name).parent / "not-in-storage.epub"
        outside.write_bytes(b"outside")
        self.assertEqual(packages._validate_artifact(self.root / "missing.epub", "epub")["error"], "artifact_file_missing")
        self.assertEqual(packages._validate_artifact(outside, "file")["error"], "artifact_outside_private_storage")
        outside.unlink()

    def test_empty_and_corrupt_cover_images_are_rejected(self) -> None:
        empty = self.root / "empty.png"
        empty.write_bytes(b"")
        self.assertEqual(packages._validate_artifact(empty, "cover")["error"], "artifact_empty")
        corrupt = self.root / "corrupt.png"
        corrupt.write_bytes(b"not-an-image")
        self.assertFalse(packages._validate_artifact(corrupt, "cover")["ok"])

    def test_valid_cover_is_decoded_and_hashed(self) -> None:
        cover = self.root / "covers" / "cover.png"
        cover.parent.mkdir(parents=True)
        Image.new("RGB", (64, 64), (12, 34, 56)).save(cover)
        result = packages._validate_artifact(cover, "cover")
        self.assertTrue(result["ok"], result)
        self.assertGreater(result["size_bytes"], 0)
        self.assertEqual(len(result["sha256"]), 64)

    def test_corrupt_epub_is_rejected(self) -> None:
        epub = self.root / "corrupt.epub"
        epub.write_bytes(b"not-a-zip")
        result = packages._validate_artifact(epub, "epub")
        self.assertFalse(result["ok"])
        self.assertTrue(result["error"].startswith("artifact_invalid:"))

    def test_valid_epub_requires_container_and_opf(self) -> None:
        epub = self._valid_epub(self.root / "book.epub")
        result = packages._validate_artifact(epub, "epub")
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(result["sha256"]), 64)

    def test_epub_rejects_invalid_or_incomplete_package_document(self) -> None:
        for index, opf in enumerate(("<not-a-package/>", '<package xmlns="http://www.idpf.org/2007/opf"><metadata/></package>')):
            epub = self.root / f"invalid-package-{index}.epub"
            container = (
                '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="OEBPS/content.opf" '
                'media-type="application/oebps-package+xml"/></rootfiles></container>'
            )
            with zipfile.ZipFile(epub, "w") as archive:
                archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
                archive.writestr("META-INF/container.xml", container)
                archive.writestr("OEBPS/content.opf", opf)
            result = packages._validate_artifact(epub, "epub")
            self.assertFalse(result["ok"], result)

    def test_output_presence_requires_physical_cover_and_epub(self) -> None:
        cover = self.root / "cover.png"
        Image.new("RGB", (32, 32)).save(cover)
        epub = self._valid_epub(self.root / "book.epub")
        presence = packages._extract_output_presence({
            "covers": {"file_path": str(cover)},
            "epub": {"pt-PT": {"file_path": str(epub)}},
        }, "pt-PT")
        self.assertTrue(presence["covers"])
        self.assertTrue(presence["epub"])

        fake = packages._extract_output_presence({
            "covers": {"file_path": str(self.root / "does-not-exist.png")},
            "epub": {"pt-PT": {"file_path": str(self.root / "missing.epub")}},
        }, "pt-PT")
        self.assertFalse(fake["covers"])
        self.assertFalse(fake["epub"])

    def test_deterministic_template_is_blocked_even_if_project_flag_says_ready(self) -> None:
        story = {
            "generation_engine": "deterministic_template_fallback",
            "generation_provider": "deterministic_prototype",
            "generation_model": "template-v1",
            "generation_status": "prototype_needs_editorial_review",
            "approved": True,
            "approval_state": "approved",
            "editorial_status": "approved",
        }
        result = packages._story_origin_validation({"story": story, "ready_for_publish": True})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "prototype_story_origin_not_publishable")

    def test_template_fallback_in_any_language_variant_is_blocked(self) -> None:
        result = packages._story_origin_validation({
            "story": {"generation_engine": "provider_backed"},
            "language_variants": {
                "pt-PT": {"generation_engine": "provider_backed"},
                "en": {"generation_status": "prototype_needs_editorial_review"},
            },
        })
        self.assertFalse(result["ok"])
        self.assertTrue(any(item.get("error") == "prototype_story_origin_not_publishable" for item in result["blocked_stories"]))

    def test_story_without_positive_provenance_is_rejected(self) -> None:
        result = packages._story_origin_validation({
            "id": "project-no-origin", "saga_slug": "baribudos", "language": "pt-PT",
            "story": {"raw_text": "Original importado e preservado."},
        })
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"], "story_revision_provenance_missing")

    def test_imported_story_requires_intake_ledger_and_editorial_approval(self) -> None:
        project_id = "project-imported-approved"
        story = {"raw_text": "Original importado e preservado.", "generation_status": "imported"}
        original = b"Original importado e preservado."
        original_path = self.root / "story-intake" / "original.txt"
        original_path.parent.mkdir(parents=True, exist_ok=True)
        original_path.write_bytes(original)
        original_hash = hashlib.sha256(original).hexdigest()
        intake = append_story_intake_record(self.root, {
            "intake_id": "intake-001", "project_id": project_id, "source_asset_id": "asset-001",
            "original_filename": "original.txt", "original_sha256": original_hash,
            "extracted_text_sha256": hashlib.sha256(story["raw_text"].encode("utf-8")).hexdigest(), "origin_type": "baribudos_cross_conversation",
            "source_platform": "ChatGPT", "language": "pt-PT", "actor_id": "owner-1",
            "actor_role": "owner", "storage_path": "story-intake/original.txt",
        })
        revision = append_story_revision(
            self.root, story=story, project_id=project_id, saga_id="baribudos",
            story_id=project_id + ":pt-PT", language="pt-PT", prompt_version="import-v1",
            provider="none", model="none", actor_id="owner-1",
        )
        append_story_approval(
            self.root, revision_id=revision["revision_id"], project_id=project_id,
            saga_id="baribudos", language="pt-PT", content_sha256=revision["content_sha256"],
            decision="approve", actor_id="owner-1", actor_role="owner",
        )
        project = {
            "id": project_id, "saga_slug": "baribudos", "language": "pt-PT", "story": story,
            "story_revisions": {"pt-PT": revision},
            "story_source": {
                "intake_id": "intake-001", "intake_ledger_hash": intake["record_hash"],
                "original_sha256": original_hash, "extracted_text_sha256": hashlib.sha256(story["raw_text"].encode("utf-8")).hexdigest(),
                "source_asset_id": "asset-001",
                "provenance": {"intake_ledger_hash": intake["record_hash"]},
            },
        }
        result = packages._story_origin_validation(project)
        self.assertTrue(result["ok"], result)

    def _publishable_project(self, cover: Path, epub: Path, ready_flag: bool) -> dict:
        page_image = self.root / "page.png"
        Image.new("RGB", (24, 36), "white").save(page_image)
        return {
            "id": "project-ready-test",
            "title": "Original story",
            "slug": "original-story",
            "language": "pt-PT",
            "saga_slug": "baribudos",
            "ready_for_publish": ready_flag,
            "story": {
                "raw_text": "Uma história original e revista.",
                "generation_engine": "provider_backed",
                "generation_status": "generated_needs_review",
                "pages": [{"pageNumber": 1, "title": "Página 1", "text": "Uma página original."}],
            },
            "illustration_pipeline": {
                "language": "pt-PT",
                "frames": [{
                    "id": "frame-page-1", "page_number": 1, "frame_type": "book_page",
                    "status": "approved", "approval_state": "approved", "approved": True,
                    "image_path": str(self.root / "page.png"),
                    "approved_image_sha256": hashlib.sha256((self.root / "page.png").read_bytes()).hexdigest(),
                    "approved_by": "test-editor",
                    "approved_role": "editor",
                }],
            },
            "commercial": {
                "internal_code": "BB-001",
                "price": "4.99",
                "currency": "EUR",
                "commercial_status": "draft",
                "isbn": "9780000000000",
                "asin": "B000000000",
                "subtitle": "Subtítulo",
                "blurb": "Descrição comercial",
            },
            "outputs": {
                "covers": {
                    "file_path": str(cover),
                    "editorial_approval": {
                        "status": "approved",
                        "sha256": hashlib.sha256(cover.read_bytes()).hexdigest(),
                        "approved_by": "test-editor",
                        "approved_role": "editor",
                    },
                },
                "epub": {"pt-PT": {"file_path": str(epub)}},
            },
        }

    def _build_package(self, project: dict) -> dict:
        project.setdefault("story_revisions", {})
        candidates = [(project.get("language", "pt-PT"), project.get("story", {}))]
        candidates.extend((language, item) for language, item in project.get("language_variants", {}).items() if isinstance(item, dict))
        for language, story in candidates:
            if not isinstance(story, dict) or not story or project["story_revisions"].get(language):
                continue
            provider = story.get("generation_provider") or "test_provider"
            model = story.get("generation_model") or "test_model"
            revision = append_story_revision(
                self.root, story=story, project_id=project["id"], saga_id=project["saga_slug"],
                story_id=project["id"] + ":" + language, language=language,
                prompt_version="publication-readiness-test-v1", provider=str(provider), model=str(model),
                actor_id="test:editor",
            )
            append_story_approval(
                self.root, revision_id=revision["revision_id"], project_id=project["id"],
                saga_id=project["saga_slug"], language=language, content_sha256=revision["content_sha256"],
                decision="approve", actor_id="test:editor", actor_role="owner",
            )
            project["story_revisions"][language] = revision
        with patch.object(packages, "load_saga_runtime", return_value={
            "metadata": {}, "resolved": {}, "default_language": "pt-PT"
        }), patch.object(packages, "_resolve_typography", return_value={}), \
             patch.object(packages, "_resolve_audio_credits", return_value={}), \
             patch.object(packages, "_build_public_assets", return_value={}), \
             patch.object(packages, "resolve_brand_assets", return_value={}):
            return packages.build_publication_package(project)

    def test_package_readiness_is_derived_not_copied_from_project_flag(self) -> None:
        cover = self.root / "cover.png"
        Image.new("RGB", (32, 32)).save(cover)
        epub = self._valid_epub(self.root / "book.epub")
        package = self._build_package(self._publishable_project(cover, epub, ready_flag=False))
        self.assertTrue(package["ready_for_publish"])
        self.assertTrue(package["project"]["ready_for_publish"])

    def test_template_fallback_cannot_be_published_even_when_project_flag_is_true(self) -> None:
        cover = self.root / "cover.png"
        Image.new("RGB", (32, 32)).save(cover)
        epub = self._valid_epub(self.root / "book.epub")
        project = self._publishable_project(cover, epub, ready_flag=True)
        project["story"].update({
            "generation_engine": "deterministic_template_fallback",
            "generation_provider": "deterministic_prototype",
            "generation_model": "template-v1",
            "generation_status": "prototype_needs_editorial_review",
        })
        package = self._build_package(project)
        self.assertFalse(package["ready_for_publish"])
        self.assertFalse(package["project"]["ready_for_publish"])
        self.assertFalse(package["checks"]["readiness"]["story_origin_ok"])

    def test_readiness_requires_story_origin_and_verified_artifacts(self) -> None:
        required = [{"field": name, "required": True, "ok": True} for name in packages.REQUIRED_COMMERCIAL_FIELDS]
        recommended = [{"field": name, "required": False, "ok": True} for name in packages.RECOMMENDED_COMMERCIAL_FIELDS]
        presence = {
            "covers": True,
            "illustrations": True,
            "epub": True,
            "artifact_validation": {"covers": {"ok": True}, "epub": {"pt-PT": {"ok": True}}},
        }
        blocked = packages._build_readiness(required, recommended, presence, {
            "ok": False, "error": "prototype_story_origin_not_publishable"
        })
        self.assertFalse(blocked["ready"])
        self.assertFalse(blocked["story_origin_ok"])

        accepted = packages._build_readiness(required, recommended, presence, {"ok": True, "error": ""})
        self.assertTrue(accepted["ready"])


    def test_template_flag_tampering_is_rejected_by_website_policy(self) -> None:
        project = {"id": "p", "saga_slug": "baribudos", "language": "pt-PT", "ready_for_publish": True, "publication_package": {"ready_for_publish": True}, "publication_package_frozen_at": "old-freeze", "story": {"generation_engine": "deterministic_template_fallback", "generation_provider": "deterministic_prototype", "generation_model": "template-v1", "generation_status": "prototype_needs_editorial_review", "approved": True, "approval_state": "approved", "editorial_status": "approved"}}
        with patch.object(policy, "build_publication_package", side_effect=self._build_package), patch.object(policy, "validate_project_website_contract", return_value={"required_ok": True, "status": "green"}):
            result = policy.evaluate_project_publication_policy(project)
        self.assertFalse(result["eligible_for_website_publish"])
        self.assertIn("derived_publication_readiness_false", result["reasons"])

    def test_template_flag_tampering_is_rejected_by_freeze(self) -> None:
        project = {"id": "p", "saga_slug": "baribudos", "language": "pt-PT", "ready_for_publish": True, "story": {"generation_engine": "deterministic_template_fallback", "generation_provider": "deterministic_prototype", "generation_model": "template-v1", "generation_status": "prototype_needs_editorial_review", "approved": True, "approval_state": "approved", "editorial_status": "approved"}}
        with patch.object(freeze, "_load_project", return_value=project), patch.object(freeze, "build_publication_package", side_effect=self._build_package), patch.object(freeze, "build_production_readiness", return_value={}), patch.object(freeze, "evaluate_project_publication_policy", return_value={"contract": {"required_ok": True}}):
            with self.assertRaisesRegex(ValueError, "derived_publication_readiness_false"):
                freeze.freeze_publication_package_operationally("p")

    def test_template_flag_tampering_is_rejected_by_website_envelope(self) -> None:
        project = {"id": "p", "saga_slug": "baribudos", "language": "pt-PT", "ready_for_publish": True, "publication_package": {"ready_for_publish": True}, "publication_package_frozen_at": "old-freeze", "story": {"generation_engine": "deterministic_template_fallback", "generation_provider": "deterministic_prototype", "generation_model": "template-v1", "generation_status": "prototype_needs_editorial_review", "approved": True, "approval_state": "approved", "editorial_status": "approved"}}
        allowed_policy = {"eligible_for_website_publish": True, "reasons": []}
        with patch.object(website, "_load_project", return_value=project), patch.object(website, "evaluate_project_publication_policy", return_value=allowed_policy), patch.object(website, "build_publication_package", side_effect=self._build_package):
            with self.assertRaisesRegex(ValueError, "derived_publication_readiness_false"):
                website.build_publish_envelope("p")

    def test_fake_audiobook_video_and_boolean_guide_are_not_announced(self) -> None:
        fake_audio = self.root / "fake.wav"
        fake_video = self.root / "fake.mp4"
        fake_audio.write_text("not audio", encoding="utf-8")
        fake_video.write_text("not video", encoding="utf-8")
        with patch.object(packages.shutil, "which", return_value="/usr/bin/ffprobe"), patch.object(packages.subprocess, "run", return_value=type("Probe", (), {"returncode": 1, "stdout": "", "stderr": "invalid"})()):
            presence = packages._extract_output_presence({
                "audiobook": {"pt-PT": {"file_path": str(fake_audio)}},
                "video": {"pt-PT": {"file_path": str(fake_video)}},
                "guide": True,
            }, "pt-PT")
        self.assertFalse(presence["audiobook"])
        self.assertFalse(presence["video"])
        self.assertFalse(presence["guide"])
        self.assertNotIn("guide", packages.OPTIONAL_OUTPUT_GROUPS)

    def test_epub_in_secondary_language_does_not_satisfy_primary_language(self) -> None:
        epub = self._valid_epub(self.root / "book-en.epub")
        presence = packages._extract_output_presence({"epub": {"en": {"file_path": str(epub)}}}, "pt-PT")
        self.assertFalse(presence["epub"])
        self.assertTrue(presence["artifact_validation"]["epub"]["en"]["ok"])

    def test_story_origin_markers_erased_cannot_bypass_missing_positive_provenance(self) -> None:
        project_id = "project-erased-origin"
        story = {"raw_text": "Template with its origin fields erased."}
        revision = append_story_revision(
            self.root, story=story, project_id=project_id, saga_id="baribudos",
            story_id=project_id + ":pt-PT", language="pt-PT", prompt_version="legacy-v1",
            provider="none", model="none", actor_id="test:editor",
        )
        append_story_approval(
            self.root, revision_id=revision["revision_id"], project_id=project_id,
            saga_id="baribudos", language="pt-PT", content_sha256=revision["content_sha256"],
            decision="approve", actor_id="test:editor", actor_role="owner",
        )
        project = {
            "id": project_id, "saga_slug": "baribudos", "language": "pt-PT",
            "story": story, "story_revisions": {"pt-PT": revision},
        }
        result = packages._story_origin_validation(project)
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"], "positive_story_provenance_missing")


if __name__ == "__main__":
    unittest.main()
