from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio_core.services import story_intake_service as intake
from studio_core.services.story_intake_ledger_service import (
    StoryIntakeLedgerIntegrityError,
    append_story_intake_record,
    verify_story_intake_ledger,
)
from studio_core.services.story_source_service import save_story_source


def _docx_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>Roko encontrou uma semente.</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Luma ajudou a cuidar dela.</w:t></w:r></w:p></w:body></w:document>',
        )
    return buffer.getvalue()


def _epub_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>',
            compress_type=zipfile.ZIP_STORED,
        )
        archive.writestr(
            "OEBPS/book.opf",
            '<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
            '<item id="c1" href="chapter1.xhtml" media-type="application/xhtml+xml"/>'
            '</manifest><spine><itemref idref="c1"/></spine></package>',
            compress_type=zipfile.ZIP_STORED,
        )
        archive.writestr(
            "OEBPS/chapter1.xhtml",
            '<html><body><h1>A semente</h1><p>Roko encontrou uma semente.</p>'
            '<script>ignore this script</script></body></html>',
            compress_type=zipfile.ZIP_STORED,
        )
    return buffer.getvalue()


class StoryIntakeExtractionTests(unittest.TestCase):
    def test_extracts_plain_text_and_markdown(self) -> None:
        plain = intake.extract_story_text("historia.txt", b"\xef\xbb\xbfRoko\r\n\r\nLuma.")
        markdown = intake.extract_story_text("historia.md", b"# A semente\n\nRoko encontrou uma semente.")
        self.assertIn("Roko", plain["extracted_text"])
        self.assertIn("# A semente", markdown["extracted_text"])
        self.assertEqual(plain["word_count"], 2)

    def test_rejects_binary_null_bytes_after_initial_text_window(self) -> None:
        payload = b"A" * 9000 + b"\\x00" + b"B"
        with self.assertRaisesRegex(intake.StoryIntakeError, "contains_binary_data"):
            intake.extract_story_text("binary.txt", payload)

    def test_extracts_docx_paragraphs(self) -> None:
        result = intake.extract_story_text("historia.docx", _docx_bytes())
        self.assertIn("Roko encontrou uma semente.", result["extracted_text"])
        self.assertIn("Luma ajudou", result["extracted_text"])
        self.assertEqual(result["chapter_count"], 2)

    def test_extracts_epub_in_spine_order_and_ignores_scripts(self) -> None:
        result = intake.extract_story_text("historia.epub", _epub_bytes())
        self.assertIn("A semente", result["extracted_text"])
        self.assertIn("Roko encontrou uma semente.", result["extracted_text"])
        self.assertNotIn("ignore this script", result["extracted_text"])
        self.assertEqual(result["chapter_count"], 1)

    def test_rejects_unsafe_zip_paths_and_unsupported_types(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("[Content_Types].xml", "x")
            archive.writestr("word/document.xml", "x")
            archive.writestr("../outside.txt", "escape")
        with self.assertRaisesRegex(intake.StoryIntakeError, "path_or_link_rejected"):
            intake.extract_story_text("malicioso.docx", buffer.getvalue())
        with self.assertRaisesRegex(intake.StoryIntakeError, "file_type_not_supported"):
            intake.extract_story_text("arquivo.zip", b"PK")

    def test_rejects_invalid_text_and_empty_extractable_content(self) -> None:
        with self.assertRaisesRegex(intake.StoryIntakeError, "text_encoding_unsupported"):
            intake.extract_story_text("bad.txt", b"\xff\xfe\xff")
        with self.assertRaisesRegex(intake.StoryIntakeError, "no_extractable_text"):
            intake.extract_story_text("empty.md", b" \n \n")


class StoryIntakePersistenceTests(unittest.TestCase):
    def test_import_preserves_original_and_declares_baribudos_cross_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = {"id": "project-1", "saga_slug": "baribudos", "language": "pt-PT"}
            updated = {}
            def fake_update(_path, _project_id, updater):
                updated.update(updater(project))
                return updated
            with patch.object(intake.APP_CONFIG, "storage_root", root), patch.object(
                intake, "_get_project", return_value=project
            ), patch.object(
                intake, "register_asset", return_value={"asset_id": "asset-1", "status": "draft"}
            ), patch.object(intake, "update_json_item", side_effect=fake_update):
                result = intake.import_story_file(
                    "project-1",
                    file_name="obra.txt",
                    data=b"Uma historia original criada por nos.",
                    language="pt-PT",
                    origin_type="baribudos_cross_conversation",
                    source_platform="ChatGPT",
                    rights_basis="",
                    notes="Importada de outra conversa.",
                    actor_id="owner-1",
                    actor_role="owner",
                )
            source = updated["story_source"]
            self.assertTrue(source["text_locked"])
            self.assertFalse(source["text_approved"])
            self.assertEqual(source["story_source_type"], "external_chat_origin")
            self.assertEqual(source["provenance"]["origin_type"], "baribudos_cross_conversation")
            self.assertTrue(source["intake_ledger_hash"])
            self.assertEqual(verify_story_intake_ledger(root)["record_count"], 1)
            self.assertIn("User and ChatGPT", source["provenance"]["collaboration_context"])
            self.assertEqual(result["asset"]["asset_id"], "asset-1")
            stored = list(root.rglob("*.txt"))
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0].read_bytes(), b"Uma historia original criada por nos.")

    def test_second_import_keeps_previous_original_reference_in_history(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = {
                "id": "project-1",
                "saga_slug": "baribudos",
                "language": "pt-PT",
                "story_source": {
                    "intake_id": "old-intake",
                    "source_asset_id": "old-asset",
                    "original_filename": "old.epub",
                    "original_sha256": "a" * 64,
                    "origin_type": "baribudos_external_edition",
                    "source_platform": "Canva",
                    "updated_at": "2026-12-01T00:00:00Z",
                    "text_locked": True,
                },
            }
            updated = {}
            def fake_update(_path, _project_id, updater):
                updated.update(updater(project))
                return updated
            with patch.object(intake.APP_CONFIG, "storage_root", root), patch.object(
                intake, "_get_project", return_value=project
            ), patch.object(
                intake, "register_asset", return_value={"asset_id": "new-asset", "status": "draft"}
            ), patch.object(intake, "update_json_item", side_effect=fake_update):
                intake.import_story_file(
                    "project-1",
                    file_name="new.txt",
                    data=b"Nova edicao original.",
                    language="pt-PT",
                    origin_type="baribudos_external_edition",
                    source_platform="Canva",
                    rights_basis="",
                    notes="",
                    actor_id="owner-1",
                    actor_role="owner",
                )
            self.assertEqual(updated["story_source_history"][0]["intake_id"], "old-intake")
            self.assertEqual(updated["story_source_history"][0]["source_asset_id"], "old-asset")

    def test_intake_ledger_detects_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            append_story_intake_record(root, {
                "intake_id": "intake-1",
                "project_id": "project-1",
                "source_asset_id": "asset-1",
                "original_filename": "obra.txt",
                "original_sha256": "a" * 64,
                "extracted_text_sha256": "b" * 64,
                "origin_type": "baribudos_cross_conversation",
                "source_platform": "ChatGPT",
                "language": "pt-PT",
                "actor_id": "owner-1",
                "actor_role": "owner",
                "storage_path": "story-intake/originals/file.txt",
            })
            ledger = root / "story-intake-ledger.jsonl"
            record = json.loads(ledger.read_text(encoding="utf-8"))
            record["origin_type"] = "third_party_source"
            ledger.write_text(json.dumps(record) + "\\n", encoding="utf-8")
            with self.assertRaises(StoryIntakeLedgerIntegrityError):
                verify_story_intake_ledger(root)

    def test_import_rejects_third_party_without_rights_basis(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(intake.APP_CONFIG, "storage_root", root), patch.object(
                intake, "_get_project", return_value={"id": "project-1", "saga_slug": "baribudos"}
            ):
                with self.assertRaisesRegex(intake.StoryIntakeError, "third_party_rights_basis_required"):
                    intake.import_story_file(
                        "project-1",
                        file_name="obra.txt",
                        data=b"Texto",
                        language="pt-PT",
                        origin_type="third_party_source",
                        source_platform="Other",
                        rights_basis="",
                        notes="",
                        actor_id="owner-1",
                        actor_role="owner",
                    )

    def test_locked_imported_source_cannot_be_overwritten_through_text_api(self) -> None:
        project = {
            "id": "project-1",
            "story_source": {
                "intake_id": "intake-1",
                "story_source_text": "Original",
                "text_locked": True,
            },
        }
        with patch("studio_core.services.story_source_service._get_project", return_value=project):
            with self.assertRaisesRegex(ValueError, "story_source_imported_original_immutable"):
                save_story_source("project-1", {"story_source_text": "Overwrite"})


if __name__ == "__main__":
    unittest.main()
